"""Every finished session is recorded once, in order, from complete prices --
however late or patchy the run is -- and a NaN can never enter the ledger or
the learning step. See bug_log.md: sessions-lost-to-late-runs,
nan-equity-freezes-contestant. Synthetic prices, temp dir, no network."""
import contextlib
import datetime as dt
import io
import json
import math
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from synthetic_panel import make_panel  # noqa: E402
from test_golden_master import _load_factory_copy  # noqa: E402
from tools import health_check, repair_nan_records, supervisor_check  # noqa: E402

H, NEW, SEED = 200, 8, 7


class Base(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="catch_up_")
        os.chdir(self.tmp)
        os.makedirs("factory_state")
        self.f = _load_factory_copy(self.tmp)
        self.panel = make_panel(list(self.f.ALL_TICKERS), H, NEW, SEED,
                                benchmark=self.f.BENCHMARK)
        self.nse = [t for t in self.panel.columns if t not in self.f.MACRO_PROXIES]

    def tearDown(self):
        os.chdir(self._cwd)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def day(self, i):
        return str(self.panel.index[i].date())

    def run_update(self, raw, now=None):
        """update() on a RAW panel (blanks allowed), at UTC time `now`."""
        def fetch():
            self.f.LAST_RAW = raw.copy()
            return raw.dropna(how="all").ffill()
        self.f.fetch_prices = fetch
        now = now or raw.index[-1] + pd.Timedelta(hours=20)
        self.f._utcnow = lambda: pd.Timestamp(now, tz="UTC")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.f.update()
        return out.getvalue()

    def ledger(self):
        with open("factory_state/ledger.json") as fh:
            return json.load(fh)

    def dates(self):
        return [r[0] for r in self.ledger()["contestants"]["nifty_benchmark"]["history"]]


class CatchUp(Base):
    def test_late_run_equals_daily_runs(self):
        for i in range(H, H + NEW):
            self.run_update(self.panel.iloc[:i + 1])
        daily = self.ledger()
        os.remove("factory_state/ledger.json")
        self.run_update(self.panel.iloc[:H + 1])
        self.run_update(self.panel)                      # one run, seven sessions
        self.assertEqual(self.ledger(), daily)

    def test_live_session_waits_for_the_close(self):
        self.run_update(self.panel.iloc[:H + 1])
        d = self.panel.index[H + 1]
        self.run_update(self.panel.iloc[:H + 2], now=d + pd.Timedelta(hours=6, minutes=7))
        self.assertNotIn(self.day(H + 1), self.dates())  # 11:37 IST, market open
        self.run_update(self.panel.iloc[:H + 2], now=d + pd.Timedelta(hours=10, minutes=30))
        self.assertIn(self.day(H + 1), self.dates())     # 16:00 IST

    def test_older_session_is_never_recorded_after_a_newer_one(self):
        self.run_update(self.panel.iloc[:H + 1])
        self.run_update(self.panel.iloc[:H + 3])
        blank = self.panel.iloc[:H + 3].copy()
        blank.loc[blank.index[-1], self.nse] = np.nan
        before = self.ledger()
        self.assertIn("SKIPPED", self.run_update(blank))
        self.assertEqual(self.ledger(), before)

    def test_partly_posted_session_waits_then_gives_up(self):
        self.run_update(self.panel.iloc[:H + 1])
        raw = self.panel.iloc[:H + 2].copy()
        raw.loc[raw.index[-1], self.nse[:30]] = np.nan
        self.assertIn("WAITING on " + self.day(H + 1), self.run_update(raw))
        self.assertNotIn(self.day(H + 1), self.dates())
        self.assertIn("WARNING", self.run_update(raw, now=raw.index[-1] + pd.Timedelta(days=4)))
        self.assertIn(self.day(H + 1), self.dates())

    def test_empty_ticker_column_cannot_poison_equity(self):
        self.run_update(self.panel.iloc[:H + 1])
        raw = self.panel.iloc[:H + 2].copy()
        raw[self.f.BENCHMARK] = np.nan                   # held by nifty_benchmark
        self.assertIn("WAITING", self.run_update(raw))
        self.run_update(raw, now=raw.index[-1] + pd.Timedelta(days=4))
        self.assertIn(self.day(H + 1), self.dates())
        for name, s in self.ledger()["contestants"].items():
            self.assertTrue(self.f.finite_record(s), name)
        self.assertNotIn("NaN", open(self.f.MARKET_LOG_PATH).read())

    def test_withdrawn_close_is_not_counted_twice(self):
        self.run_update(self.panel.iloc[:H + 1])
        self.run_update(self.panel.iloc[:H + 2])
        raw = self.panel.iloc[:H + 3].copy()
        raw.loc[raw.index[H + 1], self.f.BENCHMARK] = np.nan   # already recorded
        out = self.run_update(raw)
        self.assertIn("withdrawn", out)
        self.assertNotIn(self.day(H + 2), self.dates())

    def test_index_close_is_restored_from_the_archive(self):
        b, d = self.f.BENCHMARK, self.panel.index[H + 1]
        raw = self.panel.iloc[:H + 3].copy()
        raw.loc[d, [b, self.nse[0]]] = np.nan
        os.makedirs("factory_state/archive/pulls")
        path = f"factory_state/archive/pulls/{self.day(H + 1)[:7]}.csv"

        def fill(hour):
            with open(path, "w") as fh:
                fh.write("panel_date,ticker,close,first_seen_utc,pull_id\n")
                for t in (b, self.nse[0]):
                    fh.write(f"{self.day(H + 1)},{t},123.5,{self.day(H + 1)}T{hour}:00Z,1\n")
            with contextlib.redirect_stdout(io.StringIO()):
                return self.f.fill_index_from_archive(raw)
        self.assertEqual(fill("12:40").at[d, b], 123.5)
        self.assertTrue(np.isnan(fill("12:40").at[d, self.nse[0]]))   # stocks never
        self.assertTrue(np.isnan(fill("06:07").at[d, b]))             # mid-session

    def test_download_retries_only_the_empty_ticker(self):
        calls, bad = [], self.nse[0]

        def download(tickers, **kw):
            calls.append(list(tickers))
            px = self.panel[list(tickers)].copy()
            if len(calls) == 1:
                px[bad] = np.nan
            return pd.concat({"Close": px}, axis=1)
        with mock.patch.dict(sys.modules, yfinance=types.SimpleNamespace(download=download)), \
                contextlib.redirect_stdout(io.StringIO()):
            px = self.f.download_closes("1y")
        self.assertEqual(calls[1:], [[bad]])
        self.assertFalse(px[bad].isna().any())


class Learning(Base):
    def stats(self, **kw):
        s = self.f.blank_stats()
        s.update(days_on_rung=126, trades=20, days_in_market=100, sum_ret=-0.05,
                 sum_sq=0.01, equity=0.95)
        s.update(kw)
        return s

    def evolve(self, name, params, **kw):
        reg, con = {name: params}, {name: self.stats(**kw)}
        rows = [dict(strategy="x")] * self.f.EVOLUTION_TOP_N + [dict(strategy=name)]
        bank = {"momentum": {"nifty100": [dict(params=dict(lookback=30))]},
                "input_cost": {"cement": [dict(params=dict(lb=40, drop=-0.08))],
                               "cement:BZ=F": [dict(params=dict(lb=10, drop=-0.05))]}}
        # con lookups for the filler rows are skipped by rank
        return self.f.propose_evolutions(rows, reg, con, bank, 0.25), reg, con

    def test_child_moves_toward_the_bank_and_is_later_scored(self):
        reg0 = self.f.seed_registry()
        born, reg, con = self.evolve("mom_nifty100_lb90", reg0["mom_nifty100_lb90"])
        self.assertEqual(reg[born[0]]["lookback"], 75)   # 90 -> a quarter of the way to 30
        self.assertTrue(con["mom_nifty100_lb90"]["evolved_out"])
        child = con[born[0]]
        child.update(days_on_rung=126, days_in_market=100, sum_ret=0.05, sum_sq=0.01)
        days = [str(d.date()) for d in pd.bdate_range("2027-01-01", periods=126)]
        child["history"] = [[d, 0.0005, 1] for d in days]

        def trust_after(nifty_daily):
            child["trust_scored"] = False
            return self.f.update_advisor_trust(con, {"trust_weight": 0.25, "history": []},
                                               {d: nifty_daily for d in days})["trust_weight"]
        self.assertEqual(trust_after(0.0002), 0.3)
        # Beating a parent that was replaced for doing badly proves nothing if
        # the child still trailed Nifty over its own days.
        self.assertEqual(trust_after(0.0009), 0.2)

    def test_child_retired_early_counts_against_the_advisor(self):
        lineage = dict(mechanism="advisor_evolve", parent_mean_ret=-0.0005)
        con = {"c": self.stats(days_on_rung=40, retired=True, sum_ret=-0.12, lineage=lineage)}
        adv = self.f.update_advisor_trust(con, {"trust_weight": 0.25, "history": []}, {})
        self.assertEqual(adv["trust_weight"], 0.2)

    def test_crude_strategy_learns_from_crude_not_steel(self):
        p = self.f.seed_registry()["input_cost_crude_cement"]
        born, reg, _ = self.evolve("input_cost_crude_cement", p)
        self.assertEqual(reg[born[0]]["lb"], 18)         # 20 toward 10, not toward 40

    def test_damaged_record_teaches_nothing(self):
        p = self.f.seed_registry()["mom_nifty100_lb90"]
        born, _, con = self.evolve("mom_nifty100_lb90", p, equity=math.nan)
        self.assertEqual(born, [])
        lineage = dict(mechanism="advisor_evolve", parent_mean_ret=math.nan)
        adv = self.f.update_advisor_trust({"c": self.stats(lineage=lineage)},
                                          {"trust_weight": 0.25, "history": []}, {})
        self.assertEqual(adv["history"], [])

    def small_group(self, daily_gap, days=126, name="mom_nifty100_lb90", **kw):
        """A group too small for the rank rule: Nifty and one strategy that
        returns `daily_gap` more than Nifty a day, with day-to-day noise."""
        dates = [str(d.date()) for d in pd.bdate_range("2026-01-01", periods=days)]
        nifty = [0.01 if i % 3 else -0.015 for i in range(days)]
        mine = [n + daily_gap + (0.007 if i % 2 else -0.007) for i, n in enumerate(nifty)]
        kw.setdefault("days_on_rung", days)
        reg = {k: self.f.seed_registry()[k] for k in ("nifty_benchmark", name)}
        con = {"nifty_benchmark": self.stats(history=[[d, r, 1] for d, r in zip(dates, nifty)]),
               name: self.stats(history=[[d, r, 1] for d, r in zip(dates, mine)], **kw)}
        rows = [dict(strategy=name), dict(strategy="nifty_benchmark")]
        bank = {"momentum": {"nifty100": [dict(params=dict(lookback=30))]}}
        return self.f.propose_evolutions(rows, reg, con, bank, 0.25), reg, con

    def test_small_group_replaces_a_strategy_clearly_behind_nifty(self):
        born, reg, con = self.small_group(-0.002)
        self.assertEqual(born, ["mom_nifty100_lb90_evo1"])
        self.assertEqual(reg[born[0]]["lookback"], 75)
        self.assertEqual(reg["mom_nifty100_lb90"]["lookback"], 90)   # never edited
        self.assertTrue(con["mom_nifty100_lb90"]["evolved_out"])
        self.assertFalse(con["nifty_benchmark"]["retired"])

    def test_small_group_keeps_a_strategy_that_may_just_be_unlucky(self):
        self.assertEqual(self.small_group(-0.0005)[0], [])           # behind, within luck
        self.assertEqual(self.small_group(0.002)[0], [])             # ahead
        self.assertEqual(self.small_group(-0.002, days=125)[0], [])  # too early
        self.assertEqual(self.small_group(-0.002, trades=9)[0], [])
        self.assertEqual(self.small_group(-0.002, rung=1)[0], [])    # real money

    def test_monthly_test_is_never_adjusted(self):
        # A2_monthly_momentum.md fixes its rules for the whole test.
        self.assertEqual(self.small_group(-0.002, name="mom_nifty100_monthly")[0], [])

    def test_every_live_family_has_a_training_bucket(self):
        import advisors
        trained = {(fn, self.f.bank_key(p)) for fn, _, p in advisors.build_grid()}
        for name, p in self.f.seed_registry().items():
            if p["fn"] in ("event_drift", "momentum", "input_cost"):
                self.assertIn((p["fn"], self.f.bank_key(p)), trained, name)


class Monitoring(unittest.TestCase):
    def test_nan_record_is_an_error(self):
        led = {"contestants": {"ok": {"equity": 1.0}, "bad": {"equity": math.nan}}}
        got = health_check.check_finite_records("equity_nse", led)
        self.assertEqual([g[0] for g in got], ["error"])
        self.assertIn("bad", got[0][1])
        self.assertNotIn("ok,", got[0][1])

    def test_staleness_ignores_weekends(self):
        def level(last, today):
            fake = mock.Mock(wraps=dt, date=dt.date, timedelta=dt.timedelta, timezone=dt.timezone)
            fake.datetime = mock.Mock()
            fake.datetime.now.return_value = dt.datetime(*today, tzinfo=dt.timezone.utc)
            led = {"contestants": {"a": {"history": [[last, 0, 1]]}}}
            with mock.patch.object(supervisor_check, "datetime", fake):
                return supervisor_check.check_pipeline_staleness("", ledger_data=led)[0][0]
        self.assertEqual(level("2026-12-17", (2026, 12, 21)), "info")   # Thu -> Mon
        self.assertEqual(level("2026-12-17", (2026, 12, 23)), "error")  # Thu -> Wed


class Repair(unittest.TestCase):
    def test_rebuild_restores_the_true_totals(self):
        R, f = repair_nan_records, repair_nan_records.factory
        days = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]
        closes = {d: {"A": c} for d, c in zip(days, (100.0, 101.0, 99.0, 102.0))}
        good = f.blank_stats()
        versions = []
        for i, d in enumerate(days):
            after = {} if i == 3 else {"A": 1.0}
            net = R.day_return(d, good["positions"], after, closes, f.LADDER[1])
            good["equity"] *= 1 + round(net, 6)
            good["peak"] = max(good["peak"], good["equity"])
            good["sum_ret"] += round(net, 6)
            good["sum_sq"] += round(net, 6) ** 2
            good["positions"] = after
            good["history"].append([d, round(net, 6), round(good["equity"], 5)])
            versions.insert(0, {"contestants": {"s": json.loads(json.dumps(good))}})
        broken = json.loads(json.dumps(good))
        broken.update(equity=math.nan, sum_ret=math.nan, sum_sq=math.nan)
        broken["history"][2][1:] = [math.nan, math.nan]
        broken["history"][3][2] = math.nan
        recorded = {d: d + "T20:00:00Z" for d in days}
        fixed = R.rebuild("s", broken, versions, closes, [], recorded, {days[2]})
        for k in ("equity", "peak", "sum_ret", "sum_sq"):
            self.assertAlmostEqual(fixed[k], good[k], places=9, msg=k)
        self.assertEqual(fixed["history"], good["history"])
        with self.assertRaises(ValueError):             # refuses without prices
            R.rebuild("s", broken, versions, {}, [], recorded, {days[2]})


if __name__ == "__main__":
    unittest.main()

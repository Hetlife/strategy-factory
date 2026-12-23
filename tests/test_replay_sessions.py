"""tools/replay_sessions.py: a ledger with missed sessions, replayed from before
the gap, must equal the ledger of an engine that never missed one."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from synthetic_panel import make_panel  # noqa: E402
from tools import replay_sessions as R  # noqa: E402

f = R.factory
H, NEW = 200, 12


class Replay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="replay_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.panel = make_panel(list(f.ALL_TICKERS), H, NEW, 11, benchmark=f.BENCHMARK)

    def dir(self, name):
        path = os.path.join(self.tmp, name)
        os.makedirs(path)
        return path

    def run_engine(self, name, skip=()):
        """(first-day ledger, final ledger), recording all but `skip` sessions;
        one weekly report after the 7th session."""
        rets, first = self.panel.pct_change(), None
        with R.state_dir(self.dir(name)), contextlib.redirect_stdout(io.StringIO()):
            for i in range(H, H + NEW):
                if i - H not in skip:
                    s = f.load_state()
                    f._record_session(s, self.panel.iloc[:i + 1], rets.iloc[i])
                    f.save_state(s)
                if i - H == 6:
                    f.report()
                first = first or json.loads(json.dumps(f.load_state()))
            return first, f.load_state()

    def replay(self, start, cur, raw):
        report_day = str(self.panel.index[H + 6].date()) + "T23:00:00Z"
        return R.replay(start, cur, raw, [report_day], os.path.join(self.tmp, "gappy"),
                        self.dir("work"))

    def test_replay_equals_a_run_that_missed_nothing(self):
        _, full = self.run_engine("full")
        start, gappy = self.run_engine("gappy", skip=(3, 4, 8))
        self.assertNotEqual(gappy, full)
        new, want = self.replay(start, gappy, self.panel)
        self.assertEqual(new, full)
        self.assertEqual(len(want), NEW - 1)

    def check_across_a_change(self, change_after):
        """Two strategies retired and one added after session `change_after`
        (None: merged, but not yet seen by a live run)."""
        gone, added = ("event_steel_t22", "mom_cement_lb40"), "mom_nifty100_monthly"
        owner, seed = dict(f.RETIRED_BY_OWNER), f.seed_registry_for_profile
        before = {n: w for n, w in owner.items() if n not in gone}
        self.addCleanup(setattr, f, "RETIRED_BY_OWNER", owner)
        self.addCleanup(setattr, f, "seed_registry_for_profile", seed)
        rets = self.panel.pct_change()

        def run(name, skip):
            f.RETIRED_BY_OWNER = before
            f.seed_registry_for_profile = lambda: {
                n: p for n, p in seed().items() if n != added}
            first = None
            with R.state_dir(self.dir(name)), contextlib.redirect_stdout(io.StringIO()):
                for i in range(NEW):
                    if i == change_after:
                        f.RETIRED_BY_OWNER, f.seed_registry_for_profile = owner, seed
                    if i not in skip:
                        s = f.load_state()
                        f._record_session(s, self.panel.iloc[:H + i + 1], rets.iloc[H + i])
                        f.save_state(s)
                    if i == 6:
                        f.report()
                    first = first or json.loads(json.dumps(f.load_state()))
                last = f.load_state()
            f.RETIRED_BY_OWNER, f.seed_registry_for_profile = owner, seed
            return first, last

        _, full = run("full", ())
        start, gappy = run("gappy", (3, 4))
        self.assertNotEqual(gappy, full)
        new, _ = self.replay(start, gappy, self.panel)
        self.assertEqual(new, full)
        self.assertIs(f.RETIRED_BY_OWNER, owner)
        return new, gone, added

    def test_replay_across_retired_and_added_strategies(self):
        new, gone, added = self.check_across_a_change(9)
        for n in gone:
            self.assertTrue(new["contestants"][n]["retired"])
            self.assertEqual(len(new["contestants"][n]["history"]), 9)
        self.assertEqual(len(new["contestants"][added]["history"]), NEW - 9)

    def test_replay_after_a_merge_the_live_run_has_not_seen(self):
        new, gone, added = self.check_across_a_change(None)
        self.assertNotIn(added, new["registry"])
        self.assertFalse(any(new["contestants"][n]["retired"] for n in gone))

    def test_refuses_when_a_price_is_missing(self):
        start, gappy = self.run_engine("gappy", skip=(3,))
        raw = self.panel.copy()
        raw.iloc[H + 5, raw.columns.get_loc(f.BENCHMARK)] = float("nan")
        with self.assertRaisesRegex(ValueError, "missing prices"):
            self.replay(start, gappy, raw)


if __name__ == "__main__":
    unittest.main()

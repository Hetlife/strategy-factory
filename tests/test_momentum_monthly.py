"""A2 mom_nifty100_monthly: when it trades, at which price, and at what cost."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from synthetic_panel import make_panel  # noqa: E402
from tools import replay_sessions as R  # noqa: E402

f = R.factory
NAME, H, NEW = "mom_nifty100_monthly", 200, 45


class MonthlyMomentum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.px = make_panel(list(f.ALL_TICKERS), H, NEW, 7, benchmark=f.BENCHMARK)
        rets, cls.steps = cls.px.pct_change(), []
        with tempfile.TemporaryDirectory() as tmp, R.state_dir(tmp), \
                contextlib.redirect_stdout(io.StringIO()):
            state = f.load_state()
            for i in range(H, H + NEW):
                f._record_session(state, cls.px.iloc[:i + 1], rets.iloc[i])
                c = state["contestants"][NAME]
                cls.steps.append((cls.px.index[i], dict(c["positions"]),
                                  c["trades"], c["history"][-1][1]))
        cls.p = f.seed_registry()[NAME]

    def test_trades_only_at_entry_and_on_the_first_session_of_a_month(self):
        traded = [d for (d, _, n, _), (_, _, before, _) in
                  zip(self.steps[1:], self.steps) if n > before]
        firsts = [b[0] for a, b in zip(self.steps, self.steps[1:])
                  if a[0].month != b[0].month]
        self.assertEqual(self.steps[0][2], 1)
        self.assertGreater(len(firsts), 1)
        self.assertEqual(traded, firsts)

    def test_uses_the_previous_close_and_stays_fully_invested(self):
        self.assertEqual(self.steps[0][1],
                         f.sig_momentum(self.px.iloc[:H], self.p))
        for _, pos, _, _ in self.steps:
            self.assertEqual(len(pos), 10)
            self.assertGreater(min(pos.values()), 0)
            self.assertAlmostEqual(sum(pos.values()), 1.0)

    def test_entry_pays_charges_plus_slippage(self):
        self.assertAlmostEqual(
            self.steps[0][3], -(f.VARIABLE_COST_PER_SIDE + 0.001), places=6)

    def test_kept_names_are_not_traded(self):
        new, held = f.momentum_monthly_next(
            {"A": .5, "B": .5}, {"A": .10, "B": 0.0}, {"A": .5, "C": .5}, True)
        self.assertEqual(new["A"], held["A"])
        self.assertAlmostEqual(new["C"], held["B"])
        self.assertNotIn("B", new)

    def test_only_two_strategies_and_the_benchmark_stay_live(self):
        with tempfile.TemporaryDirectory() as tmp, R.state_dir(tmp), \
                contextlib.redirect_stdout(io.StringIO()):
            con = f.load_state()["contestants"]
        # the six retired earlier through their own losses are live in a fresh ledger
        lost = {"mom_infra_lb40", "mom_infra_lb60", "mom_infra_lb90",
                "mom_pipes_tiles_lb40", "mom_pipes_tiles_lb90", "mom_cement_lb90"}
        self.assertEqual({n for n, c in con.items() if not c["retired"]} - lost,
                         {"nifty_benchmark", "mom_nifty100_lb90", NAME})


class ReplayGuard(unittest.TestCase):
    def test_replay_refuses_across_a_change_of_strategies(self):
        px = make_panel(list(f.ALL_TICKERS), H, 5, 7, benchmark=f.BENCHMARK)
        with tempfile.TemporaryDirectory() as tmp:
            with R.state_dir(tmp), contextlib.redirect_stdout(io.StringIO()):
                old = f.load_state()
            del old["registry"][NAME], old["contestants"][NAME]
            old["contestants"]["event_steel_t30"]["retired"] = False
            with tempfile.TemporaryDirectory() as work, \
                    self.assertRaisesRegex(ValueError, "retired or added since"):
                R.replay(old, old, px, [], tmp, work)


if __name__ == "__main__":
    unittest.main()

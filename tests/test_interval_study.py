"""tools/study_interval_and_costs.py: the simulator's money arithmetic."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import pandas as pd

import advisors
import factory
from tools import study_interval_and_costs as study

N = study.WARMUP + 60


def panel():
    rng = np.random.default_rng(1)
    days = pd.bdate_range("2025-01-01", periods=N)
    px = pd.DataFrame(100 * np.exp(np.cumsum(
        rng.normal(0, 0.012, (N, len(factory.ALL_TICKERS))), 0)),
        days, factory.ALL_TICKERS)
    return px, px.shift(1).fillna(100.0)      # opens at the previous close


class StudyTest(unittest.TestCase):
    def setUp(self):
        self.px, self.op = panel()
        self.n = N - study.WARMUP

    def test_engine_matches_the_shared_backtest(self):
        p = dict(fn="momentum", sector="cement", lookback=40, top_frac=0.34)
        got = study.engine(self.px, study.targets_by_day(self.px, p))
        want, _ = advisors.backtest(self.px, p, warmup=study.WARMUP)
        np.testing.assert_allclose(got, want, atol=1e-12)

    def test_buy_and_hold_earns_the_price_change(self):
        r, turnover, _ = study.simulate(
            self.px, self.op, [{"LT.NS": 1.0}] * self.n, 25_000, 0, 0)
        c = self.px["LT.NS"]
        self.assertAlmostEqual(np.prod(np.add(r, 1)),
                               c.iloc[-1] / c.iloc[study.WARMUP])
        self.assertAlmostEqual(turnover, 1.0)

    def test_fixed_fee_charged_on_sales_only(self):
        flat = self.px * 0 + 100.0
        for weight in (1.0, -1.0):            # long round trip, short round trip
            tg = [{"LT.NS": weight}] * 5 + [{}] * (self.n - 5)
            r, _, _ = study.simulate(flat, flat, tg, 25_000, 0, 25)
            self.assertAlmostEqual(np.prod(np.add(r, 1)), 1 - 25 / 25_000)

    def test_long_only_skips_short_baskets(self):
        r, turnover, invested = study.simulate(
            self.px, self.op, [{"LT.NS": -1.0}] * self.n, 25_000, .001, 15,
            long_only=True)
        self.assertEqual((sum(r), turnover, invested), (0.0, 0.0, 0))


if __name__ == "__main__":
    unittest.main()

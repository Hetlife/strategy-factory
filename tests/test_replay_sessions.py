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

    def test_refuses_when_a_price_is_missing(self):
        start, gappy = self.run_engine("gappy", skip=(3,))
        raw = self.panel.copy()
        raw.iloc[H + 5, raw.columns.get_loc(f.BENCHMARK)] = float("nan")
        with self.assertRaisesRegex(ValueError, "missing prices"):
            self.replay(start, gappy, raw)


if __name__ == "__main__":
    unittest.main()

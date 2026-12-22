"""
REPAIR contestants whose record turned into NaN.

THE PROBLEM (bug_log.md, nan-equity-freezes-contestant): when Yahoo returned a
held ticker's column empty, that day's return became NaN and so did equity,
sum_ret and sum_sq, permanently. Every later day was still recorded correctly in
`history`; only the one NaN day and the running totals are damaged.

WHAT THIS DOES, for damaged contestants only:
  1. finds the last undamaged ledger version in git, which holds the exact
     equity, totals and positions going into the bad day;
  2. recomputes the bad day's return from those positions, the positions the
     next version holds, the closes stored in factory_state/archive/pulls, and
     factory.round_trip_cost();
  3. re-applies the returns already recorded for every later day, and the
     weekly paper holding cost for every archived report since.
No trade is invented: the positions are the ones actually recorded. Healthy
contestants, the registry, days_on_rung and trades are never touched. If a price
or a ledger version is missing it refuses and leaves that contestant alone.

`--check NAME` rebuilds a HEALTHY contestant the same way from an earlier
version and prints rebuilt vs. actual, as evidence that the method is right.

USAGE:
    python tools/repair_nan_records.py                    # dry run
    python tools/repair_nan_records.py --apply            # write (backup first)
    python tools/repair_nan_records.py --check NAME DATE  # validate the method
"""
import argparse
import csv
import glob
import json
import math
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import factory  # noqa: E402

LEDGER = "factory_state/ledger.json"


def stored_closes(root=REPO_ROOT):
    """{date: {ticker: close}} from the pull archive; the newest non-blank
    value for a (date, ticker) wins."""
    out = {}
    for path in sorted(glob.glob(os.path.join(root, "factory_state/archive/pulls/*.csv"))):
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh):
                if row["close"]:
                    out.setdefault(row["panel_date"], {})[row["ticker"]] = float(row["close"])
    return out


def run_times(root=REPO_ROOT):
    """(times of weekly reports, {session date: time it was recorded}). A session
    is often recorded only after the Sunday report that follows it, so the order
    things were applied in comes from run times, never from session dates."""
    reports, recorded = [], {}
    for path in sorted(glob.glob(os.path.join(root, "factory_state/archive/runs/*.jsonl"))):
        with open(path) as fh:
            runs = [json.loads(line) for line in fh if line.strip()]
        reports += [r["ts_utc"] for r in runs if r["outcome"] == "reported"]
        recorded.update({r["recorded_date"]: r["ts_utc"] for r in runs if r["recorded_date"]})
    return reports, recorded


def ledger_versions(root=REPO_ROOT, limit=150):
    """Earlier ledgers from git, newest first."""
    shas = subprocess.run(["git", "log", f"-{limit}", "--format=%H", "--", LEDGER],
                          cwd=root, check=True, capture_output=True, text=True).stdout.split()
    for sha in shas:
        text = subprocess.run(["git", "show", f"{sha}:{LEDGER}"], cwd=root, check=True,
                              capture_output=True, text=True).stdout
        yield json.loads(text)


def day_return(date, before, after, closes, capital):
    """Net return on `date`: positions `before` earn the day's move, and moving
    to positions `after` costs what factory.update() would have charged."""
    gross = 0.0
    for t, w in before.items():
        # previous close = the last one available, as ffill() does over holidays
        prev = max((d for d in closes if d < date and t in closes[d]), default=None)
        if prev is None or t not in closes.get(date, {}):
            raise ValueError(f"no stored close for {t} around {date}")
        gross += w * (closes[date][t] / closes[prev][t] - 1)
    tickers = set(before) | set(after)
    turn = sum(abs(after.get(t, 0) - before.get(t, 0)) for t in tickers)
    sold = sum(1 for t in tickers if after.get(t, 0) < before.get(t, 0) - 1e-9)
    return gross - factory.round_trip_cost(turn, sold, capital)


def rebuild(name, broken, versions, closes, reports, recorded, recompute):
    """New stats dict for `broken`. `recompute` = dates whose net return is
    derived from prices; all later rows reuse the recorded return."""
    first = min(recompute)
    start, positions_after = None, {}
    for v in versions:                                   # newest -> oldest
        s = v["contestants"].get(name)
        if not s or not s["history"]:
            continue
        last = s["history"][-1][0]
        if last >= first:
            # A Sunday report re-saves the same positions, so any version whose
            # newest row is `last` gives the positions decided on that day.
            positions_after[last] = s["positions"]
        else:
            start = s
            break
    if start is None or not factory.finite_record(start):
        raise ValueError(f"no undamaged ledger version from before {first}")

    s = json.loads(json.dumps(broken))
    for k in ("equity", "peak", "sum_ret", "sum_sq"):
        s[k] = start[k]
    prev_date, prev_pos = start["history"][-1][0], start["positions"]
    dates = [prev_date] + [r[0] for r in s["history"] if r[0] >= first]
    if any(d not in recorded for d in dates):
        raise ValueError("the run archive does not cover every day since the damage")
    # `start` may already carry the weekly cost of reports run after its last row.
    already = round(math.log(start["equity"] / start["history"][-1][2])
                    / math.log(1 - factory.PAPER_HOLDING_TAX_WEEKLY))
    reports = [t for t in reports if t > recorded[prev_date]][already:]

    def tax(times):
        if s["rung"] == 0:
            s["equity"] *= (1 - factory.PAPER_HOLDING_TAX_WEEKLY) ** times

    tax(sum(1 for t in reports if t < recorded[first]))
    rows = [r for r in s["history"] if r[0] >= first]
    for i, row in enumerate(rows):
        date = row[0]
        if date in recompute:
            if date not in positions_after:
                raise ValueError(f"no ledger version with the positions of {date}")
            row[1] = round(day_return(date, prev_pos, positions_after[date], closes,
                                      factory.LADDER[max(s["rung"], 1)]), 6)
        prev_pos = positions_after.get(date, prev_pos)
        s["equity"] *= 1 + row[1]
        s["peak"] = max(s["peak"], s["equity"])
        s["sum_ret"] += row[1]
        s["sum_sq"] += row[1] ** 2
        row[2] = round(s["equity"], 5)
        until = recorded[rows[i + 1][0]] if i + 1 < len(rows) else "9999"
        tax(sum(1 for t in reports if recorded[date] < t < until))
    if not factory.finite_record(s):
        raise ValueError("still not finite after the rebuild")
    return s


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--check", nargs=2, metavar=("NAME", "DATE"))
    args = ap.parse_args(argv)
    path = os.path.join(REPO_ROOT, LEDGER)
    with open(path) as fh:
        ledger = json.load(fh)
    con = ledger["contestants"]
    closes, (reports, recorded) = stored_closes(), run_times()

    if args.check:
        name, date = args.check
        new = rebuild(name, con[name], ledger_versions(), closes, reports,
                      recorded, {date})
        for k in ("equity", "peak", "sum_ret", "sum_sq"):
            print(f"{name} {k}: actual {con[name][k]:.6f}  rebuilt {new[k]:.6f}")
        return 0

    fixed, failed = {}, 0
    for name, s in con.items():
        if factory.finite_record(s):
            continue
        dates = {r[0] for r in s["history"] if not math.isfinite(r[1])}
        try:
            if not dates:
                raise ValueError("totals are NaN but no history row is")
            new = rebuild(name, s, ledger_versions(), closes, reports,
                          recorded, dates)
        except ValueError as e:
            print(f"{name}: NOT repaired -- {e}")
            failed += 1
            continue
        for r in new["history"]:
            if r[0] in dates:
                print(f"{name}: {r[0]} return NaN -> {r[1]:+.6f}")
        print(f"{name}: equity -> {new['equity']:.5f}, peak {s['peak']:.5f} -> {new['peak']:.5f}")
        fixed[name] = new
    if not fixed and not failed:
        print("No damaged records.")
    if fixed and args.apply:
        if factory.kill_switch_active():
            print("KILL SWITCH ACTIVE -- nothing written.")
            return 1
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shutil.copy(path, os.path.join(REPO_ROOT, f"factory_state/ledger.backup.{stamp}.json"))
        con.update(fixed)
        factory.save_json(path, ledger)
        print(f"Wrote {len(fixed)} repaired record(s); backup taken.")
    elif fixed:
        print("DRY RUN -- nothing written. Re-run with --apply.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

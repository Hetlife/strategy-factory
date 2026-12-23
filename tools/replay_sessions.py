"""
REPLAY every session after a given date, to fill in the ones the old daily run
never recorded (bug_log.md, sessions-lost-to-late-runs).

A missed day cannot just be inserted: the positions held into and out of it
change the following day's result too. So this restarts from the ledger exactly
as it stood on --since (from git) and runs the engine's own code forward over
complete prices: factory._record_session() for each finished session, and
factory.report() on each Sunday it really ran. No signal sees past its own
session. Side effect, intended: days first recorded from mid-session or
incomplete prices are corrected as well. What Yahoo originally served stays in
factory_state/archive/pulls; the old ledger is backed up and in git.

It works in a temp copy and refuses to write if a price is missing, a session
is absent or duplicated, a registry entry changed, or anything before --since
differs. Needs real prices, so run it from Acceleration Tools.

USAGE:
    python tools/replay_sessions.py --since 2026-11-05            # dry run
    python tools/replay_sessions.py --since 2026-11-05 --apply
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import factory  # noqa: E402
from tools.repair_nan_records import ledger_versions, run_times  # noqa: E402

FILES = ("ledger.json", "market_log.json", "advisor_state.json", "parameter_bank.json")


def newest_date(ledger):
    return max((r[0] for c in ledger["contestants"].values() for r in c["history"]),
               default="")


@contextlib.contextmanager
def state_dir(path):
    """Point factory at another state directory for the duration."""
    names = dict(STATE_DIR=path, MARKET_LOG_PATH=os.path.join(path, FILES[1]),
                 ADVISOR_STATE_PATH=os.path.join(path, FILES[2]),
                 PARAM_BANK_PATH=os.path.join(path, FILES[3]))
    old = {k: getattr(factory, k) for k in names}
    try:
        for k, v in names.items():
            setattr(factory, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(factory, k, v)


@contextlib.contextmanager
def strategies_as_of(ledger):
    """Stop load_state() applying today's retirements and new strategies to an
    old ledger: that would erase real history, or invent it."""
    seed, retired = factory.seed_registry_for_profile, factory.RETIRED_BY_OWNER
    factory.seed_registry_for_profile = lambda: {
        n: p for n, p in seed().items() if n in ledger["registry"]}
    factory.RETIRED_BY_OWNER = {}
    try:
        yield
    finally:
        factory.seed_registry_for_profile, factory.RETIRED_BY_OWNER = seed, retired


def replay(start, current, raw, reports, src, work):
    """Replayed ledger. `raw` is the unfilled price panel; `src` holds the live
    state files; everything is written under `work`."""
    since, until = newest_date(start), newest_date(current)
    px = raw.dropna(how="all").ffill()
    core = [t for t in px.columns if t not in factory.MACRO_PROXIES]
    rets = px.pct_change()
    still = rets[core].fillna(0.0).eq(0.0).mean(axis=1)
    days = [d for d in px.index[still < factory.PHANTOM_UNCHANGED_FRACTION]
            if since < str(d.date()) <= until]
    holes = {str(d.date()): [t for t in core if factory.pd.isna(raw.at[d, t])] for d in days}
    holes = {d: t for d, t in holes.items() if t}
    if holes:
        raise ValueError(f"missing prices, refusing to replay: {holes}")

    for name in FILES[1:]:
        if os.path.exists(os.path.join(src, name)):
            shutil.copy(os.path.join(src, name), work)
    # Het's own retirements since then: retired after their last recorded day
    left = {n: (c["history"][-1][0] if c["history"] else since, c["retired_reason"])
            for n, c in current["contestants"].items()
            if str(c.get("retired_reason", "")).startswith("owner decision")
            and n in start["contestants"] and not start["contestants"][n]["retired"]}
    with state_dir(work), strategies_as_of(start):
        factory.save_state(start)
        events = [(str(d.date()), 0, d) for d in days] + \
                 [(t[:10], 1, None) for t in reports if since < t[:10]]
        for _, is_report, day in sorted(events, key=lambda e: e[:2]):
            with contextlib.redirect_stdout(io.StringIO()):
                if is_report:
                    factory.report()
                else:
                    state = factory.load_state()
                    for name, (last, reason) in left.items():
                        if str(day.date()) > last and not state["contestants"][name]["retired"]:
                            state["contestants"][name].update(retired=True, retired_reason=reason)
                    factory._record_session(state, px.loc[:day], rets.loc[day])
                    factory.save_state(state)
        new = factory.load_state()
        for name, (_, reason) in left.items():
            new["contestants"][name].update(retired=True, retired_reason=reason)
        for name in current["registry"].keys() - start["registry"].keys():
            new["registry"][name] = current["registry"][name]
            new["contestants"][name] = current["contestants"][name]
        log = factory.load_json(factory.MARKET_LOG_PATH, {})
        factory.save_json(factory.MARKET_LOG_PATH, dict(sorted(log.items())))

    want = [str(d.date()) for d in days]
    if new["registry"] != current["registry"]:
        raise ValueError("the replay changed the registry")
    for name, c in new["contestants"].items():
        got = [r[0] for r in c["history"] if r[0] > since]
        # a mid-window retirement or fresh paper attempt shortens the run
        if got != want[len(want) - len(got):] and got != want[:len(got)]:
            raise ValueError(f"{name}: sessions missing or out of order")
        if not factory.finite_record(c):
            raise ValueError(f"{name}: record is not finite")
    if [r[0] for r in new["contestants"]["nifty_benchmark"]["history"]
            if r[0] > since] != want:
        raise ValueError("benchmark does not cover every session")
    return new, want


def show(current, new, since, want):
    a, b = current["contestants"], new["contestants"]
    bench = a["nifty_benchmark"]["history"]
    before = {r[0]: r[1] for r in bench if r[0] > since}
    print(f"Sessions after {since}: {len(want)} replayed, "
          f"added {[d for d in want if d not in before]}")
    print("Nifty's move on days whose recorded result changes by over 0.02%:")
    for r in b["nifty_benchmark"]["history"]:
        if r[0] in before and abs(r[1] - before[r[0]]) > 2e-4:
            print(f"  {r[0]}: {before[r[0]]:+.4%} -> {r[1]:+.4%}")
    print(f"\n{'strategy':26}{'equity':>17}{'days':>12}{'trades':>10}{'failures':>10}  status")
    for n in a:
        x, y = a[n], b[n]
        if json.dumps(x, sort_keys=True) == json.dumps(y, sort_keys=True):
            continue
        flag = "" if x["retired"] == y["retired"] else (
            "NOW RETIRED" if y["retired"] else "NO LONGER RETIRED")
        print(f"{n:26}{x['equity']:8.4f}->{y['equity']:.4f}"
              f"{x['days_on_rung']:6}->{y['days_on_rung']:<4}{x['trades']:4}->{y['trades']:<4}"
              f"{x['paper_failures']:4}->{y['paper_failures']:<4} {flag}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True, help="last session to keep as recorded")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    src = os.path.join(REPO_ROOT, "factory_state")
    with open(os.path.join(src, "ledger.json")) as fh:
        current = json.load(fh)
    # oldest version whose newest session is --since: before any later report
    matches = [v for v in ledger_versions() if newest_date(v) == args.since]
    if not matches:
        print(f"No ledger version in git ends on {args.since}.")
        return 1
    raw = factory.fill_index_from_archive(factory.download_closes("1y"))
    raw = raw[raw.index <= factory._last_closed_day()]
    with tempfile.TemporaryDirectory() as work:
        try:
            new, want = replay(matches[-1], current, raw, run_times()[0], src, work)
        except ValueError as e:
            print(f"NOT replayed -- {e}")
            return 1
        show(current, new, args.since, want)
        if not args.apply:
            print("\nDRY RUN -- nothing written. Re-run with --apply.")
            return 0
        if factory.kill_switch_active():
            print("KILL SWITCH ACTIVE -- nothing written.")
            return 1
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        shutil.copy(os.path.join(src, "ledger.json"),
                    os.path.join(src, f"ledger.backup.{stamp}.json"))
        for name in ("ledger.json", "market_log.json"):
            shutil.copy(os.path.join(work, name), os.path.join(src, name))
        print("\nWritten; backup taken.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

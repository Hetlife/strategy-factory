"""
STUDY (read-only): are the live strategies traded at the right interval, and
do they survive costs and orders that could really be placed?

Asked by Het 2026-12-23 ("make sure we are looking at the right assets in the
right intervals and consider every possible option and cost"). Written up in
docs/research/Q7_assets_intervals_costs.md.

USE IT TO KILL OR SIMPLIFY, NEVER TO PROMOTE OR TO PICK PARAMETERS (Law 1).
Signals are the live sig_* functions with the live registry parameters; only
the assumptions about HOW they are traded vary. Today's index membership is
applied to the past, which flatters momentum.

What is compared, for each live strategy, over advisors.TRAIN_PERIOD:
  engine        what update() books: fills at the same close the signal needs
  engine_gross  the same with zero cost
  open_gross    fills at the NEXT session's open (the first price a person
                could get after seeing the close), zero cost
  open_cost     the same, with the statutory + depository costs in factory.py
  real          the same, plus SLIPPAGE_PER_SIDE
  real_long     `real` with short baskets skipped (retail cannot hold a cash
                short overnight in India)
  weekly/monthly  `real_long`, but acting on the signal only every 5 / 21
                sessions, averaged over every possible start day

  basket          equal weight in the strategy's own universe, zero cost. Same
                survivorship flattery, so it is the fair yardstick for picking

Between trades holdings drift; only names entering or leaving are traded.
Needs market data, so it runs on GitHub Actions (Acceleration Tools workflow,
choice `interval-study`). Writes nothing.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pandas as pd

import advisors
import factory

WARMUP = 130                 # same as advisors.backtest()
SLIPPAGE_PER_SIDE = 0.0010   # ASSUMPTION, not measured: spread + impact
ETF = "NIFTYBEES.NS"         # the investable benchmark (reinvests dividends)


def fetch(period):
    import yfinance as yf
    raw = yf.download(sorted(set(factory.ALL_TICKERS) | {ETF}), period=period,
                      auto_adjust=True, progress=False)
    close, open_ = raw["Close"], raw["Open"]
    core = [t for t in close.columns if t not in factory.MACRO_PROXIES]
    # Brent trades on NSE holidays; keep sessions most Indian names traded in.
    real = close[core].notna().mean(axis=1) > 0.5
    close = close.ffill()[real]
    open_ = open_[real].fillna(close.shift(1))
    return close, open_


def targets_by_day(px, params):
    """Signal at each session's close, using only prices up to that close."""
    fn = factory.IMPLS[params["fn"]]
    return [fn(px.iloc[:i + 1], params) for i in range(WARMUP, len(px))]


def engine(px, targets, cost=True):
    """factory.update()'s own convention: weights set at the signal's close."""
    rets = px.pct_change().iloc[WARMUP:].fillna(0.0)
    days = rets.to_dict("records")
    pos, out = {}, []
    for r, tgt in zip(days, targets):
        net = sum(w * r.get(t, 0.0) for t, w in pos.items())
        names = set(pos) | set(tgt)
        turn = sum(abs(tgt.get(t, 0) - pos.get(t, 0)) for t in names)
        sold = sum(tgt.get(t, 0) < pos.get(t, 0) - 1e-9 for t in names)
        if cost:
            net -= factory.round_trip_cost(turn, sold, factory.LADDER[1])
        out.append(net)
        pos = tgt
    return out


def simulate(px, op, targets, capital, variable, dp, every=1, offset=0,
             long_only=False):
    """Act on yesterday's signal at today's open. Returns (daily returns,
    total turnover, days with a holding). Holdings are fractions of NAV."""
    prev = px.shift(1)
    overnight = (op / prev - 1).iloc[WARMUP:].fillna(0.0).to_dict("records")
    intraday = (px / op - 1).iloc[WARMUP:].fillna(0.0).to_dict("records")
    hold, cash, last = {}, 1.0, {}
    out, turnover, invested = [], 0.0, 0
    for i in range(len(targets)):
        nav0 = cash + sum(hold.values())
        hold = {t: v * (1 + overnight[i].get(t, 0.0)) for t, v in hold.items()}
        if i > 0 and (i - 1) % every == offset:
            tgt = targets[i - 1]
            if long_only:
                tgt = {t: w for t, w in tgt.items() if w > 0}
            nav = cash + sum(hold.values())
            traded, sells = 0.0, 0
            for t in [t for t in hold if last.get(t) != tgt.get(t)]:
                v = hold.pop(t)
                cash += v
                traded += abs(v)
                sells += v > 0          # buying back a short is not a sale
            new = [t for t in tgt if t not in hold]
            for t in new:
                v = tgt[t] * nav
                if v > 0:
                    v = min(v, max(cash, 0.0) / (len(new) - new.index(t)))
                else:
                    sells += 1
                hold[t] = v
                cash -= v
                traded += abs(v)
            # As in the engine, the book is costed as if it always held
            # `capital`, so the fixed fee stays the same share of it.
            cash -= traded * variable + nav * sells * dp / capital
            turnover += traded / nav
            last = dict(tgt)
        hold = {t: v * (1 + intraday[i].get(t, 0.0)) for t, v in hold.items()}
        invested += bool(hold)
        out.append((cash + sum(hold.values())) / nav0 - 1)
    return out, turnover, invested


def stats(r):
    eq = peak = 1.0
    dd = 0.0
    for x in r:
        eq *= 1 + x
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    return dict(cagr=eq ** (252 / len(r)) - 1 if eq > 0 else -1.0, dd=dd)


def tstat(a, b):
    d = pd.Series(a) - pd.Series(b)
    return d.mean() / d.std() * math.sqrt(len(d)) if d.std() > 0 else 0.0


def main():
    px, op = fetch(advisors.TRAIN_PERIOD)
    n = len(px) - WARMUP
    print(f"{len(px)} sessions, {px.index[0].date()} -> {px.index[-1].date()}; "
          f"{n} scored. Slippage assumed {SLIPPAGE_PER_SIDE:.2%} per side.")
    empty = [t for t in px.columns if px[t].isna().all()]
    print(f"Tickers with no data: {empty}")
    bench = {t: px[t].pct_change().iloc[WARMUP:].fillna(0.0).tolist()
             for t in (factory.BENCHMARK, ETF)}
    for t, r in bench.items():
        s = stats(r)
        print(f"BUY AND HOLD {t:12} CAGR {s['cagr']:+.1%}  max fall {s['dd']:.1%}")
    signal_px = px[factory.ALL_TICKERS]
    var, dp = factory.VARIABLE_COST_PER_SIDE, factory.DP_CHARGE_PER_SCRIP
    real = var + SLIPPAGE_PER_SIDE
    state = factory.load_state()
    live = [k for k, p in state["registry"].items() if not p.get("permanent")
            and p["fn"] != "momentum_monthly"
            and not state["contestants"].get(k, {}).get("retired")]
    fmt = "{:<24}{:>8}{:>8}{:>8}{:>8}{:>8}{:>8}{:>8}{:>8}{:>8}{:>7}{:>6}{:>7}{:>7}"
    print("\nCAGR at Rs 25,000 (rung 1). turn = NAV traded per year, both sides."
          "\nt = t-stat of daily `real_long` minus " + ETF +
          "; t_mth = monthly variant minus basket")
    print(fmt.format("strategy", "engine", "e_gross", "o_gross", "o_cost",
                     "real", "r_long", "weekly", "month", "basket", "turn",
                     "in%", "t", "t_mth"))
    p = lambda x: f"{x:+.1%}"
    sizes = []
    for name in sorted(live):
        params = state["registry"][name]
        tg = targets_by_day(signal_px, params)
        cap = factory.LADDER[1]
        c = lambda r: p(stats(r)["cagr"])
        def rotated(every, capital):
            runs = [simulate(px, op, tg, capital, real, dp, every, o, True)
                    for o in range(every)]
            return (sum(stats(r[0])["cagr"] for r in runs) / every,
                    [sum(d) / every for d in zip(*(r[0] for r in runs))])
        basket = (px[factory.UNIVERSE[params["sector"]]].pct_change()
                  .iloc[WARMUP:].mean(axis=1).fillna(0.0).tolist())
        month, month_days = rotated(21, cap)
        rl, turn, inv = simulate(px, op, tg, cap, real, dp, long_only=True)
        print(fmt.format(
            name, c(engine(px, tg)), c(engine(px, tg, cost=False)),
            c(simulate(px, op, tg, cap, 0, 0)[0]),
            c(simulate(px, op, tg, cap, var, dp)[0]),
            c(simulate(px, op, tg, cap, real, dp)[0]),
            c(rl), p(rotated(5, cap)[0]), p(month), c(basket),
            f"{turn / n * 252:.0f}x", f"{inv / n:.0%}",
            f"{tstat(rl, bench[ETF]):.1f}",
            f"{tstat(month_days, basket):.1f}"), flush=True)
        if params["fn"] == "momentum":
            sizes.append((name, [
                (k, [p(rotated(k, s)[0]) for s in factory.LADDER[1:]])
                for k in (1, 5, 21)]))
    print("\nMOMENTUM, `real_long`, CAGR by capital "
          + str(factory.LADDER[1:]))
    for name, rows in sizes:
        for k, v in rows:
            print(f"  {name:<24} every {k:>2} sessions  {v}")


if __name__ == "__main__":
    main()

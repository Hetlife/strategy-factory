"""
STRATEGY FACTORY v2 - self-evolving edition (SevaaConnect Algo Project)
=======================================================================
A tournament of paper-traded strategies that improves itself by SELECTION:
  * seeds a grid of strategy variants automatically (18+ contestants)
  * auto-retires strategies that fail twice on paper
  * when a strategy earns real-capital rungs, auto-breeds "children" with
    neighbouring parameters - children start at paper and must earn promotion
  * never edits a live strategy (the #1 cause of curve-fit blowups)

USAGE:  python factory.py update   (daily, after market close - cron/Actions)
        python factory.py report   (weekly scoreboard + auto promotions)
State lives in ./factory_state/ledger.json
"""
import json, sys, os, random, math
from statistics import NormalDist
import numpy as np
import pandas as pd

# ---------------- asset-class profile (CE-1-02) -------------------------
# The universe, benchmark, calendar flag, state dir and the variable-cost /
# tax constants come from profiles/<FACTORY_PROFILE>.json. Unset means
# "equity_nse", whose JSON holds exactly the values that used to be literals
# here. RULES, LADDER and COST_PER_SIDE are NOT profile-driven: they stay
# literal below.
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from profiles import load_profile, ProfileError, DEFAULT_PROFILE
FACTORY_PROFILE = os.environ.get("FACTORY_PROFILE") or DEFAULT_PROFILE
try:
    _PROFILE = load_profile(FACTORY_PROFILE,
                            os.path.join(_HERE, "profiles"))
except ProfileError as _e:
    sys.exit(f"factory.py: {_e}")
# A non-default profile keeps its state under factory_state/<profile>/ so the
# equity ledger path never moves.
STATE_DIR = (_PROFILE["STATE_DIR"] if FACTORY_PROFILE == DEFAULT_PROFILE
             else os.path.join("factory_state", FACTORY_PROFILE))
TRADES_WEEKENDS = bool(_PROFILE.get("trades_weekends", False))
COST_PER_SIDE = 0.0019            # legacy flat-rate constant, kept for reference/
                                   # display only -- update() no longer charges
                                   # against this directly, see round_trip_cost().
                                   # See EXECUTION_PLAN.md P0-1: a flat percentage
                                   # understates real Indian equity delivery costs
                                   # by up to ~3x at the position sizes LADDER
                                   # rung 1 actually implies, because real costs
                                   # have a FIXED component (the DP charge) that
                                   # a flat rate can't represent.
VARIABLE_COST_PER_SIDE = _PROFILE["VARIABLE_COST_PER_SIDE"]  # STT+exchange txn+stamp+GST, ~0.222% round
                                   # trip / 2, charged per side on traded notional
DP_CHARGE_PER_SCRIP = _PROFILE["DP_CHARGE_PER_SCRIP"]  # Rs, FIXED, once per scrip per sell-day --
                                   # this is the fixed component a flat-percentage
                                   # model misses entirely
BENCHMARK = _PROFILE["BENCHMARK"]
MAX_CONTESTANTS = 40              # cap so the arena stays readable

# NOTE (moved with the literal): provenance of the nifty100 list now in
# profiles/equity_nse.json, kept here because it is history, not data:
# 2026-08-29 (Het: "add a Nifty 100 momentum contestant, mechanism
# first"). Originally built from training knowledge (~93 names) since
# this sandbox's egress proxy blocks nseindia.com/wikipedia.org/
# smallcase.com -- then VERIFIED AND CORRECTED FOR REAL the same day
# via tools/diagnose_nifty100_official_list.py on a GitHub Actions
# runner, which fetched NSE's own official published Nifty 100
# constituent CSV directly (nsearchives.nseindia.com, NSE's own
# domain, not a third-party mirror or a Yahoo Finance inference).
# This is now a BYTE-EXACT match to that real fetch (100 symbols),
# not an approximation: the diagnostic's diff (20 real constituents
# missing from the training-knowledge guess, 13 the guess had that
# have since dropped out of the index) was applied in full, with
# each addition confirmed against NSE's own company-name column --
# not just resolved-or-not on Yahoo Finance. Two corrections worth
# recording explicitly because they overturned an earlier guess:
# TATAMOTORS.NS (real 404 on Yahoo, flagged earlier as an assumed
# demerger) is CONFIRMED replaced by two real, currently-listed
# entities from Tata Motors' 2025 split -- TMCV.NS ("Tata Motors
# Ltd.") and TMPV.NS ("Tata Motors Passenger Vehicles Ltd."), both
# added. LTIM.NS/LTIMindtree is CONFIRMED genuinely absent from the
# current Nifty 100 (not a ticker rename -- likely dropped out by
# market-cap ranking) -- LTM.NS turned up in the official list but
# its NSE company name is "LTM Ltd.", an unrelated company, so it
# was NOT used as a substitute; it's included here only because it's
# a real, separate, current Nifty 100 constituent in its own right.
# Since this is a byte-exact, dated snapshot of a market-cap-ranked
# index, it WILL drift again as NSE reconstitutes the index
# (typically semi-annually) -- re-run the same diagnostic to refresh
# it rather than hand-editing entries, and don't assume this list is
# still exactly current more than a few months after 2026-08-29.
UNIVERSE = _PROFILE["UNIVERSE"]   # literal moved to profiles/equity_nse.json (CE-1-02)
# Macro cost proxies (not tradeable sectors -- fetched alongside the
# equity panel purely so sig_input_cost can read them as `proxy`).
# 2026-08-26 (Het: "add gold and petrol prices... we can use them as
# indicators"). Crude oil (Brent, global benchmark India's imports price
# off) has a direct, well-established mechanism: cement kilns and steel
# furnaces are energy-intensive, so falling crude -> falling fuel/energy
# input costs -> margin tailwind, same "cost proxy drops -> buy sector"
# shape as the existing input_cost_lag hypothesis. Gold intentionally NOT
# added yet -- no comparably direct mechanism to cement/infra/steel was
# found (see AUTONOMOUS_LOG.md); asked Het rather than force a weak,
# two-hop story into the registry.
MACRO_PROXIES = _PROFILE["MACRO_PROXIES"]   # ICE Brent Crude continuous future
ALL_TICKERS = sorted({t for v in UNIVERSE.values() for t in v}
                      | {BENCHMARK} | set(MACRO_PROXIES))

# A panel row is a PHANTOM session (NSE holiday Yahoo still lists because
# Brent trades, or a day whose data hasn't posted) when at least this
# fraction of NON-macro tickers show exactly 0.0/NaN return after ffill.
# Same threshold as PHANTOM_THRESHOLD in tools/detect_phantom_days.py --
# keep the two in step. Used by update() (CE-0-04) and health_check.py.
PHANTOM_UNCHANGED_FRACTION = 0.80

# Retirements decided by Het (an explicit, dated yes), applied through this
# code path in load_state() -- never by hand-editing the ledger, never by
# deleting a registry key (history is preserved forever; see graveyard()).
# ACCELERATION_PLAN STEP 5 / CE-0-03. Idempotent: sets retired=True once.
RETIRED_BY_OWNER = {
    "monsoon_cement": ("2026-10-04 Het: 'If its failing remove it' -- 0 trades in "
                       "5y of real history (CE-0-02 validator run 37176891498) "
                       "and 0 live trades; the IMD rainfall CSV was never "
                       "sourced, so sig_monsoon could never fire."),
}
_Q7 = ("2026-12-23 Het chose 'Retire 18, add the monthly test': over 5 years, at "
       "realistic costs, it trailed simply holding a Nifty ETF "
       "(docs/research/Q7_assets_intervals_costs.md)")
RETIRED_BY_OWNER.update({name: _Q7 for name in (
    "input_cost_lag", "input_cost_crude_cement", "input_cost_crude_steel",
    "mom_cement_lb40", "mom_cement_lb60", "mom_pipes_tiles_lb60",
)})
RETIRED_BY_OWNER.update({name: _Q7 + "; it also relied on overnight short "
                         "sales a retail investor cannot hold" for name in (
    "event_cement_t17", "event_cement_t30", "event_cement_t40",
    "event_cement_t50", "event_infra_t20", "event_infra_t30",
    "event_infra_t40", "event_infra_t50", "event_steel_t22",
    "event_steel_t30", "event_steel_t40", "event_steel_t50",
)})

LADDER = [0, 25_000, 50_000, 100_000, 200_000]    # rupees per rung (0 = paper)
                                   # Raised 2026-08-25 (Het, fresh explicit
                                   # confirmation): rung-1 was Rs 10,000, where
                                   # the fixed DP_CHARGE_PER_SCRIP component
                                   # (see round_trip_cost()) ate ~1.14% RT on a
                                   # 6-name basket. At Rs 25,000 the same fixed
                                   # cost drag drops to roughly ~0.6% RT.
RULES = dict(min_days_on_rung=126, min_trades=10, min_expectancy=0.0005,
             max_drawdown=-0.12, min_sharpe=0.4, max_paper_failures=2,
             # Added 2026-08-30 with Het's fresh, explicit, in-session
             # authorization, in response to the Q5 finding
             # (docs/research/Q5_statistical_power.md): the gate above, on
             # its own, hands a PROMOTE to a PURE-NOISE contestant ~85% of
             # the time at 126 days with 26 competitors. The two keys below
             # are the fix Het chose ("beat Nifty + stats correction").
             # They only ever ADD conditions -- nothing above was loosened,
             # which matters because EXECUTION_PLAN.md Section 5f names
             # "loosening RULES to make results look better" as a kill
             # condition. This is the opposite: a strictly higher bar,
             # chosen while deliberately blind to how any current
             # contestant would fare under it.
             require_beat_benchmark=True, promotion_alpha=0.05)
MIN_SHARPE_SAMPLE_DAYS = 20   # below this, the variance estimate behind Sharpe
                               # is unreliable (a few near-identical returns can
                               # floor variance near zero and blow Sharpe up to
                               # an absurd value) -- same guard advisors.py's own
                               # sharpe() uses. This does not loosen or tighten
                               # RULES["min_sharpe"]; it only stops an
                               # under-sampled Sharpe from ever satisfying it.

# ---------------- advisor layer (see advisors.py) -----------------------
# Historical-parameter advisors may only ever propose a mutated REPLACEMENT
# registry key for a paper-tier (rung 0) contestant -- never edit an
# existing entry in place, and never touch anything already on a
# real-money rung. Those still only evolve via spawn_children() above.
PARAM_BANK_PATH = os.path.join(STATE_DIR, "parameter_bank.json")
ADVISOR_STATE_PATH = os.path.join(STATE_DIR, "advisor_state.json")

# ---------------- market log ("mother file") -----------------------------
# Het's request, 2026-08-26: a single shared record of what the actual
# market did each day, separate from any one strategy's interpretation of
# it. Every contestant's `history` array already records ITS OWN daily
# return -- this records the raw ticker-level closing prices instead, once
# per day, regardless of which strategies existed or what they did with
# it. Pure record-keeping: never read by any signal function, never
# influences a verdict -- it exists for transparency/audit, not as a new
# input. Capped like every other growing list in this file (see
# s["history"][-1300:] in update()) so it can't grow unbounded.
MARKET_LOG_PATH = os.path.join(STATE_DIR, "market_log.json")
MARKET_LOG_MAX_DAYS = 1300
EVOLUTION_TOP_N = 10          # contestants ranked outside the overall top N are
                               # candidates for advisor-informed evolution, and so is
                               # any clearly behind the benchmark, see
                               # clearly_behind_benchmark()
PARAM_BOUNDS = {               # mechanism-bounded blend ranges, mirrors seed grid
    "threshold": (0.02, 0.08, 3), "hold": (2, 5, 0),
    "lookback": (20, 120, 0), "lb": (10, 40, 0), "drop": (-0.08, -0.03, 3),
}

# ---------------- paper P&L display + breeding (paper tier only) --------
# PAPER_STARTING_CAPITAL is a DISPLAY convenience, not a financial risk
# parameter -- it does not change any trading math, promotion threshold,
# or real capital. paper_capital = equity * PAPER_STARTING_CAPITAL just
# turns the existing equity multiplier into a human-readable rupee P&L for
# rung-0 (paper, Rs 0 real risk) contestants. Real-money rungs still use
# LADDER for actual capital.
PAPER_STARTING_CAPITAL = 100_000

# Reproduction, not replacement: a profitable top-BREEDING_TOP_N paper-tier
# contestant can mate with another (same family + sector -- a real
# mechanism constraint, see crossover_breed()) and produce an ADDITIONAL
# child without losing its own slot. Distinct from propose_evolutions()'s
# bottom-of-tournament replacement mechanism. Paper tier only -- real-money
# rungs never breed this way, only via the pre-existing spawn_children()
# on promotion.
BREEDING_TOP_N = 10
BREEDING_MIN_TRADES = RULES["min_trades"]   # need real evidence, not luck
BREEDING_MAX_NEW_PER_ROUND = 3              # caps a single report() round's births

# ---------------- post-tax expectancy (P0-2, EXECUTION_PLAN.md Section 3) ---
# A strategy that trades fast and a strategy that holds >12 months are not
# comparable on pre-tax Sharpe/expectancy alone -- India taxes them at
# different rates. This is a DISPLAY/ranking-context metric only: it does
# NOT feed the PROMOTE/DEMOTE verdict above (RULES/min_expectancy stays
# pre-tax, untouched -- see CLAUDE.md hard rule against changing RULES).
# The Rs 1.25L/yr LTCG exemption is annual and ACCOUNT-WIDE (shared across
# every strategy someone actually funds), not a per-strategy allowance --
# crediting it separately to every contestant here would double- or
# N-times-count the same exemption, so it is deliberately NOT netted into
# this per-contestant number. It is noted once, in report()'s printed
# output, as a portfolio-level reminder instead.
STCG_RATE = _PROFILE["STCG_RATE"]     # holding <= 12 months
LTCG_RATE = _PROFILE["LTCG_RATE"]    # holding  > 12 months (before the annual exemption)
LTCG_EXEMPTION_PER_YEAR = _PROFILE["LTCG_EXEMPTION_PER_YEAR"]   # Rs, account-wide/annual -- NOT applied
                                     # per-strategy here, see note above
TRADING_DAYS_PER_YEAR = 252         # same convention as the Sharpe annualization

# CE-3-03: per-profile tax model + cash rate. Equity default is unchanged.
TAX_MODEL = _PROFILE.get("tax_model", "india_equity")   # "vda_india" for class B crypto
CASH_RATE_ANNUAL = float(_PROFILE.get("cash_rate_annual", 0.0))   # accrual of fn "cash" entries
VDA_TDS_RATE = 0.01                  # 1% TDS withheld on every crypto sale (R2 s3)

# ---------------- paper holding-cost decay (P1, per Het's request 2026-08-26) --
# Real capital sitting in an unproven strategy has a real opportunity cost --
# even doing nothing (a savings account / T-bill) earns something. A
# paper-tier contestant that never beats that isn't neutral, it's losing in
# real terms. PAPER_HOLDING_TAX_WEEKLY makes report()'s weekly cycle apply
# that pressure directly, instead of letting a flat/dead strategy squat on a
# registry slot indefinitely -- "run out of money and retire if you don't
# keep improving," per Het's framing. Rate is anchored to a real number
# (~India's risk-free rate, ~6.5%/yr, expressed weekly) rather than picked
# to make results look a certain way -- see EXECUTION_PLAN.md Section 5(f)
# on why an arbitrary punitive rate would be a red flag. RULES["min_expectancy"]
# (~12.6%/yr) is already a tougher bar than this tax alone, so this mostly
# matters for strategies stuck near zero/negative for a long stretch, not as
# a redundant promotion gate.
# NEVER applied to rung>=1 (real money, RULES/LADDER-protected) or to a
# `permanent` contestant (nifty_benchmark -- the passive bar itself doesn't
# pay a management fee in this model, taxing it would corrupt the comparison
# P0-3 exists to provide).
PAPER_HOLDING_TAX_WEEKLY = _PROFILE.get("paper_holding_tax_weekly", 0.0013)   # CE-2-04: per-profile, default unchanged

def post_tax_expectancy(mean_daily_return, days_in_market, trades):
    """Rough, ranking-purpose approximation, not a lot-level tax computation
    (this engine tracks aggregate portfolio weights, not discrete buy/sell
    lots with individual acquisition dates -- a true FIFO lot-level
    computation would need that data and isn't what this engine models).
    Classifies a contestant's typical holding period as its average days
    in market between trades (days_in_market / trades) against the 12-month
    (in trading days) STCG/LTCG boundary, and applies the corresponding
    flat rate to mean daily return. Returns (post_tax_mean, basis_label)."""
    avg_holding_days = days_in_market / max(trades, 1)
    if avg_holding_days > TRADING_DAYS_PER_YEAR:
        return mean_daily_return * (1 - LTCG_RATE), "LTCG"
    return mean_daily_return * (1 - STCG_RATE), "STCG"

def post_tax_expectancy_vda(mean_daily_return, days_in_market, trades):
    """CE-3-03, class B (India VDA regime, R2 s3). DISPLAY ONLY: never feeds
    a PROMOTE/DEMOTE verdict. 30% flat (STCG_RATE) on a POSITIVE mean, with
    NO loss set-off: a non-positive mean gets no tax credit (post-tax equals
    pre-tax, never better). 1% TDS on each sale is a cash drag, subtracted
    after tax; trades/2 is used as the sale count (a round trip = one buy
    + one sale), a stated approximation. Returns (post_tax_mean, label)."""
    taxed = (mean_daily_return * (1 - STCG_RATE) if mean_daily_return > 0
             else mean_daily_return)
    tds_drag = VDA_TDS_RATE * (trades / 2.0) / max(days_in_market, 1)
    return taxed - tds_drag, "VDA30"

# ---------------- strategy implementations (parametric) ----------------
def sig_event_drift(px, p):
    lead = px[p["leader"]].pct_change()
    recent = lead.iloc[-p["hold"]:]
    hit = recent[abs(recent) > p["threshold"]]
    if hit.empty:
        return {}
    d = float(np.sign(hit.iloc[-1]))
    lags = [t for t in UNIVERSE[p["sector"]] if t != p["leader"]]
    return {t: d / len(lags) for t in lags}

def sig_momentum(px, p):
    names = UNIVERSE[p["sector"]]
    mom = px[names].iloc[-p["lookback"]:].apply(lambda c: c.iloc[-1] / c.iloc[0] - 1)
    k = max(1, int(len(names) * p["top_frac"]))
    return {t: 1.0 / k for t in mom.nlargest(k).index}

def sig_momentum_monthly(px, p):
    """A2 (docs/capital_engine/hypotheses/A2_monthly_momentum.md): the same
    ranking as sig_momentum, on prices up to the PREVIOUS session, because the
    order is booked at this session's close. The engine itself books at the
    close its signal was computed from, which nobody can do."""
    return sig_momentum(px.iloc[:-1], p)

def momentum_monthly_next(cur, todays_ret, target, new_month):
    """State-aware step for "momentum_monthly". Pure. Returns
    (new_positions, held), like fixed_weight_next(). Holdings drift with
    prices. On the first session of a month, names that left `target` are sold
    and the proceeds split equally between the names that joined it; names in
    both are left alone, so they cost nothing."""
    if not cur:
        return dict(target), {}
    grown = {t: w * (1.0 + float(todays_ret.get(t, 0.0))) for t, w in cur.items()}
    tot = sum(grown.values())
    held = {t: g / tot for t, g in grown.items()} if tot > 0 else dict(cur)
    joined = [t for t in target if t not in held]
    if not new_month or not joined:      # top-k: none joined means none left
        return dict(held), held
    kept = {t: w for t, w in held.items() if t in target}
    free = 1.0 - sum(kept.values())
    return {**kept, **{t: free / len(joined) for t in joined}}, held

def sig_input_cost(px, p):
    c = px[p["proxy"]].iloc[-p["lb"]:]
    if c.iloc[-1] / c.iloc[0] - 1 < p["drop"]:
        names = UNIVERSE[p["sector"]]
        return {t: 1.0 / len(names) for t in names}
    return {}

def sig_monsoon(px, p):
    if not os.path.exists(p["csv"]):
        return {}
    df = pd.read_csv(p["csv"], parse_dates=["date"]).set_index("date")
    s = df["rainfall_departure_pct"].asfreq("D", method="ffill").shift(p["lag"])
    if s.empty or pd.isna(s.iloc[-1]):
        return {}
    if s.iloc[-1] > p["thresh"]:
        names = UNIVERSE[p["sector"]]
        return {t: 1.0 / len(names) for t in names}
    return {}

def sig_benchmark(px, p):
    """P0-3 (EXECUTION_PLAN.md Section 3): plain buy-and-hold Nifty. Not a
    hypothesis to be tested -- the bar every other contestant has to clear.
    Always fully invested in BENCHMARK once it appears in the price panel."""
    return {BENCHMARK: 1.0} if BENCHMARK in px.columns else {}

def sig_fixed_weight(px, p):
    """CE-2-02 (Class A shield, hypothesis A1): hold fixed TARGET weights
    p["weights"] ({ticker: weight}, summing to 1.0). Long-only, unlevered.

    The A1 band rule (trade only when a sleeve drifts > p["band"] from
    target) needs the contestant's CURRENT positions, and a sig_* function
    sees only (px, p) -- it is stateless, and this order forbids adding
    ledger state. So the band is NOT enforced here: the signal returns the
    target weights every day. update() stores positions = targets, so after
    day 1 turnover is 0 (the engine models a continuously rebalanced fixed
    mix, at zero cost). Real band logic needs CE-2-02b (a state-aware hook).
    `band` is carried in the registry entry for that follow-up and is
    unused today.

    Tickers missing from the price panel are dropped and the rest are
    renormalised to gross 1.0; if none are present, returns {} (no
    position)."""
    w = {t: float(x) for t, x in p["weights"].items()
         if t in px.columns and x > 0 and not pd.isna(px[t].iloc[-1])}
    tot = sum(w.values())
    return {t: x / tot for t, x in w.items()} if tot > 0 else {}

def fixed_weight_next(cur, todays_ret, target, band, is_rebalance_day, cash=None):
    """CE-2-02b (A1 section 3): state-aware band rebalancing for the
    "fixed_weight" strategy. Pure. Returns (new_positions, held):
    held = the weights actually held going into the trade (cur drifted by
    today's returns), which update() must cost turnover against -- weights
    that merely drift are not trades. new_positions = what is held after.

    cur: positions held through today (ticker -> weight); {} on day 1.
    todays_ret: today's returns (mapping/Series ticker -> return, NaN = 0).
    target: target weights (already dropped/renormalised for missing tickers).
    band: absolute drift tolerance. is_rebalance_day: weekly gate.
    cash: sleeve ticker that must be present in target; if not, fail closed
    (hold cur unchanged, print WARNING) rather than silently going 100% risk.

    Day 1 (cur empty) -> enter target. Otherwise drift cur by today's returns
    (renormalised to cur's gross); on a rebalance day with any |drift - target|
    > band -> target, else the drifted weights (zero turnover)."""
    if cash is not None and cash not in target:
        print(f"  [WARNING] fixed_weight: cash sleeve {cash} missing from the "
              f"price panel -- holding previous positions unchanged")
        return dict(cur), dict(cur)
    if not cur:
        return dict(target), {}
    grown = {}
    for t, w in cur.items():
        r = todays_ret.get(t, 0.0)
        grown[t] = w * (1.0 + (0.0 if pd.isna(r) else float(r)))
    tot, gross = sum(grown.values()), sum(cur.values())
    drifted = {t: g / tot * gross for t, g in grown.items()} if tot > 0 else dict(cur)
    if is_rebalance_day and any(
            abs(drifted.get(t, 0.0) - target.get(t, 0.0)) > band
            for t in set(drifted) | set(target)):
        return dict(target), drifted
    return drifted, drifted

def sig_trend_long_flat(px, p):
    """CE-3-03 (Class B, hypothesis B1): slow trend, long-or-flat, per coin.
    Long if close > the trailing p["lookback"]-day Donchian midpoint
    (rule "donchian": (max close + min close)/2 over the PRIOR N closes,
    today excluded) or close > the N-day simple moving average (rule "sma",
    last N closes including today); else flat. Equal weight across coins
    in an uptrend; a coin whose trailing 90-day realised daily vol exceeds
    2x BTC's (BENCHMARK column) gets half weight BEFORE normalising to
    gross 1.0. Never short, never leveraged. Needs >= N+1 rows else {}.
    Stateless: acting only on p["rebalance_weekday"] is done in update()."""
    n = int(p["lookback"])
    coins = [t for t in px.columns if t not in MACRO_PROXIES]
    if len(px) < n + 1 or not coins:
        return {}
    close = px[coins]
    last = close.iloc[-1]
    if p["rule"] == "donchian":
        win = close.iloc[-n - 1:-1]
        level = (win.max() + win.min()) / 2.0
    elif p["rule"] == "sma":
        level = close.iloc[-n:].mean()
    else:
        raise ValueError(f"unknown trend rule {p['rule']!r}")
    longs = [t for t in coins if not pd.isna(last[t]) and not pd.isna(level[t])
             and last[t] > level[t]]
    if not longs:
        return {}
    ref_vol = None
    if BENCHMARK in close.columns and len(close) >= 91:
        ref_vol = close[BENCHMARK].pct_change().iloc[-90:].std()
    raw = {}
    for t in longs:
        w = 1.0
        if ref_vol is not None and not pd.isna(ref_vol) and len(close) >= 91:
            v = close[t].pct_change().iloc[-90:].std()
            if not pd.isna(v) and v > 2.0 * ref_vol:
                w = 0.5
        raw[t] = w
    tot = sum(raw.values())
    return {t: w / tot for t, w in raw.items()}

def sig_cash(px, p):
    """CE-3-03 (B0): always no position. The daily accrual of cash_rate_annual
    is applied in update() for registry fn "cash"."""
    return {}

IMPLS = {"event_drift": sig_event_drift, "momentum": sig_momentum,
         "momentum_monthly": sig_momentum_monthly,
         "input_cost": sig_input_cost, "monsoon": sig_monsoon,
         "benchmark": sig_benchmark, "fixed_weight": sig_fixed_weight,
         "trend_long_flat": sig_trend_long_flat, "cash": sig_cash}

def seed_registry():
    """Starting population: a small grid of variants per hypothesis."""
    reg = {}
    for sector, leader in [("cement", "ULTRACEMCO.NS"), ("infra", "LT.NS"),
                           ("steel", "TATASTEEL.NS")]:
        for thr in (0.03, 0.04, 0.05):
            reg[f"event_{sector}_t{int(thr*1000)}"] = dict(
                fn="event_drift", sector=sector, leader=leader,
                threshold=thr, hold=3)
    # 2026-08-28 (Het: "make sure you take a strategic decision... move
    # towards the goal", in response to "how do we make them trade more").
    # The original t30/t40/t50 thresholds (0.03/0.04/0.05) were a guess made
    # before any real price data existed -- checked against a real year of
    # each leader's actual daily returns (tools/diagnose_event_thresholds.py,
    # run on GitHub Actions 2026-08-28), they sit around the 90-95th
    # percentile, i.e. genuinely rare by design (~13-25 real trading days a
    # year would cross them). NOT changing the original three per sector --
    # that would mutate a live contestant's own definition mid-track-record
    # (Law 2) and corrupt the ~38 days of real evidence already collected
    # under them. Instead, ONE new, additional variant per sector, at each
    # leader's real 85th percentile (still a genuinely above-average day,
    # not just noise -- picked as the honest middle ground between "too rare
    # to ever see evidence" and "so common it stops meaning anything",
    # NOT reverse-engineered from a target trade count, which would be the
    # exact Law 1 mining pattern this project exists to avoid). Same
    # `fn`/`hold`/mechanism as the originals -- only the numeric definition
    # of "unusual" changes, grounded in real data instead of a guess.
    for sector, leader, thr85 in [("cement", "ULTRACEMCO.NS", 0.017),
                                   ("infra", "LT.NS", 0.020),
                                   ("steel", "TATASTEEL.NS", 0.022)]:
        reg[f"event_{sector}_t{int(thr85*1000)}"] = dict(
            fn="event_drift", sector=sector, leader=leader,
            threshold=thr85, hold=3)
    for sector in ("cement", "infra", "pipes_tiles"):
        for lb in (40, 60, 90):
            reg[f"mom_{sector}_lb{lb}"] = dict(
                fn="momentum", sector=sector, lookback=lb, top_frac=0.34)
    # 2026-08-29 (Het: "add a Nifty 100 momentum contestant, mechanism
    # first"). MECHANISM (stated before this contestant sees a single day
    # of evidence, per Law 1): cross-sectional momentum -- stocks that have
    # outperformed their peers over a trailing window tend to keep
    # outperforming over the subsequent one. This is one of the most
    # widely replicated anomalies in equity markets (Jegadeesh & Titman
    # 1993 for the US; multiple NSE-focused academic studies find the same
    # effect in Indian equities), generally attributed to slow/underreacted
    # diffusion of information rather than an efficient repricing. Reuses
    # the SAME sig_momentum function already live in mom_* above --
    # nothing new is being tested mechanically, only the universe it's
    # applied to changes. That's the actual point of adding it: the
    # existing mom_* contestants only rank within tiny 4-7 stock sector
    # baskets, a much smaller and more idiosyncratic cross-section than
    # anything the momentum literature actually studies. A byte-exact 100-name
    # broad-market basket (UNIVERSE["nifty100"]) gives the same mechanism
    # a cross-section closer to how it's actually documented, diversified
    # across sectors instead of sector-concentrated.
    # PARAMETERS: lookback=90 reuses the longest window already validated
    # in the mom_* family (no new untested horizon), inside the existing
    # PARAM_BOUNDS lookback range (20-120) so future breeding stays
    # consistent. top_frac=0.10 (top decile, ~10 of 100 names) instead of
    # the sector families' 0.34 -- top-third makes sense picking 2 winners
    # from a 4-7 stock basket, but is not a decile and would barely
    # concentrate anything across 100 names; top_frac isn't part of
    # PARAM_BOUNDS/breeding for this family (spawn_children only varies
    # lookback), so this is a one-time structural choice, not a
    # per-generation grid search.
    reg["mom_nifty100_lb90"] = dict(
        fn="momentum", sector="nifty100", lookback=90, top_frac=0.10)
    # 2026-12-23 (Het: "Retire 18, add the monthly test"). Same ranking as
    # mom_nifty100_lb90, traded monthly at a price a person could get, plus
    # slippage. Hypothesis and kill rule: hypotheses/A2_monthly_momentum.md.
    reg["mom_nifty100_monthly"] = dict(
        fn="momentum_monthly", sector="nifty100", lookback=90, top_frac=0.10,
        slippage=0.001)
    reg["input_cost_lag"] = dict(fn="input_cost", sector="cement",
                                 proxy="TATASTEEL.NS", lb=20, drop=-0.05)
    # 2026-08-26 (Het): crude oil as an energy-cost proxy. Reuses the same
    # sig_input_cost mechanism as input_cost_lag above (falling cost proxy
    # over `lb` days -> margin tailwind -> buy the sector), just against
    # Brent instead of steel. Two sectors, same threshold/lookback as the
    # existing input_cost hypothesis -- not grid-searched, mirrors the one
    # already-approved instance of this mechanism shape.
    reg["input_cost_crude_cement"] = dict(fn="input_cost", sector="cement",
                                 proxy="BZ=F", lb=20, drop=-0.05)
    reg["input_cost_crude_steel"] = dict(fn="input_cost", sector="steel",
                                 proxy="BZ=F", lb=20, drop=-0.05)
    reg["monsoon_cement"] = dict(fn="monsoon", csv="imd_rainfall_departure.csv",
                                 lag=10, sector="cement", thresh=10.0)
    # P0-3 (EXECUTION_PLAN.md Section 3): permanent Nifty buy-and-hold
    # contestant -- the bar every real hypothesis has to clear, not a
    # hypothesis itself. `permanent=True` is checked everywhere a
    # contestant could otherwise be demoted/retired/evolved/bred away --
    # see report(), propose_evolutions(), attempt_breeding().
    reg["nifty_benchmark"] = dict(fn="benchmark", permanent=True)
    return reg

def seed_registry_for_profile():
    """CE-2-02: the equity_nse profile seeds from seed_registry() (unchanged).
    Any other profile carrying a "registry" key seeds from that key instead
    (a deep copy, so the profile dict is never aliased into the ledger)."""
    if FACTORY_PROFILE != DEFAULT_PROFILE and "registry" in _PROFILE:
        return json.loads(json.dumps(_PROFILE["registry"]))
    return seed_registry()

def spawn_children(name, params, registry):
    """Breed neighbour variants when a parent wins promotion. Children start
    on paper (rung 0) and must earn their own way up. Selection, not editing."""
    born = []
    def add(suffix, p):
        child = f"{name}_{suffix}"
        if child not in registry and len(registry) < MAX_CONTESTANTS:
            registry[child] = p; born.append(child)
    if params["fn"] == "event_drift":
        for dt in (-0.01, +0.01):
            t = round(params["threshold"] + dt, 3)
            if 0.02 <= t <= 0.08:
                add(f"t{int(t*1000)}", {**params, "threshold": t})
        for dh in (-1, +1):
            h = params["hold"] + dh
            if 2 <= h <= 5:
                add(f"h{h}", {**params, "hold": h})
    elif params["fn"] == "momentum":
        for dl in (-20, +20):
            lb = params["lookback"] + dl
            if 20 <= lb <= 120:
                add(f"lb{lb}", {**params, "lookback": lb})
    elif params["fn"] == "input_cost":
        # Same mechanism-bounded neighbour-variant approach as the other
        # families above (ranges match PARAM_BOUNDS), just never written
        # for this family until now -- input_cost/monsoon breeding was an
        # open question in 03_learnings_and_suggestions.txt. monsoon is
        # deliberately still excluded: it's a dormant no-op with no CSV
        # sourced yet (sig_monsoon), so breeding it would produce children
        # that can never generate a signal either -- revisit once the CSV
        # exists.
        for dlb in (-5, +5):
            lb = params["lb"] + dlb
            if 10 <= lb <= 40:
                add(f"lb{lb}", {**params, "lb": lb})
        for dd in (-0.01, +0.01):
            drop = round(params["drop"] + dd, 3)
            if -0.08 <= drop <= -0.03:
                add(f"d{int(abs(drop)*1000)}", {**params, "drop": drop})
    return born

# ---------------- state ----------------
def blank_stats(lineage=None):
    return dict(rung=0, days_on_rung=0, equity=1.0, peak=1.0, positions={},
                trades=0, days_in_market=0, sum_ret=0.0, sum_sq=0.0,
                paper_failures=0, retired=False, history=[],
                lineage=lineage, evolved_out=False, trust_scored=False)

def load_state():
    os.makedirs(STATE_DIR, exist_ok=True)
    p = os.path.join(STATE_DIR, "ledger.json")
    if os.path.exists(p):
        state = json.load(open(p))
    else:
        # brand-new ledger: seed, then fall through so the backfill loop
        # creates blank stats and RETIRED_BY_OWNER applies from day one
        state = {"registry": seed_registry_for_profile(), "contestants": {}}
    for s in state["contestants"].values():   # backfill pre-advisor-layer entries
        s.setdefault("lineage", None)
        s.setdefault("evolved_out", False)
        s.setdefault("trust_scored", False)
    # Backfill any registry key seed_registry() defines that this existing
    # ledger predates (e.g. nifty_benchmark, added after this ledger was
    # first created) -- seed_registry() only ever runs on a brand-new
    # ledger, so a pre-existing one silently never gets new seed entries
    # without this. Additive only: never touches an existing registry key
    # or existing contestant stats, only adds missing ones fresh.
    for name, params in seed_registry_for_profile().items():
        if name not in state["registry"]:
            state["registry"][name] = params
        if name not in state["contestants"]:
            state["contestants"][name] = blank_stats()
    # Owner-decided retirements (RETIRED_BY_OWNER). Applied here so both the
    # daily update() and the weekly report() honour them on their next run;
    # save_state() then persists the flag. Permanent entries are never retired.
    for name, why in RETIRED_BY_OWNER.items():
        s = state["contestants"].get(name)
        if s and not s.get("retired") and not state["registry"].get(name, {}).get("permanent"):
            s["retired"] = True
            s["retired_reason"] = f"owner decision: {why}"
            print(f"RETIRED by owner decision: {name} -- {why}")
    return state

def save_state(s):
    save_json(os.path.join(STATE_DIR, "ledger.json"), s)

def load_json(path, default):
    return json.load(open(path)) if os.path.exists(path) else default

def save_json(path, obj):
    """Write to a temp file, then swap it in: a crash mid-write leaves the
    previous file intact instead of a truncated one."""
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1)
    os.replace(tmp, path)

def load_parameter_bank():
    return load_json(PARAM_BANK_PATH, {"bank": {}})

def append_market_log(today, px):
    """Record what the market actually did today -- every ticker's
    closing price and day-over-day return, independent of any strategy.
    Additive only: one entry per calendar day, keyed by date so a rerun on
    the same day overwrites that day's entry rather than duplicating it."""
    log = load_json(MARKET_LOG_PATH, {})
    todays_ret = px.pct_change().iloc[-1].fillna(0.0)   # NaN is not valid JSON
    log[today] = {
        t: dict(close=round(float(px[t].iloc[-1]), 4),
                ret=round(float(todays_ret.get(t, 0.0)), 6))
        for t in px.columns if not pd.isna(px[t].iloc[-1])
    }
    # keep only the most recent MARKET_LOG_MAX_DAYS entries, oldest first
    if len(log) > MARKET_LOG_MAX_DAYS:
        for old_date in sorted(log.keys())[:len(log) - MARKET_LOG_MAX_DAYS]:
            del log[old_date]
    save_json(MARKET_LOG_PATH, log)

def load_advisor_state():
    return load_json(ADVISOR_STATE_PATH,
                      {"trust_weight": 0.25, "history": []})

LAST_RAW = None   # CE-6-01: the pre-ffill Close panel of the latest pull (archive.py)

def download_closes(period):
    """Raw Close panel for ALL_TICKERS. Yahoo regularly returns one ticker's
    column completely empty in an otherwise good batch (KNRCON.NS 2026-12-18,
    AMBUJACEM.NS 2026-11-20); ask again for just those before giving up."""
    import yfinance as yf
    px = yf.download(ALL_TICKERS, period=period, auto_adjust=True,
                     progress=False)["Close"]
    for _ in range(2):
        empty = [t for t in ALL_TICKERS
                 if t not in px.columns or px[t].isna().all()]
        if not empty or len(empty) == len(ALL_TICKERS):
            break
        print(f"  [warn] no prices for {empty} -- retrying")
        again = yf.download(empty, period=period, auto_adjust=True,
                            progress=False)["Close"]
        if isinstance(again, pd.Series):
            again = again.to_frame(empty[0])
        for t in empty:
            if t in again.columns:
                px[t] = again[t].reindex(px.index)
    return px

def fill_index_from_archive(raw):
    """Fill blank index closes from our own archived pulls. Yahoo sometimes
    withdraws a close it served earlier (^NSEI 2026-12-22, for over a day). Only
    for an index ("^..."): its level is never re-based, whereas an archived
    STOCK close would be wrong after a split or dividend. Only values pulled
    after the 15:30 IST close count."""
    if (raw is None or not BENCHMARK.startswith("^") or BENCHMARK not in raw.columns):
        return raw
    raw, stored = raw.copy(), {}
    blank = {str(d.date()): d for d in raw.index[raw[BENCHMARK].isna()]}
    for month in {d[:7] for d in blank}:
        path = os.path.join(STATE_DIR, "archive", "pulls", month + ".csv")
        if os.path.exists(path):
            rows = pd.read_csv(path)
            rows = rows[(rows["ticker"] == BENCHMARK) & rows["close"].notna()]
            for d, close, seen in zip(rows["panel_date"], rows["close"],
                                      rows["first_seen_utc"]):
                if d in blank and seen >= d + "T10:30":
                    stored[d] = close
    for d, close in stored.items():
        raw.at[blank[d], BENCHMARK] = close
    if stored:
        print(f"  [info] {BENCHMARK} blank on Yahoo for {sorted(stored)}, "
              f"using the close stored earlier")
    return raw

def fetch_prices():
    global LAST_RAW
    px = download_closes("1y")
    LAST_RAW = px.copy()              # raw, BEFORE dropna/ffill (CE-6-01 archive)
    px = fill_index_from_archive(px).dropna(how="all").ffill()
    if not TRADES_WEEKENDS:           # no-op for equity (yfinance has trading days only)
        px = px[px.index.weekday < 5]
    return px

def round_trip_cost(turn, tickers_sold, effective_capital):
    """Size-aware transaction cost for one day's rebalance, as a fraction
    of NAV. EXECUTION_PLAN.md P0-1: real Indian equity delivery cost is
    ~0.222% of position (variable: STT+exchange txn+stamp+GST) PLUS a
    FIXED Rs 15.34 DP charge per scrip per sell-day. A flat percentage
    (the old COST_PER_SIDE) can only be right at one position size and
    is wrong -- too low -- everywhere below it, which is exactly the
    size range LADDER's early rungs imply.

    turn: existing turnover measure, sum of abs(weight change) across
      all tickers (both the sell leg and buy leg of a full rebalance
      each contribute, so turn=2.0 for a full close-and-reopen).
    tickers_sold: count of tickers whose weight DECREASED today (a
      full close or a partial trim) -- each triggers one DP charge
      regardless of position size, which is precisely where a flat
      percentage model breaks down at small sizes.
    effective_capital: rupees the contestant's weight=1.0 represents.
      For a real-money rung (>=1) this is that rung's own LADDER
      capital. For paper tier (rung 0, LADDER=Rs 0 -- costing against
      that would divide by zero and is meaningless anyway) this is
      LADDER[1]: paper contestants are costed as if already funded at
      the first real rung, because that's the capital level whose
      economics actually determines whether promoting them makes
      sense. This does not change LADDER itself, only which rung's
      capital a paper contestant's cost is benchmarked against.
    """
    variable = turn * VARIABLE_COST_PER_SIDE
    fixed = (tickers_sold * DP_CHARGE_PER_SCRIP / effective_capital
             if effective_capital > 0 else 0.0)
    return variable + fixed

# ---------------- kill switch (CE-4-02) ----------------
# A file `factory_state/KILL` (any content) stops every WRITE path: update()
# and report() return before fetch_prices()/load_state(); advisors.py train()
# does the same. A non-default profile also honours its own
# `factory_state/<profile>/KILL`. Pull it by committing the file (GitHub web
# UI works from a phone); release it by deleting the file. No file -> no
# behaviour change at all.
KILL_GLOBAL_PATH = os.path.join("factory_state", "KILL")

def kill_switch_active(global_only=False):
    """Return the KILL file's text (first 200 chars, stripped; "(no reason
    given)" if empty) when a kill switch applies to this process, else None.
    Checks the global factory_state/KILL and, unless global_only, the per-
    profile <STATE_DIR>/KILL of a non-default profile."""
    paths = [KILL_GLOBAL_PATH]
    if not global_only and FACTORY_PROFILE != DEFAULT_PROFILE:
        paths.append(os.path.join(STATE_DIR, "KILL"))
    for path in paths:
        if os.path.exists(path):
            try:
                with open(path, errors="replace") as fh:
                    text = fh.read(200).strip()
            except OSError:
                text = "(KILL file present but unreadable)"
            return text or "(no reason given)"
    return None

def _kill_notice(text):
    print(f"KILL SWITCH ACTIVE -- {text}; no state changed.")

# ---------------- which sessions are safe to record ----------------
# GitHub starts the daily run anywhere from 2 to 17 hours late, and Yahoo posts
# a session's closes piecemeal over the following day or so. update() used to
# record only the newest row it saw, so in Nov-Dec 2026 six real sessions were
# never recorded, two were recorded from mid-session prices, and one was
# recorded after its successor (bug_log.md, sessions-lost-to-late-runs). Now a
# run records EVERY finished session since the last recorded one, in order, and
# stops at the first whose prices are not all in yet: the next run resumes there.
SETTLE_DAYS = 3               # stop waiting for missing prices after this many days
MAX_BLANK_FRACTION = 0.05     # of non-macro tickers, above which a session waits

def _utcnow():
    return pd.Timestamp.now(tz="UTC")

def _last_closed_day(now=None):
    """Newest date whose session is over: NSE closes 15:30 IST (30 min margin
    for the delayed feed); a weekend-trading market closes with the UTC day."""
    now = _utcnow() if now is None else now
    shift = (pd.Timedelta(0) if TRADES_WEEKENDS     # day D ends at D+1 00:00 UTC
             else pd.Timedelta(hours=5, minutes=30) + pd.Timedelta(hours=8))
    # 16:00 IST + 8h = midnight, so the shifted date minus one is the last
    # closed day in both cases.
    return (now + shift).tz_localize(None).normalize() - pd.Timedelta(days=1)

def _missing_prices(raw, sel, held, prev=None):
    """Why session `sel` is not ready to record, or None. Judged on the raw
    download: after ffill() a missing price looks like an unchanged one.
    `prev` is the session recorded before it: if a held ticker's close there
    has since gone blank, sel's return would span both days and count prev's
    move twice."""
    if raw is None or sel not in raw.index:
        return None
    core = [t for t in raw.columns if t not in MACRO_PROXIES]
    absent = [t for t in core if raw[t].isna().all()]
    blank = [t for t in core if pd.isna(raw.at[sel, t])]
    if absent:
        return f"no prices at all for {absent[:5]}"
    if held.intersection(blank):
        return f"no price yet for held {sorted(held.intersection(blank))[:5]}"
    if prev in raw.index:
        gone = sorted(t for t in held.intersection(core) if pd.isna(raw.at[prev, t]))
        if gone:
            return f"{prev.date()} close withdrawn for held {gone[:5]}"
    if len(blank) > MAX_BLANK_FRACTION * len(core):
        return f"{len(blank)} of {len(core)} prices not posted yet"
    return None

def finite_record(s):
    """False once a contestant's running totals are NaN/inf: no comparison
    against them means anything, so nothing may be decided or learned."""
    return all(math.isfinite(s[k]) for k in ("equity", "sum_ret", "sum_sq"))

# ---------------- daily arena ----------------
def update():
    killed = kill_switch_active()
    if killed is not None:
        _kill_notice(killed)
        return
    px = fetch_prices()
    if px is not None and len(px):
        px = px[px.index <= _last_closed_day()]    # never record a live session
    if px is None or len(px) < 2:
        # Empty/failed download (data source unreachable, Yahoo outage).
        # Fail loudly and cleanly -- the run goes red so the supervisor sees
        # it -- instead of crashing later with an IndexError. Nothing written.
        print("Arena update FAILED: the price download returned no usable rows "
              "(data source unreachable?). Nothing was changed.")
        sys.exit(1)
    rets = px.pct_change()
    # PHANTOM-DAY GUARD (CE-0-04): select the last REAL row, not blindly the
    # last row. See PHANTOM_UNCHANGED_FRACTION.
    core = [t for t in px.columns if t not in MACRO_PROXIES]
    unchanged = rets[core].fillna(0.0).eq(0.0).mean(axis=1)
    real_rows = unchanged[unchanged < PHANTOM_UNCHANGED_FRACTION]
    if unchanged.iloc[-1] >= PHANTOM_UNCHANGED_FRACTION:
        print(f"PHANTOM SKIPPED: {px.index[-1].date()} "
              f"({unchanged.iloc[-1]:.0%} unchanged) -- treating as no new session")
    if real_rows.empty:
        print("Arena update SKIPPED: no real (non-phantom) row in the price "
              "panel. Nothing was changed.")
        return
    state = load_state()
    con = state["contestants"]

    # IDEMPOTENCE GUARD (2026-09-13). `today` is the newest date in the
    # PRICE PANEL, not the calendar date of this run -- so any run made
    # when the market hasn't produced a new session yet re-reads the same
    # last row. factory.yml's update step has no weekday guard, so it also
    # fires on the Sunday report cron, when the newest panel row is still
    # Friday's: Friday was then appended a SECOND time, double-counting
    # that day's P&L into sum_ret/sum_sq and advancing days_on_rung again.
    # Measured in the live ledger before this guard: 26 of 27 contestants
    # carried duplicate dates, 142 extra rows, almost all Fridays -- a
    # ~19% overstatement of every contestant's progress toward the
    # 126-day promotion bar. See bug_log.md, ledger-duplicate-trading-days.
    #
    # Skipping (rather than overwriting) is the conservative choice: the
    # first recording of a day is the one actually observed at the time,
    # and re-running must never be able to rewrite observed history.
    # Only dates AFTER the newest recorded one are eligible, so history also
    # stays in order. A brand-new ledger starts at the newest session.
    last = max((r[0] for s in con.values() for r in s.get("history", [])),
               default=None)
    pending = (real_rows.index[-1:] if last is None else
               [d for d in real_rows.index if str(d.date()) > last])
    if len(pending) == 0:
        print(f"Arena update SKIPPED: {last} is already recorded -- the "
              f"price panel has not produced a new session since the last "
              f"update (weekend run, market holiday, or a re-run on the "
              f"same day). Nothing was changed; this is the idempotence "
              f"guard working, not an error.")
        return

    recorded = 0
    raw = fill_index_from_archive(LAST_RAW)
    prev = pd.Timestamp(last) if last else None
    for sel in pending:
        held = {t for s in con.values() if not s["retired"]
                for t in s["positions"]}
        why = _missing_prices(raw, sel, held, prev)
        if why:
            age = (_last_closed_day() - sel.normalize()).days
            if age < SETTLE_DAYS:
                print(f"Arena update WAITING on {sel.date()}: {why}. Nothing "
                      f"is lost -- the next run resumes from this session.")
                break
            print(f"  [WARNING] {sel.date()}: {why} after {SETTLE_DAYS} days "
                  f"-- recording it with the prices available")
        _record_session(state, px.loc[:sel], rets.loc[sel])
        prev = sel
        recorded += 1
    if recorded:
        save_state(state)


def _record_session(state, px, todays_ret):
    """Book one finished session into `state` (px ends on that session, so no
    signal can see past it)."""
    reg, con = state["registry"], state["contestants"]
    sel = px.index[-1]
    today = str(sel.date())
    # A NaN return means Yahoo never supplied that ticker. One NaN would turn a
    # contestant's equity into NaN for good, so it counts as unchanged.
    gone = sorted({t for s in con.values() if not s["retired"]
                   for t in s["positions"] if pd.isna(todays_ret.get(t, 0.0))})
    if gone:
        print(f"  [WARNING] {today}: no return for held {gone}, counted as 0")
    todays_ret = todays_ret.fillna(0.0)

    append_market_log(today, px)

    for name, params in reg.items():
        s = con.setdefault(name, blank_stats())
        if s["retired"]:
            continue
        # P&L from positions decided yesterday (no lookahead)
        day_ret = sum(w * todays_ret.get(t, 0.0)
                      for t, w in s["positions"].items())
        if params["fn"] == "cash":          # CE-3-03: B0 accrual, no positions
            day_ret = CASH_RATE_ANNUAL / 365.0
        try:
            targets = IMPLS[params["fn"]](px, params)
        except Exception as e:
            targets = {}
            print(f"  [warn] {name}: {e}")
        if params["fn"] == "fixed_weight":   # CE-2-02b band rebalancing
            # day_ret is already booked on yesterday's weights. Re-base the
            # turnover below on the DRIFTED weights, so drift is not a trade.
            targets, s["positions"] = fixed_weight_next(
                s["positions"], todays_ret, targets, params.get("band", 0.05),
                pd.Timestamp(today).weekday() == params.get("rebalance_weekday", 4),
                cash=BENCHMARK)

        if params["fn"] == "momentum_monthly":
            # Month taken from the last RECORDED session, not the last panel
            # row: a holiday row on the 1st must not swallow the trade.
            new_month = bool(s["history"]) and s["history"][-1][0][:7] != today[:7]
            targets, s["positions"] = momentum_monthly_next(
                s["positions"], todays_ret, targets, new_month)

        # CE-3-03 (B1 s3): trend positions change ONLY on the rebalance
        # weekday; other days hold what the contestant already holds.
        if (params["fn"] == "trend_long_flat"
                and sel.weekday() != params.get("rebalance_weekday", 4)):
            targets = dict(s["positions"])
        tickers = set(s["positions"]) | set(targets)
        turn = sum(abs(targets.get(t, 0) - s["positions"].get(t, 0))
                   for t in tickers)
        tickers_sold = sum(1 for t in tickers
                            if targets.get(t, 0) < s["positions"].get(t, 0) - 1e-9)
        effective_capital = LADDER[max(s["rung"], 1)]
        net = day_ret - round_trip_cost(turn, tickers_sold, effective_capital)
        net -= turn * params.get("slippage", 0.0)    # per side; A2 only
        s["equity"] *= (1 + net)
        s["peak"] = max(s["peak"], s["equity"])
        s["days_on_rung"] += 1
        s["trades"] += 1 if turn > 0.01 else 0
        # Het-authorized fix, 2026-10-12 (audit finding, verified in part).
        # This used to read `if s["positions"]:` -- i.e. count a day only when a
        # position was ALREADY held at the start of it. On the day a position is
        # first opened s["positions"] is still empty, so that day's entry cost
        # was charged to equity (above) but never reached sum_ret / sum_sq /
        # days_in_market, the exact inputs report() hands to promotion_check()
        # as expectancy and Sharpe. The promotion statistics therefore described
        # a better series than equity actually produced; a thin-edge strategy
        # could clear them while losing real (paper) money. Counting the day when
        # the book is exposed at EITHER end (`or targets`) puts the entry day --
        # its day_ret is 0 and its net is -cost -- into the same series as every
        # other day, so the statistics now agree with equity.
        # Going forward only: ledger history is never rewritten, so contestants'
        # existing sums still omit their PAST entry days.
        if s["positions"] or targets:
            s["days_in_market"] += 1
            s["sum_ret"] += net
            s["sum_sq"] += net * net
        s["positions"] = targets
        s["history"].append([today, round(net, 6), round(s["equity"], 5)])
        s["history"] = s["history"][-1300:]
    live = sum(1 for c in con.values() if not c["retired"])
    print(f"Arena updated {today}: {live} live contestants "
          f"({sum(1 for c in con.values() if c['retired'])} retired).")

# ---------------- shared library: what's already been tried and failed --
# ledger.json (registry + contestants) is already the one shared data store
# every mechanism in this file reads from -- report()'s evolution,
# attempt_breeding(), advisors.py's backtest grid, every agents/ module.
# graveyard() and already_failed() are the missing "what not to do" half of
# that library (Het's request, 2026-08-26): retired contestants already
# keep their full params/history in the ledger forever (retirement never
# deletes a registry or contestant entry), this just makes that legible and
# gives ONE mechanism a narrow, safe use for it.
#
# Deliberately narrow, to stay inside Law 1: this NEVER invents a new
# hypothesis from the graveyard's contents -- it only recognizes an EXACT
# repeat of a setup that already proved not to work, and skips proposing
# that exact repeat again. A close-but-different candidate is a legitimate
# new attempt, not a repeat, and is never blocked.
_NON_NUMERIC_PARAM_KEYS = ("fn", "sector", "leader", "proxy", "csv")

def graveyard(state=None):
    """Every retired, non-permanent contestant: what it was, why it died,
    how long it lasted. Read-only, purely descriptive."""
    state = state or load_state()
    reg, con = state["registry"], state["contestants"]
    entries = []
    for name, s in con.items():
        if not s.get("retired") or reg.get(name, {}).get("permanent"):
            continue
        params = reg.get(name, {})
        numeric_params = {k: v for k, v in params.items()
                           if k not in _NON_NUMERIC_PARAM_KEYS}
        cause = (s["retired_reason"] if s.get("retired_reason")
                 else "repeated drawdown breaches (paper_failures cap)"
                 if s.get("paper_failures", 0) >= RULES["max_paper_failures"]
                 else "retired (reason not mechanically tagged)")
        entries.append(dict(
            name=name, fn=params.get("fn"), sector=params.get("sector"),
            numeric_params=numeric_params,
            final_equity=round(s.get("equity", 1.0), 4),
            days_survived=s.get("days_on_rung", 0),
            cause=cause,
        ))
    return entries

def already_failed(candidate_params, state=None):
    """True only if candidate_params is an EXACT match (same fn, sector,
    and every numeric value) to something already in the graveyard. Exact
    match only, deliberately conservative -- this is an anti-repeat guard,
    not a signal to steer new hypotheses toward or away from anything."""
    cand_numeric = {k: v for k, v in candidate_params.items()
                     if k not in _NON_NUMERIC_PARAM_KEYS}
    for entry in graveyard(state):
        if (entry["fn"] == candidate_params.get("fn")
                and entry["sector"] == candidate_params.get("sector")
                and entry["numeric_params"] == cand_numeric):
            return True
    return False

# ---------------- advisor-informed evolution (paper tier only) ----------
def bank_key(params):
    """Parameter-bank bucket within a family. Normally the sector; a macro
    proxy gets its own bucket, because the best lookback for steel prices says
    nothing about the best lookback for crude oil."""
    proxy = params.get("proxy")
    sector = params.get("sector")
    return f"{sector}:{proxy}" if proxy in MACRO_PROXIES else sector

def mutate_params(current, advisor_params, weight):
    """Blend a contestant's current numeric hyperparameters toward the
    advisor bank's top pick for its (family, sector) bucket, weighted by
    the tournament's current trust_weight. Categorical fields (fn, sector,
    leader, proxy) are never changed -- only numeric params inside the
    same mechanism-bounded range the seed grid already uses."""
    out = dict(current)
    for key, (lo, hi, decimals) in PARAM_BOUNDS.items():
        if key in current and key in advisor_params:
            blended = (1 - weight) * current[key] + weight * advisor_params[key]
            blended = min(max(blended, lo), hi)
            out[key] = round(blended, decimals) if decimals else int(round(blended))
    return out

def clearly_behind_benchmark(s, bench_map, n_tests):
    """True if this contestant trails the benchmark by more than luck explains:
    promotion_check()'s beat-the-benchmark test turned upside down, with the
    same alpha and the same correction for the number of contestants. False
    when there is no benchmark or too little history. How often it is fooled:
    docs/research/Q9_small_group_learning.md."""
    n_paired, _, ex_sharpe = excess_return_stats(s.get("history", []), bench_map)
    return ex_sharpe <= -multiplicity_sharpe_floor(
        n_paired, n_tests, RULES["promotion_alpha"])

def propose_evolutions(rows, reg, con, bank, trust_weight):
    """Rank all live contestants tournament-wide (same order as the report
    table); any rung-0 contestant outside the top EVOLUTION_TOP_N, or clearly
    behind the benchmark (the only route when the arena is small), with
    enough evaluation history, gets retired in favor of ONE new registry
    key mutated toward the advisor bank's best pick. Never mutates an
    entry in place (Law 2's mechanical invariant) and never touches a
    contestant already on a real-money rung."""
    born = []
    bench_map = benchmark_returns(reg, con)
    n_tests = sum(1 for n, c in con.items()
                  if not c["retired"] and not reg.get(n, {}).get("permanent"))
    for rank, r in enumerate(rows, start=1):
        name = r["strategy"]
        s = con.get(name)
        if s is None or (rank <= EVOLUTION_TOP_N
                         and not clearly_behind_benchmark(s, bench_map, n_tests)):
            continue
        if (reg.get(name, {}).get("permanent")
                or s["rung"] != 0 or s["retired"] or s["evolved_out"]
                or not finite_record(s)
                or s["days_on_rung"] < RULES["min_days_on_rung"]
                or s["trades"] < RULES["min_trades"]):
            continue
        params = reg[name]
        picks = bank.get(params["fn"], {}).get(bank_key(params))
        if not picks:
            continue
        best = picks[0]["params"]
        new_params = mutate_params(params, best, trust_weight)
        if new_params == params:
            continue
        if already_failed(new_params, {"registry": reg, "contestants": con}):
            continue   # exact repeat of a setup already proven not to work
        gen = (s["lineage"] or {}).get("gen", 0) + 1 if s["lineage"] else 1
        if len(reg) >= MAX_CONTESTANTS:
            continue
        child = f"{name}_evo{gen}"
        suffix = 2
        while child in reg:
            child = f"{name}_evo{gen}_{suffix}"; suffix += 1
        mean = s["sum_ret"] / max(s["days_in_market"], 1)
        reg[child] = new_params
        con[child] = blank_stats(lineage=dict(
            parents=[name], mechanism="advisor_evolve", gen=gen,
            advisor_weight_used=trust_weight,
            parent_mean_ret=round(mean, 6), parent_rank=rank,
            bank_source=picks[0]))
        s["retired"] = True
        s["evolved_out"] = True
        born.append(child)
    return born

def crossover_breed(parent_a, parent_b):
    """Combine two same-family, same-sector parents' calibrated numeric
    parameters into a child's. Uniform per-gene inheritance -- each
    numeric parameter independently inherited from a or b with equal
    probability, mirroring biological crossover rather than just
    averaging. Categorical fields (fn, sector, leader/proxy) must already
    match between parents (enforced by the caller) and carry over as-is.

    Mechanism (Law 1 requires one): when two independently-conceived
    hypotheses in the same family and sector have both proven profitable
    in live paper trading, recombining their calibrated parameters is a
    reasonable bet the child inherits calibration quality from both --
    the trading-strategy equivalent of ensembling two independently
    validated parameter fits. This is not data-mining a new mechanism;
    both inputs already cleared the same live-evidence bar as everything
    else in the tournament.

    Never mutates either parent -- returns a fresh params dict only."""
    assert parent_a["fn"] == parent_b["fn"]
    assert parent_a.get("sector") == parent_b.get("sector")
    child = dict(parent_a)
    gene_map = {}
    for key in PARAM_BOUNDS:
        if key in parent_a and key in parent_b:
            source = random.choice(("a", "b"))
            child[key] = parent_a[key] if source == "a" else parent_b[key]
            gene_map[key] = source
    return child, gene_map

def attempt_breeding(reg, con):
    """Top-BREEDING_TOP_N profitable paper-tier contestants may mate and
    produce an additional child -- 'they need to earn to reproduce'.
    Ranked among paper-tier (rung 0) contestants only, by equity; a
    real-money-rung contestant is never part of this ranking or pool.
    Eligibility: profitable (equity > 1.0) with real evidence (enough
    trades AND at least RULES["min_days_on_rung"] days on rung -- see the
    Q6 note at the eligibility filter), not already retired/evolved-out
    this round. Within each
    (family, sector) bucket the two fittest eligible parents mate --
    crossover requires a shared mechanism, see crossover_breed(). Bounded
    by MAX_CONTESTANTS and BREEDING_MAX_NEW_PER_ROUND so a lucky week
    can't explode the population."""
    paper_live = [(n, s) for n, s in con.items()
                  if s["rung"] == 0 and not s["retired"] and not s["evolved_out"]
                  and finite_record(s) and not reg.get(n, {}).get("permanent")]
    paper_live.sort(key=lambda ns: ns[1]["equity"], reverse=True)
    eligible = [n for n, s in paper_live[:BREEDING_TOP_N]
                if s["equity"] > 1.0 and s["trades"] >= BREEDING_MIN_TRADES
                # Q6 fix, added 2026-08-30 with Het's fresh explicit
                # authorization (docs/research/Q6_breeding_overfitting.md).
                # Without this, crossover could fire at ~day 40, where a
                # ZERO-EDGE contestant looks "profitable" 43% of the time --
                # so "equity > 1.0" was close to a coin flip and breeding
                # propagated luck into children. propose_evolutions() has
                # always had this same gate; the docs claimed breeding did
                # too, and it did not. This makes the code match the
                # documented, intended behaviour.
                and s["days_on_rung"] >= RULES["min_days_on_rung"]]

    buckets = {}
    for name in eligible:
        p = reg[name]
        buckets.setdefault((p["fn"], p.get("sector")), []).append(name)
    bucket_keys = list(buckets.keys())
    random.shuffle(bucket_keys)

    born = []
    for key in bucket_keys:
        if len(born) >= BREEDING_MAX_NEW_PER_ROUND or len(reg) >= MAX_CONTESTANTS:
            break
        members = buckets[key]
        if len(members) < 2:
            continue
        members.sort(key=lambda n: con[n]["equity"], reverse=True)
        a, b = members[0], members[1]        # the two fittest in this bucket mate
        child_params, gene_map = crossover_breed(reg[a], reg[b])
        gen = max((con[a]["lineage"] or {}).get("gen", 0),
                  (con[b]["lineage"] or {}).get("gen", 0)) + 1
        # Truncate parent names in the child's name -- without this, names
        # concatenate across generations and grow unbounded (seen in
        # testing: chains like "x_x_x_..." after several breeding rounds).
        # Full ancestry is still preserved exactly in lineage["parents"].
        short_a, short_b = a[:18], b[:18]
        child = f"{short_a}_x_{short_b}_g{gen}"
        base, suffix = child, 2
        while child in reg:
            child = f"{base}_{suffix}"; suffix += 1
        reg[child] = child_params
        con[child] = blank_stats(lineage=dict(
            parents=[a, b], mechanism="crossover", gen=gen, gene_map=gene_map))
        born.append(child)
    return born

def update_advisor_trust(con, adv_state, bench_map):
    """'How much to listen to the advisor' is decided collectively: every
    advisor-evolved lineage child that has finished its own evaluation
    window -- or was retired before reaching it, which is a verdict too;
    counting only survivors would flatter the advisor -- is scored against
    the parent it replaced AND against the benchmark over its own days. If
    most of them beat both, nudge trust_weight up; otherwise nudge it down.
    The parent alone is too easy a bar: it was replaced after a bad run, so
    a no-better child beats it 94% of the time (Q9). Only scores mechanism="advisor_evolve" lineage -- crossover and
    spawn_neighbor children don't have a single "parent replaced" to
    compare against, so they're not part of this vote."""
    beat, total = 0, 0
    for s in con.values():
        if (not s["lineage"] or s["lineage"].get("mechanism") != "advisor_evolve"
                or s["trust_scored"] or not finite_record(s)
                or not math.isfinite(s["lineage"]["parent_mean_ret"])
                or (s["days_on_rung"] < RULES["min_days_on_rung"]
                    and not s["retired"])):
            continue
        child_mean = s["sum_ret"] / max(s["days_in_market"], 1)
        total += 1
        excess = excess_return_stats(s.get("history", []), bench_map)[1]   # nan: no
        if child_mean > s["lineage"]["parent_mean_ret"] and excess > 0:
            beat += 1
        s["trust_scored"] = True
    if total == 0:
        return adv_state
    step = 0.05 if beat * 2 > total else -0.05
    new_weight = min(max(adv_state["trust_weight"] + step, 0.05), 0.9)
    adv_state["trust_weight"] = round(new_weight, 3)
    adv_state["history"].append(dict(
        date=str(pd.Timestamp.now(tz="UTC").date()),
        children_evaluated=total, children_beat_parent=beat,
        new_trust_weight=adv_state["trust_weight"]))
    adv_state["history"] = adv_state["history"][-100:]
    return adv_state

# ---------------- promotion test (Q5 fix, one shared implementation) ------
# Why this lives in one function instead of being written out inline in
# report(): agents/judge/judge.py independently re-implemented the old
# inline check, so the two could silently drift apart and disagree about
# who deserves real money. Both now call promotion_check().
#
# Evidence level for the reasoning behind these gates: LEVEL 1
# (theoretical/simulated -- see docs/research/Q5_statistical_power.md).
# The gates themselves are live code; the *justification* is simulation.

def benchmark_returns(reg, con):
    """{date: daily_net_return} for the permanent benchmark contestant
    (nifty_benchmark, P0-3), or None if the arena has no benchmark.

    None is deliberately treated as "cannot verify" -> no promotion, NOT
    as "no benchmark to beat, so anything passes". Failing closed is the
    correct direction for a gate whose entire purpose is withholding real
    money until an edge is demonstrated."""
    for name, s in con.items():
        if reg.get(name, {}).get("permanent") and s.get("history"):
            return {row[0]: row[1] for row in s["history"]}
    return None


def excess_return_stats(hist, bench_map):
    """Pair a contestant's daily net returns against the benchmark's BY
    DATE and summarise the difference (the classic information ratio).

    Pairing day-by-day is the whole point: contestant and benchmark ride
    the same market, so subtracting the benchmark cancels most of the
    common factor that Q5 showed was manufacturing false positives. A
    contestant that merely rose with the index nets out to ~0 here.

    Returns (n_paired, mean_excess, annualised_excess_sharpe). Sharpe is
    NaN below MIN_SHARPE_SAMPLE_DAYS paired days, matching report()'s
    existing treatment of an under-sampled variance estimate."""
    if not bench_map:
        return 0, float("nan"), float("nan")
    # De-duped by date (last write wins, matching bench_map's own dict
    # convention) before pairing -- an un-deduped hist would let a
    # same-day double run of update() count that day's excess return
    # twice, inflating n_paired and double-weighting it. Found in the
    # 2026-09-13 adversarial review, fixed alongside the rounding bug
    # below (Het's fresh authorization, same conversation).
    hist_map = {row[0]: row[1] for row in hist}
    diffs = [r - bench_map[d] for d, r in hist_map.items() if d in bench_map]
    n = len(diffs)
    if n < MIN_SHARPE_SAMPLE_DAYS:
        return n, float("nan"), float("nan")
    mean = sum(diffs) / n
    var = max(sum(d * d for d in diffs) / n - mean ** 2, 1e-12)
    return n, mean, mean / math.sqrt(var) * math.sqrt(252)


def multiplicity_sharpe_floor(n_days, n_tests, alpha):
    """The annualised Sharpe a ZERO-EDGE contestant would clear only
    alpha/n_tests of the time, given n_days of daily observations.

    The maths (same model Q5 verified two independent ways): with no real
    edge, an annualised Sharpe estimated from n daily returns is
    approximately Normal(0, 252/n), so its standard deviation is
    sqrt(252/n). Requiring z_(1 - alpha/K) standard deviations is the
    standard Bonferroni correction for running K comparisons at once --
    which is exactly what a 26-contestant tournament does every week.

    n_tests is the number of contestants competing THIS round. Q6
    (docs/research/Q6_breeding_overfitting.md) showed the population
    churns, so the number of distinct hypotheses tested over the
    project's life exceeds the number alive at any instant -- meaning
    this correction is a FLOOR, not a ceiling. Documented rather than
    silently over-corrected."""
    if n_days < MIN_SHARPE_SAMPLE_DAYS or n_tests < 1:
        return float("inf")     # cannot certify -> cannot promote
    per_test = alpha / n_tests
    return NormalDist().inv_cdf(1 - per_test) * math.sqrt(252.0 / n_days)


def promotion_check(s, mean, sharpe, bench_map, n_tests, R=None):
    """Every condition a contestant must clear for PROMOTE, in one place.

    Returns (passed, checks) where checks is a list of
    (label, have, need, ok) suitable for printing verbatim to a human --
    judge.py renders exactly these, so the explanation a human reads can
    never disagree with the decision the machine made.

    Two real bugs fixed here 2026-09-13 (adversarial review, Het's fresh
    authorization): (1) the mean/excess-mean checks used to round to 6dp
    BEFORE comparing to the threshold, so a value genuinely just below
    the bar (e.g. 0.00049999949 < min_expectancy=0.0005) could round UP
    to exactly the bar and pass -- comparisons now use the raw value;
    judge.py already rounds independently for display, so nothing that
    reads this function's output loses precision. (2) drawdown is now
    actually checked here, not just by every current caller -- the
    docstring's "in one place" claim used to be false for any caller
    that didn't separately pre-filter it first."""
    R = R or RULES
    dd = s["equity"] / s["peak"] - 1
    checks = [
        ("drawdown", dd, R["max_drawdown"]),
        ("days_on_rung", s["days_on_rung"], R["min_days_on_rung"]),
        ("trades", s["trades"], R["min_trades"]),
        ("expectancy (mean daily net return)", mean,
         R["min_expectancy"]),
        ("sharpe", sharpe, R["min_sharpe"]),
    ]
    if R.get("require_beat_benchmark"):
        n_paired, ex_mean, ex_sharpe = excess_return_stats(
            s.get("history", []), bench_map)
        floor = multiplicity_sharpe_floor(n_paired, n_tests,
                                          R.get("promotion_alpha", 0.05))
        checks.append(("excess return vs benchmark (mean daily)",
                       ex_mean, 0.0))
        checks.append((f"excess sharpe vs benchmark, corrected for "
                       f"{n_tests} simultaneous contestant"
                       f"{'' if n_tests == 1 else 's'}",
                       ex_sharpe, floor))
    scored = [(label, have, need,
               isinstance(have, (int, float)) and not _isnan(have)
               and have >= need)
              for label, have, need in checks]
    return all(ok for *_, ok in scored), scored


def _isnan(x):
    return isinstance(x, float) and math.isnan(x)


# ---------------- weekly tournament ----------------
def report():
    killed = kill_switch_active()
    if killed is not None:
        _kill_notice(killed)
        return
    state = load_state()
    reg, con = state["registry"], state["contestants"]
    R = RULES
    # The benchmark to beat, and how many contestants are competing for a
    # promotion this round -- both needed by promotion_check() below, and
    # both computed BEFORE the loop so every contestant is judged against
    # the same arena size rather than a count that shifts mid-loop.
    bench_map = benchmark_returns(reg, con)
    n_tests = sum(1 for n, c in con.items()
                  if not c["retired"] and not reg.get(n, {}).get("permanent"))
    if R.get("require_beat_benchmark") and not bench_map:
        print("[WARNING] no benchmark contestant with history found -- the "
              "beat-the-benchmark gate cannot be evaluated, so NO contestant "
              "can be promoted this round. This fails closed on purpose "
              "(see benchmark_returns()); it is not a silent pass.")
    rows = []
    for name, s in con.items():
        if s["retired"]:
            continue
        is_benchmark = reg.get(name, {}).get("permanent", False)
        if s["rung"] == 0 and not is_benchmark:
            s["equity"] *= (1 - PAPER_HOLDING_TAX_WEEKLY)
        n = max(s["days_in_market"], 1)
        mean = s["sum_ret"] / n
        if s["days_in_market"] < MIN_SHARPE_SAMPLE_DAYS:
            sharpe = float("nan")   # not enough data for a reliable estimate
        else:
            var = max(s["sum_sq"] / n - mean ** 2, 1e-12)
            sharpe = mean / np.sqrt(var) * np.sqrt(252)
        dd = s["equity"] / s["peak"] - 1
        verdict = "hold"
        if is_benchmark:
            # P0-3: the bar to clear, never itself subject to promotion/
            # demotion/retirement/evolution/breeding -- see seed_registry().
            verdict = "BENCHMARK"
        elif not finite_record(s):
            # Never "hold": that reads as healthy. See tools/repair_nan_records.py
            verdict = "DATA ERROR"
        elif dd < R["max_drawdown"]:
            verdict = "DEMOTE"
        elif promotion_check(s, mean, sharpe, bench_map, n_tests, R)[0]:
            # Single shared implementation -- see promotion_check(). Since
            # 2026-08-30 this also requires beating nifty_benchmark by more
            # than luck would produce across n_tests simultaneous
            # contestants (Q5 fix, authorized by Het).
            verdict = "PROMOTE"
        paper_pnl = s["equity"] * PAPER_STARTING_CAPITAL - PAPER_STARTING_CAPITAL
        if TAX_MODEL == "vda_india":     # CE-3-03: display only, like the equity one
            pt_mean, tax_basis = post_tax_expectancy_vda(
                mean, s["days_in_market"], s["trades"])
        else:
            pt_mean, tax_basis = post_tax_expectancy(mean, s["days_in_market"],
                                                      s["trades"])
        rows.append(dict(strategy=name, rung=s["rung"],
                         capital=f"Rs {LADDER[s['rung']]:,}",
                         days=s["days_on_rung"], trades=s["trades"],
                         equity=round(s["equity"], 3),
                         sharpe=round(sharpe, 2),
                         dd=f"{dd*100:.1f}%", verdict=verdict,
                         paper_pnl=f"Rs {paper_pnl:+,.0f}",
                         post_tax_expectancy=round(pt_mean, 6),
                         tax_basis=tax_basis))
    df = pd.DataFrame(rows).sort_values(["rung", "sharpe"], ascending=False)
    print(df.to_string(index=False))
    if TAX_MODEL == "vda_india":
        print("\nNote: post_tax_expectancy/tax_basis (VDA30) are ranking context "
              "only, NOT part of the PROMOTE/DEMOTE verdict above. 30% flat on "
              "gains, no loss set-off, 1% TDS on sales as a cash drag -- see "
              "post_tax_expectancy_vda().")
    else:
        print("\nNote: post_tax_expectancy/tax_basis are ranking context only, "
              "NOT part of the PROMOTE/DEMOTE verdict above (verdict stays "
              "pre-tax per RULES). The Rs 1.25L/yr LTCG exemption is annual and "
              "account-wide, not credited per-strategy here -- see "
              "post_tax_expectancy()'s docstring.")
    ranked_rows = df.to_dict("records")   # tournament-wide rank order (1 = best)

    # apply verdicts + evolution
    for r in rows:
        s = con[r["strategy"]]
        if r["verdict"] == "PROMOTE":
            s["rung"] = min(s["rung"] + 1, len(LADDER) - 1)
            s["days_on_rung"] = 0
            if s["rung"] >= 2:                       # proven with real money
                kids = spawn_children(r["strategy"], reg[r["strategy"]], reg)
                if kids:
                    parent_gen = (s["lineage"] or {}).get("gen", 0)
                    for k in kids:
                        con[k] = blank_stats(lineage=dict(
                            parents=[r["strategy"]], mechanism="spawn_neighbor",
                            gen=parent_gen + 1))
                    print(f"  spawned children of {r['strategy']}: {kids}")
        elif r["verdict"] == "DEMOTE":
            if s["rung"] == 0:
                s["paper_failures"] += 1
                if s["paper_failures"] >= R["max_paper_failures"]:
                    s["retired"] = True
                    print(f"  retired: {r['strategy']}")
                else:                                 # fresh paper attempt
                    con[r["strategy"]] = {**blank_stats(lineage=s["lineage"]),
                                          "paper_failures": s["paper_failures"]}
            else:
                s["rung"] -= 1
                s["days_on_rung"] = 0
                s["peak"] = s["equity"]

    # advisor layer: evolve paper-tier stragglers, then re-score trust
    bank = load_parameter_bank().get("bank", {})
    adv_state = load_advisor_state()
    evolved = propose_evolutions(ranked_rows, reg, con, bank,
                                  adv_state["trust_weight"])
    if evolved:
        print(f"  advisor-evolved (rank > {EVOLUTION_TOP_N} or clearly behind benchmark, paper tier): "
              f"{evolved}  [trust_weight={adv_state['trust_weight']}]")
    adv_state = update_advisor_trust(con, adv_state, bench_map)
    save_json(ADVISOR_STATE_PATH, adv_state)

    # breeding: profitable top-BREEDING_TOP_N paper-tier contestants mate
    born = attempt_breeding(reg, con)
    if born:
        print(f"  bred (top {BREEDING_TOP_N} profitable, paper tier): {born}")

    save_state(state)
    print("\nRungs: 0=paper, then " +
          " / ".join(f"Rs {r:,}" for r in LADDER[1:]) + " per strategy. "
          "Real-money rungs mean YOU place/fund those trades deliberately.")

    # additive-only advisory layers -- read the already-saved state, never
    # write ledger.json, never influence a verdict above. See agents/README.md.
    try:
        from agents.risk_manager.risk_manager import report as risk_report
        from agents.reporter.reporter import weekly_digest
        risk_report(state)
        weekly_digest(rows, evolved, born, state)
    except Exception as e:
        print(f"  [warn] agents/ advisory layer failed (non-fatal, does not "
              f"affect verdicts above): {e}")

# ---------------- run archive wrapper (CE-6-01) ----------------
# main() runs update()/report() unchanged, tees their stdout so the outcome can
# be read from the literal messages they already print, then appends to
# <STATE_DIR>/archive/ via archive.safe() (an archive failure never changes the
# output flow or the exit code). A KILL run writes nothing. See
# docs/capital_engine/DATA_ARCHIVE.md.
class _Tee:
    def __init__(self, real):
        self.real, self.parts = real, []

    def write(self, s):
        self.parts.append(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()

    def __getattr__(self, name):
        return getattr(self.real, name)


def _derive_outcome(cmd, text, err):
    import re
    m = re.search(r"PHANTOM SKIPPED: (\d{4}-\d{2}-\d{2})", text)
    phantom = m.group(1) if m else None
    if "KILL SWITCH ACTIVE" in text:
        return "killed", None, phantom
    if isinstance(err, SystemExit):
        if err.code not in (None, 0):
            return "failed", None, phantom
    elif err is not None:
        return "error:" + type(err).__name__, None, phantom
    if "Arena update FAILED" in text:
        return "failed", None, phantom
    if cmd == "report":
        return "reported", None, phantom
    done = re.findall(r"Arena updated (\d{4}-\d{2}-\d{2}):", text)
    if done:                      # a catch-up run records several; keep the newest
        return "recorded", done[-1], phantom
    if "Arena update WAITING" in text:
        return "waiting", None, phantom
    if "Arena update SKIPPED" in text:
        return "skipped", None, phantom
    return "unknown", None, phantom


def _archive_after(archive, cmd, text, err):
    import datetime as _dt, hashlib, platform
    from importlib import metadata
    outcome, recorded, phantom = _derive_outcome(cmd, text, err)
    if outcome == "killed":
        return
    now = _dt.datetime.now(_dt.timezone.utc)
    ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    run_id = os.environ.get("GITHUB_RUN_ID")
    raw = LAST_RAW if cmd == "update" else None
    if raw is not None:
        archive.safe(archive.record_pull, STATE_DIR, raw, ts, run_id or now.strftime("%Y%m%dT%H%M%SZ"))
    ledger = os.path.join(STATE_DIR, "ledger.json")
    sha = None
    if os.path.exists(ledger):
        with open(ledger, "rb") as fh:
            sha = hashlib.sha256(fh.read()).hexdigest()
    versions = {"python": platform.python_version()}
    for pkg in ("pandas", "numpy", "yfinance"):
        try:
            versions[pkg] = metadata.version(pkg)
        except Exception:
            pass
    n_nan = None
    if raw is not None and len(raw):
        n_nan = int(raw.iloc[-1].isna().sum())
    archive.safe(archive.record_run, STATE_DIR, {
        "ts_utc": ts, "profile": FACTORY_PROFILE, "cmd": cmd, "outcome": outcome,
        "recorded_date": recorded, "phantom_skipped_date": phantom,
        "n_tickers": (len(raw.columns) if raw is not None else None),
        "n_nan_last_row": n_nan, "ledger_sha256": sha,
        "git_sha": os.environ.get("GITHUB_SHA"), "run_id": run_id,
        "event": os.environ.get("GITHUB_EVENT_NAME"), "versions": versions})
    if cmd == "report":
        archive.safe(archive.save_report, STATE_DIR, text, now.strftime("%Y-%m-%d"))


def main(cmd):
    global LAST_RAW
    fn = {"update": update, "report": report}[cmd]
    LAST_RAW = None
    real = sys.stdout
    tee = _Tee(real)
    sys.stdout = tee
    err = None
    try:
        fn()
    except BaseException as e:    # re-raised below: the exit code is unchanged
        err = e
    finally:
        sys.stdout = real
    try:
        import archive
        archive.safe(_archive_after, archive, cmd, "".join(tee.parts), err)
    except Exception as e:        # e.g. archive.py missing: never stop a run
        print(f"[archive warning] archive unavailable: {type(e).__name__}: {e}")
    if err is not None:
        raise err


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "update")
# A2: monthly Nifty 100 momentum (`mom_nifty100_monthly`), written 2026-12-23

Authorized by Het 2026-12-23 ("Retire 18, add the monthly test"). Paper only.

**What was already seen.** This is not a blind hypothesis. The 5-year study in
`docs/research/Q7_assets_intervals_costs.md` came first, and there monthly
trading beat daily after costs (+24.0% against +6.2% a year at Rs 25,000) while
the picks were no better than holding every stock in the list equally (+25.6%
before costs). That history earns this strategy nothing: it starts at paper with
an empty record, and only results after its first session count.

## Mechanism
Shares that outperformed over several months tend to keep doing so for a while,
usually explained by slow reaction to news. The signal moves over months, so
re-ranking daily pays fees without adding information. NSE's own Nifty200
Momentum 30 index rebalances twice a year.

## Rules (fixed)
- Universe: the frozen `nifty100` list. Rank by price change over the last 90
  sessions; hold the top 10. Same values as `mom_nifty100_lb90`; none were tuned.
- Enter at the first recorded session. After that, trade only at the first
  session of each month: sell names that left the top 10 and split the proceeds
  equally between the names that joined. Others are untouched and drift.
- Decide on the previous session's close and book at this session's close. Q7
  proposed the next open; the next close needs no extra price data and is also
  a price a person could get.
- Costs: the normal charges plus 0.10% slippage per side (an assumption).
- Long only, no leverage. It is never bred or evolved.

## Judged by
1. The normal promotion bar, which includes beating Nifty.
2. The same stocks held equally from the same start, computed from
   `factory_state/market_log.json`. Beating Nifty but not this basket means the
   stock list did the work, not the ranking.

**Falsified** if, after 12 months on paper, it is not ahead of both after costs.
Not modelled: whole shares, tax, and dividends missing from the Nifty index.

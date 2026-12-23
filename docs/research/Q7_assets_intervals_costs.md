# Q7: Are we testing the right assets, at the right interval, with every cost counted?

**Asked by Het 2026-12-23. Answer: mostly no.** Daily trading is too frequent
for these costs, all 19 live strategies trail simply holding a Nifty ETF at the
daily schedule they run on, and the ledger leaves out two real costs and books shorts nobody could hold.

Reproduce: Acceleration Tools workflow, choice `interval-study`
(`tools/study_interval_and_costs.py`; figures below are from run 51271167365).
Read-only. 1,106 scored sessions of Yahoo prices ending 2026-12-23, live signals
and live parameters. No strategy, rule or ledger was changed.

**Use:** to kill or simplify, never to promote or to choose parameters (Law 1).

## Results (yearly return, Rs 25,000 per strategy)

"Realistic" = buy at the next session's open, current charges, 0.10% slippage
per side (an assumption, not a measurement), no shorts. NIFTYBEES, bought and
held, made **+12.7%** a year over the same sessions.

| Strategy | As the ledger books it | Realistic, daily | Weekly | Monthly | Equal-weight basket of the same stocks, no costs |
|---|---|---|---|---|---|
| mom_nifty100_lb90 | +11.9% | +6.2% | +19.5% | +24.0% | +25.6% |
| mom_cement_lb40 | -10.1% | -17.0% | -4.6% | -0.2% | +5.9% |
| mom_cement_lb60 | -14.6% | -18.2% | -5.9% | -0.9% | +5.9% |
| mom_pipes_tiles_lb60 | -8.6% | -12.4% | -9.3% | -13.1% | +7.9% |
| input_cost_lag | -3.3% | -3.5% | -2.4% | +3.8% | +5.9% |
| input_cost_crude_cement | -5.5% | -7.9% | +0.1% | +3.2% | +5.9% |
| input_cost_crude_steel | -7.1% | -9.3% | +3.7% | +6.0% | +24.8% |
| best of 12 event_* (cement_t30) | +6.0% | +3.0% | n/a | n/a | +5.9% |
| worst of 12 event_* (cement_t17) | -11.1% | -13.6% | n/a | n/a | +5.9% |

("Worst" is by the realistic column. Event signals last 3 sessions, so weekly
or monthly checks do not test that idea.)

## Interval

- `mom_nifty100_lb90` trades about 42 times its capital a year. Before costs it
  made +35.9%; as booked, +11.9%. The signal looks back 90 sessions, so
  re-ranking every day mostly pays fees for reshuffling near-ties.
- NSE's own Nifty200 Momentum 30 index rebalances twice a year, on 6 and
  12-month returns ([whitepaper](https://www.niftyindices.com/docs/default-source/indices/nifty200-momentum-30/momentum-strategy-whitepaper_2026.pdf)).
- **The +24.0% monthly figure is not evidence of an edge.** The universe is
  today's Nifty 100 applied to the past, so it holds companies already known to
  have grown. Every stock in it, equally weighted, made +25.6%; momentum's
  picks were no better (t = 0.0). What the study supports is the cost saving.

## Assets

- Twelve `event_*` strategies sell the laggards short when the leader falls.
  Retail [cannot carry a cash short overnight](https://blinkx.in/en/knowledge-base/share-market/can-you-short-a-stock-overnight-in-india)
  without stock lending or derivatives, and the design record forbids shorting.
  This closes the "not verified" note in `bug_log.md`
  (event-drift-books-short-positions).
- With shorts skipped, none of the 12 beat the ETF. They are invested only 1% to
  26% of the time, and the ledger pays idle cash nothing. Even adding about 5% a
  year on idle cash, the best (`event_cement_t30`) would make roughly 8%.
- `event_cement_t40/t50` and `event_infra_t40/t50` have not traded since July.
  `event_steel_t40` and `t50` are the same record: Tata Steel's only moves over
  4% (+5.8% on 2 Nov, -8.4% on 23 Nov) were also over 5%. Not a bug, but two
  slots for one result.
- 18 of 19 live strategies sit in four small groups of 4 to 7 stocks. Each slot
  also raises the bar every other strategy must clear (Q5).
- Gold, government bonds and cash are absent: `shield_nse` is built but disabled.

## Costs

| Cost | In the ledger? |
|---|---|
| STT, exchange fee, stamp duty, GST: 0.222% per round trip | Yes, matches [Zerodha's current list](https://www.zerodha.com/charges) |
| Depository fee, Rs 15.34 per stock sold | Yes, matches |
| Buying at the next open instead of the signal's own close | **No** |
| Slippage (spread and price impact) | **No** |
| Whole shares | **No.** Rs 25,000 over 10 stocks is Rs 2,500 each; 28 of the Nifty 100 cost more than that on 2026-12-22 |
| Tax on gains | Shown, not deducted: 20% short-term, 12.5% long-term. The [4% cess](https://www.aaptaxlaw.com/income-tax-guides/tax-on-sale-of-listed-shares-stcg-ltcg-2026-27.html) is left out, so 20.8% and 13% |
| Interest on idle cash | **No** (this one understates results) |

The first two "No" rows cost `mom_nifty100_lb90` about 6 points a year when
traded daily (+11.9% to +6.2%).

## Limits

One five-year window, mostly rising. Survivorship flatters every row. Slippage
is assumed. The monthly column averages all 21 possible start days. Yahoo opens
were used as published.

## Recommendation

**Het chose this on 2026-12-23** ("Retire 18, add the monthly test"). Built as
`mom_nifty100_monthly`, see `docs/capital_engine/hypotheses/A2_monthly_momentum.md`.
One change: it books at the next session's close, not the next open.


1. Retire the 18 strategies other than `mom_nifty100_lb90`.
2. Add a monthly Nifty 100 momentum strategy under a new name, booked at the
   next open with slippage, judged against the equal-weight basket as well as
   Nifty. It starts at paper with no credit for this study.
3. Do not add faster or intraday versions.

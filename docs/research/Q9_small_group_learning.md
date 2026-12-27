# Q9: How should the program learn with only a few strategies?

**Asked by Het 2026-12-27 ("Fix it and create pr"). Proposed; live once merged.**

The learning step only replaced strategies ranked below 10th. Since 2026-12-23
only two adjustable ones are live, so it could never run.

## The rule
A paper strategy is also replaced, at any rank, when it is **clearly behind
Nifty**: the project's existing promotion test (beat Nifty by more than luck,
`promotion_alpha` 0.05, corrected for the number of strategies) turned upside
down. No new number was chosen. Everything else still applies: 126 recorded
days and 10 trades first, paper only, a new entry that starts from zero, and
settings moved part of the way (`trust_weight`, 25% today) toward the monthly
training's best pick.

Disclosed: when this was written, `mom_nifty100_lb90` had 81 of 126 days and
trailed Nifty at -1.4 standard errors. The rule needs about -1.96, so it would
not have fired. The figures below were not used to choose or tune it.

## How often it is fooled
`python3 tools/analyze_small_group_learning.py`: 20,000 simulated strategies per
row, weekly checks from day 126, two strategies live. Level 1 evidence
(simulated, normal daily noise), not market data.

| True gap to Nifty per year | Replaced at first look | Within 1 year | Within 2 years |
|---|---|---|---|
| +10% | 0.6% | 1.4% | 1.6% |
| none | 2.6% | 7.1% | 10.7% |
| -10% | 9.5% | 26.0% | 43.0% |
| -20% | 24.7% | 56.8% | 83.3% |
| -30% | 48.2% | 84.8% | 98.5% |
| -50% | 88.6% | 99.7% | 100.0% |

A wrong replacement costs the time already recorded, never money. The rule says
only that the old settings did badly. It does not show that the new ones are
better; the new entry has to earn that from zero.

## Second fault fixed
The program raises its trust in the training when a replacement beats the
strategy it replaced. That strategy was picked for a bad run, so an equally poor
replacement beats it 94% of the time. A replacement must now also beat Nifty
over its own days.

## What still will not learn
- `mom_nifty100_monthly` is never adjusted: its rules are fixed for the whole
  test (`docs/capital_engine/hypotheses/A2_monthly_momentum.md`).
- So one strategy, `mom_nifty100_lb90`, can be adjusted today. If it falls 12%
  from its peak first, it restarts and its 126 days start again.
- Breeding needs two profitable strategies of the same kind and sector. There
  are none, and this change does not touch it.

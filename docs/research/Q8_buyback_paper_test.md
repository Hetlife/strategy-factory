# Q8 — Does tendering into buybacks as a small shareholder pay?

**Status: PAPER TEST, rules fixed 2026-12-23, before the first live deal.**
Authorised by Het 2026-12-23: "Start the paper test". No real money, no broker
code, no shorting, no leverage. Separate from the tournament: it does not touch
`ledger.json`, `RULES`, `LADDER` or any contestant.

## Mechanism (stated before testing)
In a tender-offer buyback a company buys its own shares at a fixed price above
the market. SEBI rules reserve at least 15% of the offer for people holding up
to Rs 2 lakh of the share, so a small holder gets far more accepted than a
fund, and a fund cannot use that quota. The risk is a fall in the shares that
are handed back.

## Rules (frozen; the code copy is `RULES` in `buyback_paper.py`)
1. Every tender-offer buyback on SEBI's own filing list counts, good-looking or
   not. Excluded: SME-platform shares (sold only in large lots) and shares
   costing more than Rs 50,000 each.
2. A deal counts only if the tracker saw the filing before 15:00 IST on the last
   day to buy, and that day is 2026-12-24 or later.
3. Buy Rs 50,000 at the close of the last session before the record date. At
   most four deals open at once, handed out in date order.
4. Tender every share. Sell what comes back at the close of the fifth session
   after the offer closes.
5. Charge the project's normal costs, plus one DP charge for the tender and one
   for the sale, then 20% tax.
6. Judge the first 25 deals together, once. Continue only if the average result
   after tax beats both the Nifty over the same days and a 6.7%-a-year arbitrage
   fund. Otherwise stop. No early verdict in either direction.
7. A changed rule is a new test with a new start date.

## The acceptance guess
Nobody knows the acceptance ratio when buying. On the 29 past deals of 2026 it
followed the premium closely (correlation -0.90 on a log scale): the more
generous the price, the more people tender. The frozen guess is
`100 * exp(-0.0592 * premium %)`. It is recorded with every deal and does
**not** choose deals. If it holds up, a later test may use it to skip bad ones.

## Evidence so far: a look back, not proof
`tools/diagnose_buyback_tender.py`, real Yahoo closes, 29 deals of 2026: mean
+2.96% net per deal at Rs 50,000, +2.16% over the Nifty, 22 of 29 positive,
worst -8.63%. The list came from a third-party site and misses some
deals that SEBI lists, so treat the average as uncertain. The same site shows
2024 at only about +1.2% before costs over 28 deals.

Rehearsal, 2026-12-23: the tracker's own code on SEBI's newest 25 filings, as if
started 2026-06-01 and as if each filing was seen on its SEBI listing date. It
found the share, dates and price for 22 without help (VRL's close date, and
two filings with no letter of offer or no price, need a person). Acceptance was
in SEBI's documents for only 6 deals; 14 were filled in from the third-party
site. Result: 14 finished deals, 11 positive, +2.42% after tax against +1.97%
for the Nifty. These are mostly the same 2026 deals as above, not new evidence.

## Known limits
- SEBI's page often never gets the result notice, so expect to type the
  acceptance figure by hand for about half the deals (`manual_facts.json`, with
  its source). The report lists which ones.
- The buy is booked once the letter of offer is read, or a week after the record
  date without one, because scanned announcements can misread a date.
- Yahoo closes stand in for a real fill, and dividends in between are ignored.
- Which shares are accepted is rounded down to whole shares.
- Rs 2 lakh per person per buyback is a hard ceiling, so this cannot grow
  without limit even if it works.

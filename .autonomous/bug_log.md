# Bug log (append-only) — what broke, what fixed it, what's still open

Separate from `AUTONOMOUS_LOG.md` (terse action-by-action record) and
`AUTONOMOUS_TODO.md` (narrative decisions). This file is specifically for
defects found in the system's own logic — so a future session (or Het)
can see at a glance what's already been caught and fixed vs. what's still
live. Format: `STATUS | date found | short id | what broke | fix / next step`.

---

## OPEN

- **FIXED ON BRANCH, NOT MERGED | 2026-12-27 | learning-step-cannot-fire | MEDIUM** --
  `propose_evolutions()` only replaced strategies ranked below 10th. After 18
  were retired on 2026-12-23 only two adjustable ones were left, so it could
  never run. **Fix:** a paper strategy clearly behind Nifty also qualifies, at
  any rank. The advisor's trust score now also requires a child to beat Nifty:
  beating its parent alone happens 94% of the time by luck. See Q9.

- **FIXED, MERGED (PR #36) | 2026-12-23 | withdrawn-close-double-counts | HIGH** --
  Yahoo blanked ^NSEI's 2026-12-22 close after we had recorded it. The next
  session's return would then have spanned both days, counting 12-22 twice for
  the benchmark. **Fix:** a session waits if a held ticker's previous close was
  withdrawn, and a blank index close is restored from our own archived pull.

- **FIXED, MERGED (PR #30) | 2026-12-22 | sessions-lost-to-late-runs | HIGH** --
  `update()` recorded only the newest price row it saw. GitHub starts the 12:45 UTC
  cron 2-17 h late and Yahoo posts closes piecemeal over the next day, so between
  2026-11-06 and 2026-12-14 six real sessions were never recorded (11-06, 11-27,
  12-01, 12-04, 12-08, 12-14), two were recorded from mid-session prices (12-11,
  12-16), 12-10 was recorded after 12-11, and 11-30/12-07/12-09 with 21-29 closes
  missing. The 2026-10-08 note's claim that a missed session is "folded into the
  next" was wrong: the return was dropped. **Fix:** record every finished session
  since the last recorded one, in order; never one still open; wait up to 3 days
  for missing prices. Replaying the archived downloads at their real run times:
  old code misses 5 of 28 sessions, new code records 28 of 28 in order. Past gaps:
  `tools/replay_sessions.py`, Acceleration Tools > `replay-apply` (needs Het's yes).
- **FIXED, MERGED (PR #30) | 2026-12-22 | nan-equity-freezes-contestant | HIGH** --
  Yahoo returned one ticker's column empty (AMBUJACEM 11-20, KNRCON 12-18); the
  NaN return made `input_cost_crude_cement` (since 2026-11-19) and
  `event_infra_t20` (since 2026-12-18) NaN for good while report() said "hold".
  **Fix:** retry empty tickers, never book a NaN, verdict DATA ERROR, health_check
  ERROR. Both records repaired 2026-12-22 (1ad2d92).
- **FIXED, MERGED (PR #30) | 2026-12-22 | learning-step-gaps | MEDIUM** --
  (a) mom_nifty100 and input_cost_crude_steel had no training bucket, so could
  never learn; (b) input_cost_crude_cement would have learned from the steel-price
  bucket; (c) advisor children retired before day 126 were never scored, so only
  survivors voted on trust_weight; (d) one NaN day silently dropped that day from
  a training backtest. The learning step has never fired yet, by design: it needs
  126 days and 10 trades (oldest contestant: 111 days).

- **FIXED ON BRANCH, NOT MERGED | 2026-10-12 | entry-day-cost-omitted-from-promotion-stats | HIGH** --
  Het's fresh in-session authorization 2026-10-12 ("Approved entry cost fix").
  `update()` charged the entry-day cost to equity but accumulated `sum_ret`,
  `sum_sq` and `days_in_market` only `if s["positions"]` (a position ALREADY held),
  so on the day a position is first opened the cost never reached the statistics
  `report()` hands to `promotion_check()`. Found by 4 audit finders; verified in
  part on 2026-10-11 by a replica, now confirmed on the REAL `update()`.
  **Fix (factory.py, one condition):** `if s["positions"] or targets:` -- count the
  day when the book is exposed at EITHER end, so the entry day (day_ret 0, net
  -cost) joins the same series as every other day.
  **Tested for real:** `tests/test_entry_cost_stats.py` (6 tests) drives the real
  `update()` on a seeded synthetic panel with a controllable enter/hold/exit
  strategy. Proved to FAIL on the unfixed code -- days_in_market 24 vs 32 real
  exposed days; sum_ret overstated by 0.0089 (~0.9%, i.e. 8 entries x ~0.11%) --
  and PASS on the fixed code. **Containment proved by field-by-field diff** of the
  golden scenario's full ledger before vs after: the ONLY fields that changed are
  `days_in_market`, `sum_ret`, `sum_sq` (25 contestants each); equity, peak,
  history, positions, trades, days_on_rung, rung, retired, paper_failures are
  bit-identical. Booked results are untouched.
  **Golden master deliberately re-baselined** (`tests/golden/equity_nse.sha256`):
  ledger_sha256 `fbedc106...` -> `3277feda...`; 0 registry lines changed, 25
  contestant lines changed (matches the field diff). Re-baselined ONLY on Python
  3.11 + numpy 2.2.6 + pandas 2.2.3, the nearest available to CI's 3.10; on Python
  >= 3.12 the golden is red regardless (see the RETRACTED pandas entry -- float
  sum() changed in 3.12). Full suite 118 tests, twice, green on that env.
  **Limits:** (1) going forward only -- ledger history is never rewritten, so every
  existing contestant's sums still omit their PAST entry days; recomputing them
  from history would be a ledger write and is Het's call. (2) `days_in_market` now
  includes entry days, nudging `post_tax_expectancy`'s average holding period up by
  ~1 day per entry (irrelevant at the 12-month STCG/LTCG threshold). (3) Still
  needs a merge to take effect on the live daily run, which is a separate fresh yes.

- **UNVERIFIED | 2026-10-11 | audit-claims-61-of-69-never-verified** --
  The 38-finder audit returned 69 claims (8 CRITICAL, 32 HIGH, 25 MEDIUM, 4 LOW)
  but its adversarial-verification stage NEVER ran: 79 of 103 agents died on a
  session limit (reset 22:40 UTC). The workflow's own summary read
  `confirmed: [], refuted: 0` -- which means "nothing was checked", NOT "nothing
  found". Of the 69: 2 verified (the event_drift shorting claim), 8 verified in
  part (the entry-cost cluster above), 59 still UNVERIFIED. All are preserved with
  per-row status in `.autonomous/audit/2026-10-11_unverified_claims.json`. Also
  unverified: a NaN-poisoning cluster (a held ticker whose column is all-NaN makes
  `day_ret` NaN and permanently poisons equity). The mechanism is trivially true
  (NaN propagates); I checked the live ledger and found no NaN/inf in any field, and
  `fetch_prices()` ffills, so the trigger needs a ticker with NO data in the window
  -- plausible, not demonstrated. Do not act on an UNVERIFIED row.

- **CLOSED 2026-12-23 by retiring the 12 strategies (Het's choice; takes effect on merge). Overnight cash shorts confirmed not possible for retail, see Q7** | found 2026-10-11 | event-drift-books-short-positions | HIGH (rule collision, paper only)** --
  `sig_event_drift` (factory.py, `d = float(np.sign(hit.iloc[-1]))`) returns
  NEGATIVE weights whenever the sector leader falls past its threshold, and
  `update()` books the resulting short basket. Found by the 2026-10-11 audit
  (claim "HIGH") and then **reproduced independently, not trusted**:
  (1) a synthetic -10% leader day returns 6 positions, all negative, gross 1.00,
  net -1.00; (2) the LIVE `origin/main` ledger holds shorts right now --
  `event_cement_t17` has six at -0.1667 each (AMBUJACEM, ACC, SHREECEM, JKCEMENT,
  RAMCOCEM, DALBHARAT) and `event_infra_t20` has four at -0.25 (IRB, KNRCON,
  PNCINFRA, HGINFRA). An earlier read of a stale local checkout showed none --
  always check origin/main.
  **Which rule it hits:** `docs/capital_engine/00_DESIGN.md` s2 item 5 --
  "No leverage, no shorting, no margin beyond collateral held, in any class" --
  and s192 ("shorting ... no evidence"). Honest nuance: the event_drift family
  (Aug 2026) PREDATES that rule (Oct 2026), so this is a newer rule colliding
  with an older strategy, not a coding slip. CLAUDE.md's literal hard rule is
  options/futures/margin/leverage; a short is not named there, so this is a
  design-rule breach, not a CLAUDE.md one.
  **Executability (my understanding, NOT verified in this repo -- R2 does not
  cover it):** in India a retail cash-segment short generally cannot be carried
  past the day without F&O or securities-lending, so a 3-day short basket may not
  be a trade anyone could place. If right, the paper P&L is from an unplaceable
  position.
  **Why it matters beyond the rule:** `tools/validate_strategies_historical.py`
  ran this SAME function, so the 2026-09-13 five-year result for 12 of 25
  strategies ("0 of 25 cleared the bar", e.g. event_steel_t30 -74.5%) includes
  short exposure. Recorded P&L split by sign of day, last 33-72 days, shows the
  down-move days dominate the losses (event_steel_t22: down-days -13.22% vs
  up-days +3.94%) -- consistent with the shorts mattering, NOT proof they
  caused it (history rows are not split by side).
  **NOT FIXED, deliberately.** Editing the function mutates 12 contestants that
  carry history (Law 2 / hard rule: new ideas are new registry keys). Options
  for Het: (a) leave and document -- these are paper-only and already failed the
  validation; (b) add a NEW long-only function + new registry keys, retire the
  old family; (c) retire the 12 outright. A long-only variant is a DIFFERENT
  strategy, not a bugfix, and must have its hypothesis written first (Law 1).

- **RETRACTED | 2026-10-12 | unpinned-pandas-3.0-changes-the-money-path (was P0-SYSTEMIC)** --
  **THIS ENTRY WAS WRONG; the P0 label is withdrawn.** On 2026-10-11 I recorded
  that the golden-master fingerprint was red because pandas 3.0 changed
  `pct_change()`, and that the live daily run could be affected. Both claims are
  false. Found by testing my own diagnosis on 2026-10-12:
  (1) The golden is red on UNMODIFIED code at the last CI-green commit `b38f9fa`
  when run on this sandbox's Python 3.13 -- and also on 3.12 -- so nothing in the
  repo moved. It is GREEN at `b38f9fa` on Python 3.11 with numpy 2.4.6/pandas
  2.3.3 and with numpy 2.2.6/pandas 2.2.3.
  (2) It stays RED on Python 3.13 with the OLD libraries (numpy 2.2.6, pandas
  2.2.3), and red under pandas 2.3.3 AND 3.0.5 with the identical set of
  drifting contestants. So neither pandas 3 nor numpy 2.5 is the cause.
  (3) **Actual cause: the Python version.** Python 3.12 made builtin float
  `sum()` compensated: `sum([0.1]*10)` is `0.9999999999999999` on 3.11 and exactly
  `1.0` on 3.12/3.13. factory.py uses builtin `sum()` for turnover and day return,
  and the golden is a byte-exact SHA-256 of the resulting floats, so it can only
  match on Python <= 3.11. CI and the live job both pin Python 3.10
  (`tests.yml:14`, `factory.yml:82,195`), so both stay on the golden's side.
  (4) pandas 3.0 cannot be installed on Python 3.10 at all (`pip download
  pandas==3.0.5 --python-version 3.10` finds no matching distribution; newest is
  2.3.3). It therefore never reached the live daily job, whatever the unpinned
  `requirements.txt` says.
  **What survives, honestly:** the pandas-3 `pct_change()` behaviour change is
  real (verified on 3.0.5) but unreachable from the live job while it stays on
  Python 3.10; an unpinned `requirements.txt` is ordinary hygiene, not a P0; and
  anyone running the tests locally on Python >= 3.12 will see a red golden that
  means nothing. My earlier "tests.yml runs on PRs only so nothing alarmed" point
  is true but moot. **Lesson for the next session:** a red golden on a non-3.10
  interpreter is an environment artifact until proven otherwise. Reproduce on
  Python 3.11 (`python3.11 -m venv`, numpy<=2.4, pandas<3) BEFORE diagnosing, and
  re-baseline only there.

- **FIXED | 2026-10-11 | aggregator-write-ignored-kill-switch | MEDIUM** —
  `portfolio/aggregate.py --write` persisted
  `factory_state/portfolio_view.json` with no kill-switch check, while every
  other write path in the repo (update, report, advisors.train, the backfill
  tool) checked it. That made the M1 review brief's claim -- "Can any write path
  still run while a KILL file exists? (Known: none in the repo)" -- false.
  Low blast radius (a derived view, never a ledger, not wired into any
  workflow) but it is a hole in a safety mechanism, found during the M1
  post-merge review.
  **Fix:** `_kill_switch_active()` + a refusal before the write. Printing the
  table is a read and stays allowed under KILL; only persisting is refused.
  **Second-order flaw caught while testing the first fix:** the naive version
  called `factory.kill_switch_active()`, whose `KILL_GLOBAL_PATH` is RELATIVE
  (`factory_state/KILL`) and so resolves against the CURRENT DIRECTORY -- but
  this module always writes to `REPO_ROOT`. Run from any other directory and the
  guard would look for the kill file in the wrong place and write anyway. Now
  anchored at `REPO_ROOT`, taking only the filename from factory so there is one
  source for it. Global-only by design (a cross-profile read-only view should
  not be blocked by one profile's KILL -- same choice `advisors.py` makes).
  **Tested:** `tests/test_aggregate_kill_switch.py`, 4 cases, all passing --
  refuses under KILL, still writes without one, read still allowed under KILL,
  and the cwd case that catches the first attempt. Tests run against a temp copy
  of the tree so a regression can never freeze the live daily run. Full suite
  112 tests, twice, no new failures.

### FIXED + VERIFIED LIVE 2026-10-08 — phantom-trading-days-not-covered-by-idempotence-guard (found 2026-10-04, fixed CE-0-04, MERGED to main via PR #24 on 2026-10-04 by Het; effective on the next scheduled run). Historical phantom rows (6) deliberately left in place (ACCELERATION STEP 6).
Original entry:
`tools/detect_phantom_days.py` (run 37176894252): 6 of 28 judgeable days since 2026-08-26 are phantom (≥80% of tickers at exactly 0.0): 2026-08-27, 08-31, 09-14 (NSE holiday), 09-28, 10-01, 10-02 (Gandhi Jayanti). The 2026-09-13 idempotence guard keys on the DATE of the last panel row; an NSE holiday still produces a new date row because `BZ=F` trades, and `.ffill()` makes every NSE ticker "unchanged". So every holiday (and every late-posting day) advances `days_on_rung` for all contestants and adds a paired benchmark day. ACCELERATION_PLAN item 2 said item 1's guard covers this — falsified. Fix specified in `.autonomous/capital_engine/work_orders/CE-0-04.md` (select the last REAL row, same 80% rule as the detector). Changes what the gate sees → needs Het's "merge CE-0-04". Historical phantom rows are NOT cleaned by the fix (ACCELERATION STEP 6, Het's call).

- **FIX ON BRANCH, NOT YET MERGED | 2026-09-13 | ledger-duplicate-trading-days | HIGH** —
  `factory.yml`'s "Run daily arena update" step had no `if:` guard, so it
  fired on BOTH cron schedules — the weekday one and the Sunday report
  one. `update()` keys its history row on the newest date in the PRICE
  PANEL, not the calendar date of the run; over a weekend that is still
  Friday's row. So every Sunday run appended a SECOND row for Friday,
  double-counting that day's P&L into `sum_ret`/`sum_sq` and advancing
  `days_on_rung` again. **Measured in the live ledger: 26 of 27
  contestants carry duplicate dates, 142 extra rows, almost all Fridays**
  (the one non-Friday, 2026-07-14, is consistent with a Monday holiday
  making Tuesday the panel's newest row). Effect: every contestant's
  progress toward the 126-day promotion bar was overstated by roughly
  19%, and Friday returns were counted twice in every Sharpe estimate.
  Confirms as REAL and ACTIVE what the 2026-09-13 adversarial review had
  rated only a theoretical MEDIUM ("if update() ever double-fires").
  **FIX (on branch, tested, awaiting merge):** belt-and-braces — an
  idempotence guard in `update()` that refuses to record a date already
  present in any contestant's history (protects against manual dispatch
  and re-runs too), plus an `if: github.event.schedule != '30 4 * * 0'`
  guard on the workflow step (stops the pointless Sunday run entirely).
  Tested three ways in an isolated ledger copy: a re-run on an
  already-recorded date changes nothing; a genuine new trading day still
  records exactly one row per live contestant; an immediate re-run of
  that new day changes nothing. Skipping rather than overwriting is
  deliberate — the first recording of a day is the one actually observed,
  and a re-run must never be able to rewrite observed history.
  **The 142 existing duplicate rows are NOT cleaned by this fix** — see
  `.autonomous/ACCELERATION_PLAN.md` STEP 6; that rewrites recorded
  history and is Het's call. The promotion gate itself is already
  protected, because `excess_return_stats()` was made to dedupe by date
  earlier the same day.

- **OPEN | 2026-09-13 | phantom-trading-days-from-ffill | MEDIUM** —
  `fetch_prices()` ends with `px.dropna(how="all").ffill()`.
  `dropna(how="all")` only drops a date row where EVERY ticker is
  missing, so a row where most tickers are NaN — an NSE holiday Yahoo
  still lists, or a day whose data hasn't posted — survives, and
  `.ffill()` fills it with yesterday's closes. The result is a recorded
  "trading day" on which essentially every stock closed exactly
  unchanged. **Measured via `tools/detect_phantom_days.py` (built this
  session, read-only, no network needed): 2 of 5 checkable days were
  phantom — 2026-08-27 with 95% of 21 tickers at exactly 0.0, and
  2026-08-31 with 99% of 115.** Each phantom day advanced `days_on_rung`
  and added a paired benchmark day (which LOWERS the multiplicity Sharpe
  floor, since it scales as sqrt(252/n) — the unsafe direction). Sharpe
  itself moves the conservative way: extra 0.0 days shrink the mean
  faster than the standard deviation, measured at −12% to −25% for 10–27
  padded days. Net effect is mixed, which is why the tool reports
  evidence rather than asserting one direction. **Largely addressed by
  the idempotence guard above** (a phantom day usually coincides with a
  non-advancing panel), but not provably all cases. Coverage caveat:
  `market_log.json` starts later than contestant history, so the true
  phantom count over the full window is unknown and likely higher.

- **OPEN | 2026-09-13 | promotion-gate-benchmark-first-permanent-match-ambiguity | LOW** —
  `benchmark_returns()` picks the FIRST `permanent`-flagged contestant in
  dict-iteration order. Inert today (only `nifty_benchmark` is
  `permanent`), silently ambiguous if a second is ever added. Not fixed —
  no concrete failing input exists yet.

- **OPEN | 2026-09-13 | promotion-gate-input-cost-threshold-unverified** —
  the 15 never-traded contestants Het asked to "loosen" break into three
  different situations, only one of which is a real open item: (1) the 9
  original `event_*` cement/infra/steel entries already have real-data-
  grounded looser siblings added 2026-08-27 (`event_cement_t17` etc.) —
  no further action, just needs more calendar time (4 days old); (2)
  `monsoon_cement` is NOT a threshold problem at all — `sig_monsoon` is a
  deliberate dormant no-op (its registry `csv` path doesn't even match
  the real sourced file, and the real file's data ends in 2017 anyway;
  see `factory.py:269-278` and the 2026-08-27 diagnostic) — loosening its
  threshold would do nothing; (3) `input_cost_crude_cement/steel` (BZ=F
  Brent crude, 20-day -5% drop, only 6 days old) is the one genuinely
  open question — built `tools/diagnose_input_cost_threshold.py` +
  `.github/workflows/diagnose_input_cost_threshold.yml` (same pattern as
  the event_drift diagnostic) to check real BZ=F history, but running it
  needs the workflow merged to `main` first (GitHub's own
  `workflow_dispatch` platform constraint — a brand-new workflow file
  isn't dispatchable from a non-default branch). Queued for Het:
  authorize that merge (tooling-only, same category as prior diagnostic
  merges) so the real data can be checked before any threshold changes.

## CLOSED (accepted, not fixed -- distinct from FIXED below, which means an actual code fix landed)

- **CLOSED (accepted, not fixed) | 2026-08-24 | autonomous-routine-zero-commits** — the scheduled
  Routine has fired multiple times, run for real minutes with real token
  spend, and ended cleanly (not crashed) but produced ZERO commits each
  time. Hypothesis: Bash permission-classifier friction that an unattended
  session (no human to approve a prompt) can't route around. Mitigation
  attempted: updated the Routine's prompt with explicit "don't give up
  silently, try alternatives, commit what you have with a note about the
  blocker if truly stuck" instructions, re-fired as
  `cse_01LFv3QXjUowxWUHD4XwLMym`. **Not yet confirmed fixed** — check
  `get_session` status + `mcp__github__list_commits` on this branch for
  activity after that firing before trusting unattended operation.
  **Supporting evidence found interactively, same day:** while committing
  P0-3, a `git push` call hit a real error — "claude-sonnet-5 is temporarily
  unavailable (timed out), so auto mode cannot determine the safety of Bash
  right now" — i.e. the permission classifier itself timed out. In an
  INTERACTIVE session this just meant retrying the identical command a
  moment later, which then succeeded immediately. In an unattended Routine
  firing with nobody watching, a classifier timeout on the git commit/push
  step specifically would look exactly like this bug: real time and tokens
  spent, a clean-looking end state, zero commits landed. This strengthens
  the permission-friction hypothesis considerably — it's no longer just a
  guess, it's now been directly observed.
  **CONFIRMED 2026-08-24 ~19:00 UTC, definitive negative result:**
  re-checked `get_session(cse_01LFv3QXjUowxWUHD4XwLMym)` (ran 18:04:05-
  18:20:29, $3.91, 75k output tokens, ended IDLE/REVIEW_READY -- not
  crashed) against `list_commits` for that exact window. Only two commits
  landed in 18:04-18:20 (`850607a` GOALS.md, `f5c0acd` .gitignore), and
  BOTH carry an explicit `Claude-Session: https://claude.ai/code/
  session_01Xi9RuUYcgbdgDMPdh32DnD` trailer -- a direct attribution to the
  INTERACTIVE session, not the Routine. This resolves the earlier
  ambiguity conclusively: **the Routine session ran for 16 real minutes
  and produced ZERO commits of its own.** The "don't give up silently,
  commit what you have" prompt fix added earlier today DID NOT WORK.
  Reported to Het directly: the unattended dev-loop Routine cannot yet be
  trusted to make progress while he's away, even though it runs cleanly
  and doesn't crash. Root cause still unknown -- the permission-classifier
  timeout observed interactively during this same session is a plausible
  cause but NOT yet proven to be what happens inside the Routine's own
  container. Next session: this needs actual root-causing, not another
  blind re-fire-and-hope. If a way exists to inspect the Routine session's
  own transcript/tool-call log (not just get_session's metadata), that's
  the highest-value thing to check next.
  **2026-08-24 ~19:23 UTC: targeted fix attempt #2, this time with a
  specific mechanism, not a vague instruction.** Updated the Routine's
  prompt (trig_013GUxs9AwHaRvb1o4eGJRGx) to name the EXACT error text
  observed interactively ("temporarily unavailable... auto mode cannot
  determine the safety... try this action again") and give an explicit
  retry protocol: wait 5-10s, retry the identical call, up to 5 times,
  before treating it as blocked. Also gave it a specific, easily-verified
  test task (append one dated self-test line to AUTONOMOUS_LOG.md) instead
  of open-ended P0 work, so success/failure is unambiguous this time. Fired
  immediately via fire_trigger rather than waiting for the next scheduled
  slot -- session `cse_01RJf6KJXJSv3YveSfSHuLxj`, started 19:23:07 UTC.
  **Result, checked 19:33 UTC: FAILED AGAIN, unambiguously this time.**
  Session ran 19:23:07-19:31:02 (8 real minutes, $1.73, 25.5k output
  tokens), ended cleanly (IDLE/REVIEW_READY). Zero commits landed after
  19:23:34 (this interactive session's own last commit) through the test
  session's end -- no overlapping-attribution ambiguity this time, since no
  other commit happened in that window from any source. The specific,
  named retry instruction for the classifier-timeout error did NOT produce
  a commit, even against a deliberately trivial, unambiguous test task.
  **This rules out (or at least shows insufficient) the classifier-timeout
  hypothesis as the full explanation** -- two different targeted fixes have
  now failed the same way. Decision: PAUSED this Routine
  (trig_013GUxs9AwHaRvb1o4eGJRGx, disabled via update_trigger) rather than
  keep re-firing blind guesses at real cost with no diagnostic gain. Real
  root-causing needs actual visibility into what the session did internally
  (its own transcript/tool calls), which isn't available through
  get_session's metadata-only view -- that's the actual blocker on
  progress here, not another prompt tweak.
  **2026-08-25 ~02:02 UTC: third failure, confirmed via git log.** Before
  the disable above landed, the Routine's normal 5-hourly schedule fired
  again on its own at 2026-08-25T00:49:16Z (`last_fired_at` per
  list_triggers). Checked git log on the branch spanning this interactive
  session's own last commit (30b9e18, 19:23:34Z) through now (02:02Z) --
  zero commits in that entire window, from any source. That's three
  consecutive failures now (the original 3 pre-session firings, this
  session's own targeted retry-fix test, and this unattended 00:49 firing
  on the SAME updated prompt). **Routine trig_013GUxs9AwHaRvb1o4eGJRGx is
  now DISABLED** via update_trigger (enabled=false) as of 2026-08-25
  ~02:02 UTC -- do not re-enable it without an actual root cause, not
  another prompt-wording guess. The daily-report Routine
  (trig_01Y9q1Dn98ghLMD4KX7xZfxp) is unaffected and stays enabled.
  **2026-08-25 ~02:16 UTC: diagnostic-first fix attempt #3 (4th firing
  overall) -- STILL zero commits, even for a trivially small pwd/git-status
  test file.** Session cse_01Ux9dNfUj9rgiNHyaoWErEh ran 02:10:28-02:14:46
  (4 min, $0.48), ended cleanly, committed nothing at all -- ruling out
  "the real task is too big/complex" as an explanation, since the ONLY
  instructed first action was a one-file diagnostic commit.
  **LIKELY ROOT CAUSE FOUND, 2026-08-25 ~02:16 UTC:** ran a controlled
  comparison -- fired an equivalent trivial diagnostic task via
  `create_session` (session_016SJaSRnEjJxpFtWeP6BCSM) with EXPLICIT
  `source_url`/`source_revision`/`outcome_branch` parameters, instead of
  `create_trigger`/`fire_trigger`. Checked its `session_context` before it
  even ran: it carried real `sources`/`outcomes` git-repository binding.
  Every `create_trigger`-fired session checked across all 4 failed
  attempts NEVER carried any such binding -- only
  `{autofix_on_pr_create, permission_mode}`. The create_session diagnostic
  completed in under a minute and its commit (03850e3, "docs: create-session
  diagnostic test log entry") was independently verified via list_commits,
  landing 40s after session creation. **This is the strongest evidence yet:
  create_trigger sessions are not given a bound git repository/branch the
  way create_session sessions are** -- the tool schema for create_trigger
  has no source_url/outcome_branch parameter at all, unlike create_session.
  The Routine's prompt has always assumed the repo already exists at a
  known path (reading CLAUDE.md etc. as step 1) rather than explicitly
  cloning it -- if there's no bound checkout, that assumption is simply
  false for every one of these firings.
  **PROPOSED FIX** (was: not yet tested, on hold pending Het's ok):
  rewrite the Routine's prompt to explicitly
  `git clone https://github.com/Hetlife/strategy-factory.git` (using the
  proxy-injected GH_TOKEN auth) and `git checkout` the target branch as
  its literal first action, rather than assuming a checkout exists.
  **2026-08-25 ~11:03 UTC: FIX WAS TESTED, AND FAILED.** The primary
  interactive session updated the Routine's prompt to this explicit
  clone-first protocol and fired it (`trig_013GUxs9AwHaRvb1o4eGJRGx`,
  `last_fired_at: 2026-08-25T11:03:48Z`). Checked independently from a
  separate session: `git fetch origin --prune` (picked up `main` as a new
  remote branch from the PR #1 merge) and
  `git log --all --grep="clone-fix" -i` and `--grep="routine-clone-fix"`
  across every local+remote ref found **zero matching commits anywhere**.
  The Routine's own STEP 4 instruction was to append a specific,
  distinctively-named log line and push it -- that never landed, on any
  branch. **This rules out repo-binding-alone as the full explanation.**
  Even with a session that explicitly clones and checks out the correct
  branch as literally its first instructed action, it still produced zero
  commits. Two independent, structurally different fixes (retry-tuning,
  then explicit-clone) have now both failed the same way. The actual
  blocker remains what it was flagged as after the 2nd failed attempt:
  no available tool exposes what a Routine-fired session's transcript
  actually does step by step, so root-causing past this point needs
  either a fundamentally different diagnostic (not another prompt
  variant) or accepting the unattended loop isn't fixable with tools
  currently available and relying on interactive sessions instead.
  **Do not fire this Routine again without one of those two.**
  **CLOSED 2026-08-25: asked Het directly -- keep spending on more
  attempts, or accept manual/interactive check-ins?** He chose manual
  check-ins. This is not marked FIXED (it isn't) -- it's a deliberate,
  informed decision to stop investing further debug time/money into
  unattended operation and rely on interactive sessions + the (working)
  daily report Routine instead. Reopen only if a genuinely new diagnostic
  capability becomes available (e.g. real transcript visibility into a
  Routine-fired session), not on a hunch.

- **FIXED (merged to main) | 2026-08-25 | nifty-benchmark-missing-from-live-ledger** — while
  checking whether the agents were actually trading (real question from
  Het), read the actual production `factory_state/ledger.json` on `main`
  and found `nifty_benchmark` absent from the registry, despite P0-3
  merging in PR #1. Root cause: `load_state()` only calls
  `seed_registry()` when a ledger doesn't exist yet -- an existing ledger
  never picks up new seed entries added afterward. Fixed `load_state()` to
  backfill any missing seed_registry() key additively (new contestant,
  existing ones untouched). Tested against the exact real scenario.
  Commit `c449bff` on the feature branch, merged to main via PR #2
  (`b55b562`) with Het's fresh explicit confirmation. Takes effect on the
  next scheduled `factory.yml` run against main's ledger.json.

## FIXED

- **FIXED | 2026-09-13 | promotion-gate-rounding-flips-fail-to-pass | CRITICAL** —
  Het's fresh explicit authorization (2026-09-13, in-session: "Yes, fix
  both"). `factory.py`'s `promotion_check()` used to round `mean`/
  `ex_mean` to 6dp BEFORE comparing to the threshold, so a value
  genuinely just below the bar (e.g. 0.00049999949 < 0.0005) could round
  UP to exactly the bar and pass. Fixed: comparisons now use the raw
  value; `judge.py` already rounds independently for display, so no
  display precision is lost. As a side effect, this ALSO closes the
  related "-0.0 tie" finding from the same review (a value that
  previously rounded to `-0.0` and read `>= 0.0` as true no longer can,
  since there's no rounding step left to produce a false `-0.0`).
  Tested: re-ran the review's own exact repro (now correctly rejected,
  `passed=False`), a genuine-pass case (still correctly accepted), the
  gate's Monte Carlo false-positive check (150 trials/cell, unchanged at
  3.3%/4.0%/4.7% — still at/under the 5% target), and `judge.py` against
  all 25 live non-benchmark contestants in the real ledger (0 crashes, 0
  disagreements with `report()`'s own decision path, still 0 eligible
  for promotion — consistent with the Q4 finding). No RULES/LADDER/
  COST_PER_SIDE value changed, no registry entry touched.

- **FIXED | 2026-09-13 | promotion-gate-drawdown-not-checked-internally | HIGH** —
  same authorization as above. `promotion_check()` now actually computes
  and checks `equity/peak - 1 >= max_drawdown` itself, instead of relying
  entirely on every caller to pre-filter it (which they did correctly,
  but the function's own docstring claimed it was unnecessary). Tested:
  the review's own 60%-drawdown isolated-call repro is now correctly
  rejected (`passed=False`); `report()`'s and `judge.py`'s existing
  external drawdown checks still short-circuit first in the real call
  paths, so this is additive/defensive, zero behavior change to any live
  verdict (confirmed via the same 25-contestant live-ledger check above).

- **FIXED | 2026-09-13 | promotion-gate-duplicate-date-double-counting | MEDIUM** —
  same authorization, same commit. `excess_return_stats()` now dedupes a
  contestant's `history` by date (last-write-wins, matching `bench_map`'s
  own convention) before pairing against the benchmark, so a same-day
  double run of `update()` can no longer inflate `n_paired` or double-
  weight that day. Tested: a synthetic 30-day history with one date
  duplicated now correctly returns `n_paired=30`, not 31.

- **FIXED | 2026-08-29 | supervisor-false-pipeline-dead-alarm** —
  `tools/supervisor_check.py` read `factory_state/ledger.json` from the
  local checkout. But `ledger.json` is ONLY ever auto-committed to
  `main` by `factory.yml`, never to a feature branch — so any run
  against a branch sees a days-stale ledger and escalates it to an
  **error**: *"last trading update was N days ago — the daily
  factory.yml run may have stopped firing."* That is the single most
  alarming thing this monitor can say, and it was firing falsely while
  the daily run was completely healthy.
  **How it was caught:** dispatching `supervisor.yml` against the
  feature branch to verify an unrelated pip-caching change. The job
  failed with that exact message. Verified side by side at the same
  moment: branch checkout ledger dated `2026-08-25`, `main` dated
  `2026-08-28`; without `--live` exit 1 + false ERROR, with `--live`
  exit 0 + "1d ago -- fine".
  **Fix:** `supervisor_check.py` gained a `--live` flag (reusing
  `health_check.fetch_live_json`) and `supervisor.yml` now always
  passes it. A failed live fetch exits 2 rather than silently falling
  back to the stale local copy — falling back would reintroduce the
  exact false alarm. Same root cause as
  `health-check-stale-local-false-positive` below; this was the second,
  higher-severity instance of it.

- **FIXED | 2026-08-26 | health-check-stale-local-false-positive** (merged
  to main 2026-08-27/28, PR #18, `4c9a60b`)
  — `tools/health_check.py` run against a plain local checkout reliably
  reported a "registry drift" warning that wasn't real on `main` --
  because the local checkout tracks the WORKING BRANCH, but
  `ledger.json` is only ever auto-committed by `factory.yml` to `main`,
  never the branch. Every Routine prompt already said "fetch fresh,
  don't trust a stale copy" in English each firing; nothing enforced it
  in code, so it kept getting silently skipped (including by this
  session, more than once today). Fixed by adding a `--live` flag
  (`health_check.py`) and a `live=` param (`healer.report()`) that fetch
  `ledger.json` fresh from `main`'s raw GitHub content instead of
  reading the local file. Verified: `--live` shows clean against real
  main data (which already has the keys); plain local mode still
  correctly flags the genuinely-stale local copy, proving the flag does
  real work. Commit `963c466`. Not yet merged -- needs Het's review, per
  the bounded-programming rule (draft+test on branch, never self-merge).
- **FIXED | 2026-08-24 | cost-model-understated-3x** — flat `COST_PER_SIDE`
  understated real transaction cost by up to ~3x at small (rung-1) position
  sizes because real Indian equity delivery cost has a FIXED per-scrip
  component (DP charge) a flat percentage can't represent. Fixed by
  `round_trip_cost()` = variable % + fixed Rs/scrip. Verified against
  EXECUTION_PLAN.md's own acceptance criterion. Commit `38dee23`.
- **FIXED | 2026-08-24 | sharpe-variance-floor** — Sharpe computed on a thin
  sample could hit near-zero variance and blow up to an absurd value
  (~106,512 seen in testing), which could have produced a false PROMOTE.
  Fixed with `MIN_SHARPE_SAMPLE_DAYS=20` NaN guard. Commit `5669fb0`.
- **FIXED | 2026-08-24 | cost-efficiency-advisor-miscount** — advisors.py's
  cost-efficiency heuristic counted any nonzero-return day as a "trade,"
  not actual turnover events, understating true cost-per-round-trip. Fixed
  to use actual turnover-based trade count.
- **FIXED | 2026-08-24 | backtest-silent-exceptions** — `advisors.py`'s
  `backtest()` swallowed exceptions from `sig_*` functions with no
  visibility. Added warning logging (`n_errors` count printed).
- **FIXED | 2026-08-24 | lineage-lost-on-demote-reset** — a paper-tier
  contestant demoted back to a fresh attempt (`blank_stats()`) lost its
  recorded `lineage`, breaking family-tree tracking across generations.
  Fixed by threading `lineage=s["lineage"]` through the reset.
  Commit `1b7d29e`.
- **FIXED | 2026-08-24 | promotion-children-no-lineage** — children spawned
  by `spawn_children()` on promotion had no `lineage` recorded at all (only
  advisor-evolved and crossover children did). Fixed by setting
  `con[k] = blank_stats(lineage=...)` after `spawn_children()` calls.
  Commit `1b7d29e`.
- **FIXED | 2026-08-24 | crossover-name-chaining** — crossover child names
  chained unboundedly across generations (`a_x_b_x_c_x_d...`). Fixed by
  truncating parent names to `[:18]` chars + a generation suffix.
  Commit `1b7d29e`.
- **FIXED | 2026-08-24 | dashboard-auth-test-invalid** — attempted to verify
  `dashboard.py`'s private-repo raw-URL auth via `curl` from inside this
  sandbox; got HTTP 200 and initially treated that as conclusive. Then
  found `GH_TOKEN=proxy-injected` in the sandbox env — the outbound proxy
  transparently authenticates GitHub requests, so a sandbox curl succeeding
  proves nothing about what a real anonymous visitor sees. Corrected the
  record before it could be mistaken as resolved; now a standing
  `state.json.standing_env_facts` entry. Commit `6ec9d6f`.
- **FIXED | 2026-08-24 | stray-pycache-untracked** — a stop-hook flagged
  untracked `__pycache__/` files. Added `.gitignore`, removed the
  directory. Commit `f5c0acd`.

- **FIXED | 2026-08-29 | registry-drift-warning-indistinguishable-from-real-failure** —
  `tools/health_check.py`'s registry-drift warning fired on essentially
  every run and the docs told every session to ignore it as
  "self-healing." That was true most of the time, which is precisely
  what made it a latent hazard: if `load_state()`'s backfill ever
  genuinely broke, the warning would have looked **byte-identical** to
  the benign case, and every session had been trained to wave it
  through. Nobody would have noticed a new contestant silently never
  entering the ledger — it would just quietly never collect evidence.
  Same cry-wolf failure mode as `supervisor-false-pipeline-dead-alarm`
  above, but inverted: that one cried wolf too often, this one would
  have stayed silent when it mattered.
  **How it was caught:** not by a failure — by asking, while
  front-loading work, why a warning that appears on every single check
  is worth printing at all if the answer is always "ignore it."
  **Fix:** added `_ledger_last_update_date()` (contestant `history` is
  the honest source; `ledger.json` has no top-level timestamp) and the
  warning now reports the ledger's last `update()` date. That one fact
  makes the two cases mechanically separable: ledger date NEWER than
  the key's merge date means an `update()` ran and did not pick the key
  up → the backfill is broken, a real bug. Older or equal → genuinely
  just waiting for the next run. The message now instructs the reader
  to make that comparison rather than asserting everything is fine, and
  the undated-ledger case gets its own wording instead of referring to
  a date that doesn't exist. RUNBOOK 1 gained Step 1.3a (an explicit
  decision table, its git command verified against real state),
  RUNBOOK 2 no longer counts an unchecked warning as a pass, and
  SESSION_PLAYBOOK.md was brought in line so a cheaper model can't get
  contradictory instructions. Commit `62d96f8`, on branch, unmerged.

### NOTE (2026-10-08, live evidence) — Yahoo's current-day NSE row is empty at run time; one session can be folded into the next
Run 37671669431 (Wed 2026-10-07 19:04 UTC, ~9h after the NSE close) printed `PHANTOM SKIPPED: 2026-10-07 (100% unchanged)` then `Arena updated 2026-10-06`. So Yahoo's row for the current day is still unposted (forward-filled, 100% unchanged) at run time, the CE-0-04 guard skips it, and the previous real session is recorded instead. Result: ledger dates 2026-10-05 and 10-06 are real (1% of tickers unchanged), zero new duplicate rows, each real day recorded exactly once with the correct day-over-day return. Before the guard these unposted rows were booked as fake zero-return days (6 of 28). Consequence to remember: the paper arena lags the market by one session — harmless for research, but any real-money adapter must NOT use Yahoo for timing; NSE UDiFF bhavcopy (~30-60 min after close, R2 section 6) or the broker API is the data source for execution.

**Correction/extension, same day (R4):** a later check showed the 2026-10-07 bar is STILL NaN a day later for 3 of 6 ETFs (GOLDBEES, NIFTYBEES, LIQUIDCASE), and 2026-10-02 (a holiday) is forward-filled for some tickers and NaN for others. So the cause is not only "Yahoo posts late": Yahoo's NSE daily series has holes that may never fill. The CE-0-04 guard still prevents fake days; the cost is that an unfilled session's return is folded into the next day's return. OPEN, LOW, no fix scheduled: reconcile with NSE UDiFF bhavcopy before any real-money step (see docs/capital_engine/research/R4_shield_tickers_check.md).

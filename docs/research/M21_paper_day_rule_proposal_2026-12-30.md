# Which paper-trading days count: proposal (C-4, B-3, C-5, RD-11)

**Date:** 30 December 2026. **Status:** proposal with working code and tests. **Nothing is agreed or registered yet.** Decision needed by **15 January**.
**Code:** `tools/operations/day_rule.py`, read-only. It reads what the loop and the monitor already record.

## Why now
The day-10 and day-20 targets need a rule for which days count. If it is written after the results are known, it can be bent without anybody meaning to.
It must therefore be fixed and published **before 19 January**.

## A day counts only if all of these hold
| # | Point | Proposed limit |
|---|---|---|
| 1 | US trading day by the exchange calendar | half days count, with their own hours |
| 2 | The loop ran | at most 1 of 26 scans missing, none interrupted |
| 3 | It was able to trade | at most 2 scans blocked for a technical reason |
| 4 | The monitor is **proven** to have run | no gap over 15 minutes from open to close |
| 5 | No critical alarm open in the session | none, planned drills included |
| 6 | The system is the registered one | exact match; **a change starts both counts again** |

- **Normal results are not faults:** no good candidate, a trade already open, the daily cap, a price that moved away, or an M14 limit that was reached.
- **Technical:** no authorisation, no data, delayed quotes, no broker, an open review, and every reason the rule does not know.
- **What cannot be read is UNKNOWN** and does not count.
- **Profit or loss plays no part** in whether a day counts.
- **Targets:** 20 qualifying days, and among them 10 in a row (RD-11). A trade that still needs review keeps the result open.

*Consequence:* the daily authorisation must be active within the first half hour. Two late scans are allowed; the third costs the day.

## The question about profit, and an honest expectation
**Day 20 cannot show whether the strategy makes money.** The loop holds one trade at a time, for up to three days, so 20 days give roughly 7 to 60 closed trades.

| True average result per trade | Closed trades needed |
|---|---|
| 0.1 R | about 890 |
| 0.2 R | about 220 |
| 0.3 R | about 100 |

*Assumes a spread of 1.2 R per trade, a one-sided 5% test and an 80% chance of finding a real effect. R is the amount risked on the trade.*

**Proposal:** ask the question **once**, when at least **200 trades** are closed. It is answered yes only if the lower 95% limit of the average net result, after all fees, is above
zero. Until then the answer is "not enough evidence", which is neither a pass nor a failure. Day 20 proves that the system **works**, not that it **earns**.

## How it is registered
1. The numbers here are agreed, together with the open points below.
2. `day_rule.py register` prints one record with a digest over every number, the system and the first day.
3. The operator posts the digest on GitHub before 19 January. GitHub's own time stamp shows that the rule came first. *(It shows the time, not the independence:
   the repository's owner could edit a comment, and GitHub marks an edited comment.)*

## Decisions needed
| # | Decision | Recommendation |
|---|---|---|
| 1 | The limits in the table (1 scan, 2 blocked, 15 minutes) | as proposed |
| 2 | Does a day with a planned drill count? | no: drills belong to P3 or to a day that is given up |
| 3 | At least 200 closed trades for the profit question | yes |
| 4 | Which symbols, and `--min-score` | open since D-P-2 and D-P-3; both are part of the registered system |

## Still to build after the decision
- Each day's record of the running system (commit, clean checkout, unit files, settings without secrets). Without it no day can qualify, by design.
- The exchange calendar as a file, and the verdict in the daily summary.
- The link to `research/integrity` (one evaluation only, C-5).
- The statistical evaluation of closed trades, including trades that overlap in time.

## Not proven
Tested on records written by the loop's own journal and the real monitor, not on a real paper day. The log times are taken as UTC, as found on the server on 29 December.

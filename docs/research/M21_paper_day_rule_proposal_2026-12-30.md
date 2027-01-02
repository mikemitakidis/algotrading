# Which paper-trading days count: proposal, version 5 (C-4, B-3, C-5, RD-11)

**Date:** 30 December 2026. **Status:** proposal with working code and tests. **Decided so far: only point 8** (the daily loss limit). Nothing is registered. The other decisions are needed by **15 January**.
**Version 2** answered the review of version 1 ([PR #49](https://github.com/mikemitakidis/algotrading/pull/49#pullrequestreview-6562117644)), point by point.
**Version 3** answers the [review of version 2](https://github.com/mikemitakidis/algotrading/pull/49#pullrequestreview-6564742645): a wrong "closed" entry can no longer hide a failed day, and modelled costs are kept strictly apart from observed ones.

**Version 4** (31 December) answers [R56-8](https://github.com/mikemitakidis/algotrading/pull/56#pullrequestreview-6579680756): a day on which a permanent risk stop was active does not count (point 7).
**Version 5** (2 January 2027, rule version 7 in the code) adds point 8, the daily loss limit, with the owner's [decision of 2 January 2027](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8312965838).

| Review point | Answer | Code (`tools/operations/`) |
|---|---|---|
| 1. A missing trading day could hide | A frozen calendar that lists the **closed** days, compared every time with the exchange's own holiday rules. Neither a forgotten nor an invented entry can hide a day | `market_calendar.py`, `us_market_calendar_2027.json` |
| 2. Evidence of the running system | A record after every monitor run, every 5 minutes: commit, every file, packages, units as loaded, settings | `day_evidence.py` |
| 3. What "unattended" means | A list of manual actions, each with an automatic trace | `day_evidence.py`, `day_rule.py` |
| 4. Symbols and minimum score | **Open: operator's decision**, prepared below | |
| 5. The profit question | Exact procedure, fixed in advance, answered once | `result_plan.py`; for the research ledger `research/integrity/paper_question.py` |

## A day counts only if all of these hold
| # | Point | Proposed limit |
|---|---|---|
| 1 | Trading day by the frozen calendar | half days count, with their own hours |
| 2 | The loop ran | at most 1 of 26 scans missing, none interrupted |
| 3 | It was able to trade | at most 2 scans blocked for a technical reason |
| 4 | The monitor is **proven** to have run | no gap over 15 minutes from open to close |
| 5 | No critical alarm open in the session | none, planned drills included |
| 6 | Every record shows the registered system | exact match; **a change starts both counts again**, also at night and also if it was changed back |
| 7 | No permanent stop: a loss of 10 percent from the highest value, or a fill or a rise that cannot be explained | none, not even in one scan or at night; **both counts start again**, and no day counts until the operator has ended the stop with his signature |
| 8 | The daily loss limit was not reached **at any moment** of the day, by the loop's own trades or by the whole account | none. Equal to the limit is "reached". **A later recovery changes nothing.** No proof of the day's loss: the day does not count |

**What a day at the daily loss limit does (owner's [decision of 2 January 2027](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8312965838)):** it does not qualify, and the row of unattended days begins again at zero. The qualifying days before it stay. *Example: 8 qualifying days, then such a day: 8 in total, 0 in a row.*

| Event | Total of 20 | Row of 10 |
|---|---|---|
| a day that does not qualify, also because of the daily loss limit | stays | begins again |
| permanent stop (point 7), or a change of the running system (point 6) | **begins again** | **begins again** |

- **Normal results are not faults:** no good candidate, a trade already open, the daily cap, a price that moved away, an M14 limit that was reached (not its drawdown limit: that is point 7).
- **Technical:** no authorisation, no data, delayed quotes, no broker, an open review, and every reason the rule does not know.
- **What cannot be read is UNKNOWN** and does not count. **Profit or loss plays no part.**
- **Targets:** 20 qualifying days **in total** (not in a row), among them **10 unattended days in a row**, and **at least 5 completed trades** in that time.
  A row of 10 that was once complete stays complete, unless point 6 or 7 ends everything. The report shows the row of now and the longest one.
  *Why the trades:* a loop that never finds a candidate would pass every other point without proving anything.

## The calendar
- 251 trading days in 2027, 10 closures, one half day (26 November). Sources: the exchange's own page and press release; two independent libraries give the same days.
- **Two sources must agree, every time:** the frozen file and the exchange's holiday rules, calculated in the program. If they differ on one day, **nothing is judged and nothing can be registered**, whatever the scans of that day say.
  The rules were compared with an independent library for 2022 to 2045: the only difference is 9 January 2025, a day of mourning that follows no rule.
- **In addition,** a scan that got past the exchange's clock on a holiday stops everything, because then the rules have changed. Every reason that the loop can only give after that clock counts, not only normal ones.
- **An unscheduled closure cannot be declared.** Version 2 allowed it with a source and our own clock. Our clock is no independent proof, so the exception is gone. Such a day does not count and **ends a row of unattended days**; the 20 days only take one day longer.
- The calendar's digest is part of the registration. By it, day 10 can be 1 February and day 20 can be 16 February.

## What "unattended" means
A day is unattended if nobody had to touch the system from the previous close to this close. A touched day still counts for the 20, but it breaks the row of 10.

| Allowed by hand | Trace |
|---|---|
| The daily paper authorisation, **at least 5 minutes before the open** | the authorisation's own record |
| One gateway login between two trading weeks | the gateway service was started |
| Being logged in outside the session | |

| Breaks the row of 10 | Trace |
|---|---|
| Anybody logged in to the server during the session, even only to look | SSH log and open sessions (number and times only, no names or addresses) |
| Authorising during the session | the authorisation's own record |
| Starting the gateway by hand at any other time | service start that systemd did not make itself. A restart by itself is fine |
| Restarting the server, a timer, or renewing an allow-file | boot number, start time, file time |
| Using a kill switch | its file and the policy |

*Why even looking counts:* a login cannot be told apart from an action. Status can be read without a login, in the daily summary after the session.

## The question about profit
**Would the average result per trade be above zero with the costs of a normal order?** It is asked once and is separate from the day counts.

| | Fixed in advance |
|---|---|
| Sample | the first **200 trades entered**, in order of entry. *Not the first 200 closed: that would prefer quick exits.* All trades count, also from days that did not qualify |
| Unit | R: result divided by the amount risked |
| Test | one-sided, 95%. Only "above zero" would ever lead to a next step |
| Dependence | trades of the same week move together, so weeks are the independent units; the larger of two error estimates is used. At least 12 weeks |
| Overlap | the loop holds one trade at a time. If that changed, it would be a new system and a new sample |
| No provable result | counts as **-1.5 R**. More than 5% of them: no answer |
| Peeking | until all 200 are settled, only the number is shown. The answer is written once |

**Costs: an important finding.** The loop always buys **one share**. IBKR's fixed price has a minimum of 1 dollar per order, limited to 1% of the value. For one share of 100 dollars that is
2% for buying and selling. If the stop is 4% away, fees alone cost **half of the amount risked** (0.5 R per trade); a good strategy would look like a bad one.
The question therefore uses the fee of a normal order of **5,000 dollars** plus **0.05% slippage** per order, because paper fills are kinder than real ones.

**These costs are a model. No order of that size is ever placed.** The report always shows both, separately:

| | Modelled | Observed |
|---|---|---|
| What | fee and slippage of a $5,000 order | fees really charged for one share; entry price against the price at the decision |
| Decides the question | yes | no |
| If something is missing | | "unknown", never zero, with the number of trades |

- The answer is called **"above zero (modelled costs)"** or **"not shown"**, never "profitable".
- **Not measured at all:** fills and market impact at 5,000 dollars.
- It is no reason by itself to promote anything or to trade a larger size. A change of size or costs is a new registration.

**How reliable is the answer?** Simulated with wins of 1.5 R, losses of 1 R and 4,000 repetitions:

| True average per trade, after costs | "yes" if weeks are independent | "yes" if whole weeks move together |
|---|---|---|
| 0 R (nothing there) | 3% | 5% |
| 0.1 R | 23% | 21% |
| 0.2 R | 64% | 51% |
| 0.3 R | 94% | 81% |

So "not shown" does **not** prove that the strategy is worthless. And **200 trades take months**: 20 days give roughly 7 to 60. Day 20 proves that the system **works**, not that it **earns**.

## Decisions needed by 15 January
| # | Decision | Recommendation |
|---|---|---|
| 1 | The limits in the first table | as proposed |
| 2 | Being logged in during the session breaks the row of 10 | yes |
| 3 | Does a day with a planned drill count? | no |
| 4 | The profit question: 200 trades, **modelled** costs of 5,000 dollars and 0.05%, -1.5 R | as proposed, observed costs always shown next to it |
| 5 | **Which symbols** | see below |
| 6 | **Minimum score** | see below: 60 is probably too high |
| 7 | At least 5 completed trades within the 20 days | yes |

**Which symbols.** Today the loop takes the first 150 of 536 in alphabetical order: A to E only. That is arbitrary.
1. **Preferred: all 536**, if a supervised session before 19 January shows that the server can do it: every scan of one full session at most **7 minutes** (half of the limit), and no data error.
   This only changes one number in the service file (`--focus-size 536`).
2. **Otherwise a fixed random sample of 150:** the symbols with the smallest `sha256("M21-paper-2027|" + symbol)`. Anybody can recompute it (list digest `48a2402a45c19ada…`, source list `4bd0a73ec825d8b7…`).
   This needs a small change of the loop, which is **not written**, because changes of the symbol selection are not authorised.

**Minimum score.** The default is 60, but a clean test signal ranks only about **33** (D-P-2). With 60 the loop might never trade. Proposed way to choose, fixed now:
1. In the supervised sessions before 19 January, note the rank of every candidate that passes all quality checks.
2. Take the **highest multiple of 5** at which at least **2 different symbols per session** pass, on average.
3. **Do not look at how these candidates would have performed.** The value controls how often the loop trades; it is not tuned for profit.

If no value gives 2 per session, the start moves until the cause is understood. A later change starts the counts again.

## How it is registered
1. Decisions 1 to 7 are made and the final commit is installed.
2. `day_rule.py register --start 2027-01-19` freezes rule, calendar, profit plan and the system that the monitor service recorded last. It refuses if the evidence has a gap, for example if
   the login log shows no login of the last 30 days and therefore proves nothing.
3. The operator posts the digest on GitHub **before the first session**. From then on the daily summary shows the count.

## Limits
- **The records do not protect against somebody with full control of the server** who rewrites all of them. The daily summary prints the end of the chain; posting it sometimes makes a later change visible.
- An order placed by hand in the broker's own app leaves no trace here. The monitor's comparison with the broker's orders covers part of it.
- A gateway start by hand that is followed by an automatic one within 5 minutes looks automatic.
- Packages are compared by their own file lists, not byte by byte.
- `research/integrity` accepts a registration as proven only with an independently checked time stamp. That authority does not exist yet; without it the ledger never says "passed".
- **Tested offline and on a real systemd 255 in an isolated copy, not on the server and not on a real paper day.**

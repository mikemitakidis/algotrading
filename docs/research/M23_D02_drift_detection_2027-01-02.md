# Does a strategy still do what it was approved for? Drift and decay alarms (M23 D02, B23)

**Date:** 2 January 2027. **Status:** first part, built and tested on invented data. **Shadow only: it writes a proposal for a person and can change nothing.** No number in the plan is agreed.
**Code:** `research/drift/detectors.py` (the alarms), `research/drift/watch.py` (from daily records to one proposal). Nothing in `bot`, `tools` or the dashboard imports it.

## Why not simply a test every evening
A usual test at 5 percent is made for **one** look. Asked every evening, a strategy that is exactly as good as agreed is called bad in **30 percent** of all first years and in **40 percent** within five years (simulated, from day 20 on).
Here the promise holds for the whole time: **as long as nothing is worse than agreed, the first false alarm comes on average not before about five years** (1,250 trading days), for all streams together, however often anybody looks.
The promise is proven by arithmetic, not by the simulation: it needs no normal distribution and no independent days. It needs fixed bounds for the values, and it means what it says: on **every** day the expected value is not worse than the reference.

**So the reference must be the worst level that is still acceptable, not the average of a backtest.** A bad phase of the market that pushes the results below it is a true alarm, no false one.

## What is watched
| Stream | Worse means | An alarm proposes |
|---|---|---|
| result per trade after costs, in R | lower | stop new trades, go back to the last approved strategy or to none |
| outcome minus predicted probability | different in either direction | do not use the probabilities until they are calibrated again |
| costs per trade | higher | check costs and fills before further trades |
| days that are not known | 3 of 20 | do not rely on the strategy: **BLIND** |

- **One proposal at a time.** Further alarms are added to it. It ends only with the operator's recorded decision, and then everything begins again at zero.
- **Always the more careful step.** Never a larger size, never an exchange by itself. A model trained again is a new candidate and has to pass every gate.
- **Not known is not zero and not quiet.** A missing day is an unknown day.
- **The past must not change:** every report carries a digest of all days before; the next one refuses if they differ.
- **The inputs of a model** get only a hint (`hint_level`), because their days depend on each other and the level is estimated from the reference. A hint proposes nothing.

## How long does it take? The uncomfortable part
Wins of 1.5 R, losses of 1 R, one trade a day, three streams, five years between false alarms, 4,000 repetitions. **Reference: 0 R.**

| True average from the first day on | Half of all cases found after | 90% found after | Found within 60 days | within 120 | within 250 |
|---|---|---|---|---|---|
| 0 R (nothing wrong) | | | 0% | 0% | 1% |
| -0.1 R | 658 days | 1,339 | 0% | 1% | 8% |
| -0.2 R | 287 | 522 | 0% | 7% | 40% |
| -0.3 R | 156 | 281 | 1% | 30% | 85% |
| -0.5 R | 79 | 118 | 19% | 91% | 100% |
| -0.2 R, three trades a day | 167 | 249 | 0% | 13% | 90% |

| Costs, reference 0.10 R | Half found after | 90% | | Probabilities too high by | Half found after | 90% |
|---|---|---|---|---|---|---|
| 0.15 R | 69 days | 125 | | 0.05 | 656 days | 1,250 |
| 0.20 R | 30 | 52 | | 0.10 | 251 | 447 |
| 0.30 R | 16 | 25 | | 0.20 | 85 | 133 |

**What follows:**
1. **In the 20 paper days it can find nothing about the results.** No alarm in February means nothing. It is no reason to trust a strategy.
2. Higher costs are found in weeks, worse results in months. Costs are therefore the first stream worth connecting.
3. The fast protection stays where it is: the daily loss limit and the permanent stop at 10 percent. This here is for slow decay.
4. A lower rate of false alarms is bought with more delay, and the reverse. `false_alarm_days` is a decision to be made before the first day.

## Open
- The references: they need real results (lane 2) and a decision.
- The connection to real records. They must carry the day on which a result became **final**, not the day of the purchase.
- A strategy that trades rarely is hardly watched at all. Then only the limits protect.
- Labels that arrive late make everything later by the same time.
- Not built: watching several strategies side by side (D05) and the exchange of a strategy (D01).
- Method: Shin, Ramdas and Rinaldo, "E-detectors: a nonparametric framework for sequential change detection" (2022). Not checked by an independent statistician.

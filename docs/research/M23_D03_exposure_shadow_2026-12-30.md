# The portfolio as one bet: correlation and exposure in shadow mode (M23 D03)

**Date:** 30 December 2026. **Status:** first part, built and tested on invented data. **Shadow only: it reports, it cannot stop or start a trade.** No limit here is agreed.
**Code:** `research/portfolio/exposure.py`

## Why
M14 judges each new trade alone. Ten small positions in ten chip makers pass ten times, although they are **one** bet.

## What the report says
| Question | How |
|---|---|
| How much is at stake? | all brokers and strategies together; one company at two brokers is one position |
| Where? | sector, country, currency, broker, strategy |
| What moves together? | groups by correlation, in the direction held: two long twins are one bet, long and short of twins are not |
| What does a bad day cost? | average loss on the worst 5% of the last 120 days |
| What if the past misleads? | a fall of the market by 10%, and **all positions losing at once** by three daily moves, hedges included |
| How fast can we get out? | at most 10% of the daily volume |

## Rules that make it honest
- **Unknown is UNKNOWN**, never zero: a missing price, sector, history or volume is named. A limit counts as kept only if it would also hold with the unknown part added.
- **Open orders count as filled where that hurts.** A sell order protects nothing before it is filled.
- **Nothing after the day in question is used.**

## Not yet built
- Reading real positions and orders of both brokers (the readers exist for M14; connecting them needs its own review).
- Event risk, crowding, and capital budgets per strategy (D03, D05).
- A daily shadow record during paper trading. The paper loop holds one trade at a time, so useful evidence comes only with several positions.

## Decision needed later, not before paper trading
The limits. The numbers in the code are placeholders for the shadow period. Acting on them would be a separate change of M14 with its own approval.

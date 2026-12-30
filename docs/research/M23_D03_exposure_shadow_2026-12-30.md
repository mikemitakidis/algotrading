# The portfolio as one bet: correlation and exposure in shadow mode (M23 D03)

**Date:** 30 December 2026. **Status:** first part, built and tested on invented data, **corrected after the independent review of 30 December** (gross, identity). **Shadow only: it reports, it cannot stop or start a trade.** No limit here is agreed.
**Code:** `research/portfolio/exposure.py` (the report), `research/portfolio/combine.py` (one list from several brokers and our journal), `research/portfolio/identity.py` (is it the same paper?)

## Why
M14 judges each new trade alone. Ten small positions in ten chip makers pass ten times, although they are **one** bet.

## What the report says
| Question | How |
|---|---|
| How much is at stake? | **gross:** every position in full, also long at one broker and short at the other. **net:** the direction that is left, shown separately |
| Where? | sector, country, currency, broker, strategy |
| What moves together? | groups by correlation, in the direction held: two long twins are one bet, long and short of twins are not |
| What does a bad day cost? | average loss on the worst 5% of the last 120 days |
| What if the past misleads? | a fall of the market by 10%, and **all positions losing at once** by three daily moves, hedges included |
| How fast can we get out? | at most 10% of the daily volume |

## Gross and net, and what is the same paper (corrected 30 December)
**The error:** 50% long at one broker and 50% short at another gave a gross exposure of 0. It is 100%: margin, borrowing, liquidity and two brokers that can fail.

| Question | Uses |
|---|---|
| gross, one symbol, sector, country, foreign currency, **group by size**, days to get out, "all lose at once" | gross |
| **group by direction**, beta, bad day, fall of the market | net |

**A group is counted twice, for two dangers** (added after the second review of 30 December):

| Limit | Question | Counts | Example: 50% long and 50% short of twins |
|---|---|---|---|
| `one_group` | How much money lies in papers that depend on each other? | gross, related in either direction | 100%. If the relation breaks, both sides can lose |
| `direction_group` | How large is one bet on the price? | net, only what wins and loses together as it is held | two bets of 50% |

The first is never smaller than the second. Before, `one_group` was measured by net, although it was described as a limit on size.

- Every breakdown (broker, strategy, currency, sector, country) now adds up to gross.
- An order can reduce a position only at its own broker. At eToro an order never reduces: it opens a second position.
- **The same ticker is no proof of the same paper.** Positions are set against each other only with a proven identity: ISIN and exchange, from a hand-checked list with the broker's own number, ticker and currency, not older than 30 days.
- Without the proof a position counts in full, is never netted, and **no limit can be called kept**.
- Two brokers whose prices for one paper differ by more than 5%, or that name different currencies, make the result UNKNOWN.

**Consequence today:** the IBKR reader does not deliver the broker's number (the eToro reader does), and the checked list does not exist. With real data the answer would be UNKNOWN. That is intended.

## Rules that make it honest
- **Unknown is UNKNOWN**, never zero: a missing price, sector, history or volume is named. A limit counts as kept only if it would also hold with the unknown part added.
- **Open orders count as filled where that hurts.** A sell order protects nothing before it is filled.
- **Nothing after the day in question is used.**

## Several brokers and our own journal
The broker knows **what** is held, our journal knows **why**. The broker's amounts count; the journal only names the strategy.
- What the journal does not know is shown as "not from our journal", for example a trade made by hand.
- **If the two contradict each other, the position is UNKNOWN.** The broker's amount still counts.
- Stop and target of one position count once, because only one of them can fill.
- A broker that could not be read is UNKNOWN as a whole, never "no positions".

## Not yet built
- **The brokers' own numbers (IBKR conId is missing in its reader, eToro instrumentID exists) and the checked list of papers.** Our journal knows only tickers, so the strategy is still matched by ticker within one broker.
- Calling the existing read-only readers and storing a daily record. The code takes their form of data but calls nothing. **Never tested with a real answer of a broker.**
- Event risk, crowding, and capital budgets per strategy (D03, D05).
- A daily shadow record during paper trading. The paper loop holds one trade at a time, so useful evidence comes only with several positions.

## Decision needed later, not before paper trading
The limits. The numbers in the code are placeholders for the shadow period. Acting on them would be a separate change of M14 with its own approval.

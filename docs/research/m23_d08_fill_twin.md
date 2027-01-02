# D08, part 1: paper fills beside the assumed costs (2 January 2027)

**State: written and tested with invented prices. No real trade has been looked at. It reports; it changes no cost model, no limit, no order.**

## Why now
The order loop looked at the market price right before sending and then **forgot it**. Its journal keeps only the price of the signal, which is older. So after 20 paper days nobody could have said whether a fill was worse than assumed, or whether the price had simply moved meanwhile. **That cannot be made up for afterwards.** Since this change each run that sends an order also keeps `quote_at_send`: price, bid, ask and time, in `loop_cycles.details_json`. No new table and no new column. Nothing decides with it; without a bid or ask the order goes as before.

## What is compared
Basis points per share, positive = worse for us. Each leg by itself; there is no total, because a good leg would hide a bad one.

| | Measured against | Assumed (`CostModel`) |
|---|---|---|
| purchase | middle of bid and ask at sending | 5 (half the spread 2, slippage 3) |
| take-profit | limit of the order | 0 |
| stop-loss | trigger of the order | 5 |
| drift | price of the signal. **Not a cost of the broker** | – |
| fees | reported by IBKR | 0.005 USD per share |

**Verdict** for a leg: `WORSE_THAN_ASSUMED` or `NOT_WORSE_THAN_ASSUMED` only if the whole 95 percent interval is on one side; otherwise `UNDECIDED`. With fewer than 30 trades or 10 days: `TOO_FEW`. The interval draws whole days, because trades of one day are not independent.

## What it cannot say
- IBKR fills paper orders from the quote: no queue, no effect on the market.
- The loop buys **one share**. Nothing here supports the 5,000 USD order of the profit question (#49), a capacity, or a funded account. **Costs actually paid and the modelled costs of a 5,000 USD order stay apart.**
- **The 20 days will very likely end with `TOO_FEW`**: with one trade at a time 30 purchases are possible, 30 stop-losses are not to be expected.
- Exits by time have no price of their own yet, so they are counted and not judged. Shorts do not occur.

## Not done
Forecast of each fill from the stock's own liquidity (`research/economics/model.py`), exits by time, a real account, capacity.

# M14 subtracts short positions from the capital in use (found 30 December 2026)

**Status:** proposal. **M14 is not changed.** Both ways to correct it lead through protected files, so the operator has to approve it.

## The defect, on `main` today
IBKR reports the value of a short position below zero. M14 adds these values up as they come.

| Positions in the paper account | Capital in use today | Correct |
|---|---|---|
| 1,000 long and 3,000 short | **minus 2,000** | 4,000 |
| 4,000 short, limit 5,000, new order of 1,500 | **allowed** | refused, 5,500 |

A short makes the room for new orders larger instead of smaller. The limits for capital, for all positions together and per symbol use this number. The number of positions, the daily loss and the size of one order are not affected.

## Guard until it is corrected: no short position when the gateway is accepted
`docs/runbooks/paper/paper_short_check.py` reads the paper account once and says one of three things:

| Result | Exit | Paper gateway |
|---|---|---|
| NO SHORT POSITION, proven | 0 | may be accepted |
| SHORT POSITION FOUND | 3 | **not accepted** |
| UNKNOWN: anything that could not be proven | 2 | **not accepted** |

- It uses the existing reader (read-only, paper port, paper mode) and **looks at the raw rows of both lists itself**. The reader leaves out a row that it cannot understand; a broken row with a short would pass there.
- Both lists must agree contract by contract. The gateway must name exactly one account, a paper account, and all rows must belong to it. This is asked separately, because an empty account shows no rows.
- It prints counts only: no account number, no symbol, no quantity.
- **It has never run.** It connects to the gateway, so it needs its own approval, after the approved start.
- It proves one moment and says nothing about working orders. Repeat it before the first supervised trade and before 19 January.

## Does it concern 19 January?
**Not as planned.** The paper loop holds one trade at a time and opens no shorts (`allow_short` is off). It would matter if the paper account already held a short (that is what the check above is for), or if shorts were switched on. **It must be corrected before shorts, before several positions at once, and before C01 is connected.**

## The proposal
`proposed_change.patch.txt`, seven lines in each of two adapters (`ingest_ibkr_exposure.py`, protected, and `ingest_etoro_exposure.py`):
- the size is taken without its sign;
- a **long** position worth less than zero is a contradiction: the whole reading is UNKNOWN, and M14 then refuses.

It can only make M14 stricter. `test_m14_short_exposure.py` applies the patch to a copy and shows every case before and after, through the real reader, ingestion and M14 engine.

## What approval would mean
1. Apply the patch and record the exact change in `_protected_baselines.py`.
2. Remove the test class `Today`.
3. Full test run, review, merge with the next group. **Not before the choice of the combined branch (#50) is settled**, because the tested candidate would change.

## Seen at the same time, not covered
The eToro adapter prefers the invested amount over units times price. With leverage above 1 that is less than the real size. Our own orders use leverage 1; positions opened by hand could differ. Needs a separate look before any eToro step.

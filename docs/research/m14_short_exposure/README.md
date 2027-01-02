# M14 subtracts short positions from the capital in use (found 30 December 2026)

**Status:** proposal. **M14 is not changed.** Both ways to correct it lead through protected files, so the operator has to approve it.

## The defect, on `main` today
IBKR reports the value of a short position below zero. M14 adds these values up as they come.

| Positions in the paper account | Capital in use today | Correct |
|---|---|---|
| 1,000 long and 3,000 short | **minus 2,000** | 4,000 |
| 4,000 short, limit 5,000, new order of 1,500 | **allowed** | refused, 5,500 |

A short makes the room for new orders larger instead of smaller. The limits for capital, for all positions together and per symbol use this number. The number of positions, the daily loss and the size of one order are not affected.

## Guard until it is corrected: no short position and no working order when the gateway is accepted
`docs/runbooks/paper/paper_short_check.py` has four results:

| Result | Exit | Paper gateway |
|---|---|---|
| NO SHORT POSITION AND NO WORKING ORDER, proven | 0 | may be accepted, within 10 minutes and only if nobody trades in the account until then |
| SHORT POSITION FOUND | 3 | **not accepted** |
| WORKING ORDERS FOUND, to buy or to sell | 4 | **not accepted** |
| UNKNOWN: anything that could not be proven, or no approval | 2 | **not accepted** |

**It has never run.** The operator's key was entered on 2 January 2027 (fingerprint `SHA256:+m6WyHk9LbaFkdvNMBhDdGfbtLDRCUTTDwBnXfsTBms`, confirmed by him). A run still needs its own text, signed by him.

**What it reads** (read-only, paper port, paper mode)
- Working orders of all programs and people, positions, orders again, positions again. A position or an order that comes or goes meanwhile stops the acceptance.
- The raw rows of both position lists. The existing reader leaves out a row that it cannot understand; a broken row with a short would pass there.
- The accounts of the gateway. It must name exactly one, a paper account: an empty account shows no rows and would otherwise prove nothing.
- What systemd says about the bot and the paper loop: both must be off, before and after.
- It prints counts only: no account number, no symbol, no quantity.

**Approval (corrected 31 December).** Until then the address of any GitHub comment was enough, even of one that does not exist. It is no approval, for a second reason too: **the operator and both assistants write under the same GitHub account**, so not even the author of a real comment proves anything. Now the operator signs a short text with a key that only he has (`operator_approval.py`). It names the step, the checksums of both files and a time window of at most 48 hours, and it is good for one run.

| Once, before the first use | For each run |
|---|---|
| The operator makes the key on his own computer, with a passphrase: `ssh-keygen -t ed25519 -f algo_operator` | He gets the text as a file, reads it and signs it: `ssh-keygen -Y sign -f algo_operator -n algo-trader-approval approval.txt` |
| The public half (`algo_operator.pub`) is entered as `OPERATOR_KEY` in a reviewed change | The text and `approval.txt.sig` go to the server; the program checks them by itself |

**What stays open**
- It proves one moment. Repeat it, with a new approval, before the first supervised trade and before 19 January.
- Whoever can change files on the server can change the check. The launcher must pin the checksums, as for B and C0; it is not written yet.
- Whether the gateway shows working orders to a read-only connection must be measured (acceptance test B6a). If it does not, the result is UNKNOWN, never "none".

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

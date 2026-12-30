# M14 for the scanner's own order path, part 1 (M22 C01)

**Date:** 30 December 2026. **Status:** built and tested offline. **Corrected after the independent review of 30 December: one permission, one order.** **Not connected, default off.** `main.py` and all brokers are unchanged.
**It may not be merged before day 20 of the paper period and the review of its evidence.** Design: `docs/M22_C01_risk_authority_parity_design.md`, revision 3.

## Why
The paper loop asks M14 before every order. The older scanner path in `main.py` never does. As long as that is so, no real-money step is possible.

## What exists now
| Part of the design | File in `bot/scanner_risk/` |
|---|---|
| One final decision: **existing checks AND M14** (IP-1) | `gate.py` |
| Proven open market, fresh two-sided quote, maximum spread (IP-3, P-4) | `gate.py` |
| Authority kept in the database: decisions can only lower it, only the operator raises it (P-3, IP-4) | `governor_store.py` |
| Check on the broker's side: one permission lets exactly one order pass, once (IP-7) | `permits.py`, `claim` |

| Mode | Effect |
|---|---|
| off (default) | nothing changes, M14 is not asked, nothing is written |
| shadow | M14 is asked and recorded; the old verdict stays, whatever happens |
| enforce | both must agree. M14 can only add a refusal |
| anything else, for example a typing error | **every order is refused** |

## One permission, one order (corrected 30 December)
**The error:** the check compared symbol, side and amount only. Two orders that looked the same could both pass with one decision within 30 seconds. A decision of a shadow run would have counted too.

**Now:**
- With every "allow", the gate stores the **one** order it is for: its own reference, broker scope, contract number, symbol, side, whole shares, entry, stop and target as sent, kind of protection, strategy version.
- The broker's side must **claim** the permission with the order it is about to send. One difference refuses.
- The claim is one locked database transaction. The database itself allows one claim per decision and one per reference.
- **The same order may ask again**, but hears that it is not the first. It may already be at the broker, so the caller must look there and must not simply send again.
- A policy that was changed since, or a lowered authority, ends the permission. So does an age above 30 seconds.
- A shadow run gives no permission. Any error refuses. Rows cannot be changed or deleted.

**To know:**
- M14's own record names symbol, side, amount and leverage, but not stop and target. Those are bound only by our permission row. Adding them to M14's record would change the engine and is not proposed here.
- A claim says "may be sent once", not "was sent". An order that was claimed and never sent needs a new reference and a new decision.
- The contract number (IBKR conId) must be known before the decision. The scanner does not look it up yet.

## Decisions worth a look in the review
- **The amount checked is the amount ordered.** The IBKR adapter rounds to whole shares and orders at least one, so 0.4 shares become a whole one. The design used the unrounded size, which would have been too small. A missing size is refused.
- **Real money cannot be switched on** in this version: nobody, also not the operator, can raise `ibkr_live` or `etoro_real` above "signals only", and a row written past this code is ignored.
- A shadow run does not lower the authority, otherwise watching would change the result.
- Only the exact class `PaperBroker` is exempt. The test follows everything it can import: no broker client and no network.

## Still to do for C01
1. **Connect it in `main.py`** (one place, between the existing checks and the gateway check). Protected file, needs its own approval.
2. Quotes for the scanner path. Today there is no source; without one, "enforce" refuses everything.
3. Comparison of both sets of rules over many cases (T-C), and `claim` inside the brokers, right before sending, with the search for the reference when it is not the first.
   - Our own reference must be written on all legs of the bracket. Today the scanner's adapter writes none.
   - To be proven there: two different orders in quick succession, each with its own decision. The second decision must already count the first order.
4. Closed bars and data truth for the scanner (P-4, IP-5), the repair of the old checks that pass on errors (C-3), the reduce-only exit (P-5).
5. The paper loop and the eToro command line still use their own fixed authority. They change only after the paper period.

## Limits
- Tested with the real M14 engine and audit tables on a temporary database, never with a real broker or real quotes.

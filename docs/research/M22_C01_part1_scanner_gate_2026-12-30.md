# M14 for the scanner's own order path, part 1 (M22 C01)

**Date:** 30 December 2026. **Status:** built and tested offline. **Not connected, default off.** `main.py` and all brokers are unchanged.
**It may not be merged before day 20 of the paper period and the review of its evidence.** Design: `docs/M22_C01_risk_authority_parity_design.md`, revision 3.

## Why
The paper loop asks M14 before every order. The older scanner path in `main.py` never does. As long as that is so, no real-money step is possible.

## What exists now
| Part of the design | File in `bot/scanner_risk/` |
|---|---|
| One final decision: **existing checks AND M14** (IP-1) | `gate.py` |
| Proven open market, fresh two-sided quote, maximum spread (IP-3, P-4) | `gate.py` |
| Authority kept in the database: decisions can only lower it, only the operator raises it (P-3, IP-4) | `governor_store.py` |
| Check on the broker's side: is there a fresh permission for exactly this order? (IP-7) | `gate.py`, `approved` |

| Mode | Effect |
|---|---|
| off (default) | nothing changes, M14 is not asked, nothing is written |
| shadow | M14 is asked and recorded; the old verdict stays, whatever happens |
| enforce | both must agree. M14 can only add a refusal |
| anything else, for example a typing error | **every order is refused** |

## Decisions worth a look in the review
- **The amount checked is the amount ordered.** The IBKR adapter rounds to whole shares and orders at least one, so 0.4 shares become a whole one. The design used the unrounded size, which would have been too small. A missing size is refused.
- **Real money cannot be switched on** in this version: nobody, also not the operator, can raise `ibkr_live` or `etoro_real` above "signals only", and a row written past this code is ignored.
- A shadow run does not lower the authority, otherwise watching would change the result.
- Only the exact class `PaperBroker` is exempt. The test follows everything it can import: no broker client and no network.

## Still to do for C01
1. **Connect it in `main.py`** (one place, between the existing checks and the gateway check). Protected file, needs its own approval.
2. Quotes for the scanner path. Today there is no source; without one, "enforce" refuses everything.
3. Comparison of both sets of rules over many cases (T-C), and `approved` inside the brokers.
4. Closed bars and data truth for the scanner (P-4, IP-5), the repair of the old checks that pass on errors (C-3), the reduce-only exit (P-5).
5. The paper loop and the eToro command line still use their own fixed authority. They change only after the paper period.

## Limits
- A permission is not consumed: within 30 seconds the same order could be confirmed twice. The check in the broker must close that when it is connected.
- Tested with the real M14 engine and audit tables on a temporary database, never with a real broker or real quotes.

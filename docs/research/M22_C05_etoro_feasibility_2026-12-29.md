# C05: is automated trading on eToro feasible?

**Date:** 29 December 2026. **Type:** desk research and a reading of our own code. No eToro account, key or endpoint was used.
**Sources:** eToro's public pages, listed at the end. Some were read from copies dated 6 November 2026, so check them again before building anything.

## Answer
**Technically yes. With our present code, no.**

| Question | Finding | Confidence |
|---|---|---|
| Is there an official way to trade by program? | Yes: a public API for demo and real accounts. eToro describes personal bots as a use | high |
| Is personal automated trading allowed? | Yes, for managing your **own** account. Not for other people, and not to resell data | high; read the terms yourself before relying on this |
| Is there a test environment? | Yes, a demo account behind the same kind of endpoints | high |
| Does our eToro code still work? | **No. Do not enable it.** See below | high |
| Is your own account allowed to do it? | **Unknown.** eToro may limit access by country and user, and names no country list in the terms | only your account can show this |
| Is a public track record possible? | Copy-trading endpoints exist. Rules for a public strategy were not checked | open |

## Our present eToro code must stay disabled
It was written against version 1 of the API.

1. **The order endpoint it uses is gone or going.** `bot/etoro/live_broker.py` sends orders to `/api/v1/trading/execution/market-open-orders/by-amount`. eToro deprecated
   that family on 31 May 2026. On 18 August 2026 it announced the withdrawal of the v1 endpoints for placing and cancelling orders. The entry does not list each path.
2. **The status numbers no longer match, and that is dangerous.** If the code were simply pointed at version 2, it would misread the most important answers:

   | Status | Our code reads | eToro v2 means |
   |---|---|---|
   | 1 | **filled** | received, not executed yet |
   | 3 | **rejected** | **filled** |
   | 4 | still working | rejected |
   | 5, 6, 7, 8, 9, 10, 11, 12 | unknown, stops | partly filled, cancelled, expired, waiting and others |

   A filled order would be recorded as rejected. The bot could then hold a position it does not know about, or buy again.
3. **Nothing is exposed today:** the LIVE and eToro lanes are off, `ETORO_LIVE_ENABLED` is not set, and PR #45 adds a check that keeps it so.

## What version 2 offers, and what it means for us
| Need | Version 2 | Consequence |
|---|---|---|
| One order, never two | every request carries its own id; if the answer is lost, the order can be looked up by that id | fits our rule "write first, then send, then look up". Whether a repeated id is refused is not stated |
| Order accepted is not order filled | the answer to an order only confirms receipt; the result must be fetched | fits our UNKNOWN handling |
| Protective stop and target | can be sent with the order and changed later | attached to the position, not separate orders as on IBKR. The leg checks do not apply |
| Real shares, not CFDs | a setting chooses between the real asset and a CFD | **must be fixed to real shares**, with leverage 1, and checked for each stock first |
| Selling short | supported, with a mandatory stop | out of scope |
| Closing | its own endpoint, by position and number of units | separate path to build and test |
| Speed | 20 trading requests a minute | enough for a few trades a day |
| Costs | an endpoint that estimates the cost of a trade | use it for net results |

## Terms that affect the project
- **eToro data must not be used to train models,** and building separate databases from it is not allowed. Our learning pipeline must not read eToro prices or results
  before this has been clarified with eToro. This is the most important restriction for this project.
- The programme is a **beta**: features may change or end, liability is capped, and losses from automation are the user's own.
- A program that trades by itself must have its own order limits and pauses after errors. Ours has. A manual stop and records are also expected.
- A leaked key must be reported to eToro within 24 hours.

*This is a reading by an engineer, not legal advice.*

## Recommendation
1. **Keep eToro LIVE disabled** and treat the present adapter as retired. Do not repair it piece by piece.
2. **Do not let eToro delay IBKR paper trading.** It is not needed for 19 January or for the 20 qualifying days.
3. **C06 (29 January) should build a new version 2 adapter for the demo account only,** on fixtures: real shares, leverage 1, look-up by request id, unknown status = stop.
4. **Then, with your approval,** a demo key and a supervised demo test. Real money stays behind C01 and every M22 gate.

## What only you can answer
1. Does **Settings → Trading → API Key Management** appear in your verified eToro account?
2. In which country is the account registered, and which eToro company holds it?
3. Do you want a public, copyable track record? It changes which rules apply.

## Not verified
Real behaviour of any endpoint; whether a repeated request id creates a second order; behaviour outside market hours; stop-loss execution; access from your country;
currency conversion costs; tax records.

## Sources
- [Builders terms of use, 17 February 2026](https://www.etoro.com/wp-content/uploads/2026/03/Master_eToro_Builders_Economy_Terms_17-Feb-2026-clean_R.pdf): permitted use (I 1.2), responsibility (I 3.2),
  limits for automation (II 2.5), model training and databases (V 1.7 to 1.9), suspension (V 6)
- [API changelog](https://api-portal.etoro.com/changelog.md): 31 May, 27 July, 18 August and 23 August 2026
- [Create an order, v2](https://api-portal.etoro.com/api-reference/trading--demo/create-an-order.md) and
  [order look-up with the status list](https://api-portal.etoro.com/api-reference/trading--demo/get-order-information-and-position-details.md)
- [Rate limits](https://api-portal.etoro.com/getting-started/rate-limits.md), [personal use](https://builders.etoro.com/use-cases/personal-use.md), [index of endpoints](https://api-portal.etoro.com/llms.txt)
- Our code: `bot/etoro/live_broker.py`, `bot/etoro/response_parser.py`, `docs/M13_5_D_open_unknowns.md` (its "confirmed" status mapping, §8.3, applies to version 1 only)

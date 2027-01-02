# From stored prices to the first result: the joining step (A17, B01, A15)

**Date:** 2 January 2027. **Status:** built and tested on an invented market. **No real price was used, nothing was downloaded, no download is authorised.**
**Code:** `research/study/prepare.py`. Nothing in `bot`, `tools` or the dashboard imports it.

## Why now
Download client, conversion of splits, membership, readiness report and walk-forward driver were each tested by themselves. **Nobody had ever put them one behind the other.** With real data due in the middle of January, the gaps would have shown then.

**The test:** an invented market is turned into what the provider would send: unadjusted prices in pages, lists of splits, dividends and mergers. Then the whole way: download client, store, conversion, judgement, driver. The result must be **the same in every number** (to seven digits) as the driver's result on the market itself. It is.

## What the joining step found
| Gap | Before | Now |
|---|---|---|
| **Spin-offs** | a company with one was refused as a whole. Large old companies have them often, so the study would have run on a selection made by later events | the history is **cut** on that day: two papers. An open position ends with the last close before. Only what was announced before is used |
| **Two forms of the same event** | `dataqa` writes a 4-for-1 split as 0.25, the cost model as 4.0. Nothing translated between them | translated, and tested with the price that was really paid |
| **No list of actions counts as "none, proven"** | the driver (`walkforward.reprice`, on main) takes a missing list for a complete and empty one | `study` refuses if one paper has no list. **Finding FS-1**, corrected in a pull request of its own |
| **The last test forgets who was in the index** | the driver gives the membership to every fold, but not to the one-shot test on the sealed history. In a test with an empty index from the seal on it still made 84 trades and said PASS | **Finding FS-2**, corrected in the same pull request. `study` refuses real data with a driver that lacks it |
| **How much is missing?** | no single number | days on which a company was a member and which are missing or refused, as a share of all. Above the limit the study is **NOT READY** |
| **How did companies end?** | not recorded | merger or unknown. For the unknown ones the last loss is not in the prices, so a result would look too good |

## Decisions for later, not for now
- `max_lost` is **2 percent**: a proposal. It must be fixed before real data are seen.
- What to assume for companies that ended without a merger (for example a further loss of 30 percent as a second calculation).

## Limits
- The form of the provider's lists comes from its documentation, not from a real answer.
- A ticker that two companies used at different times needs the company list of the pilot; it is not solved here.
- Daily bars only. 1h and 4h are converted in #51 and not joined yet.
- Time: about 0.7 seconds per company and 280 days here, longer with more years. For 1,000 companies over ten years this must be measured and probably made faster.
- **"PASS" on real data would still prove nothing** without the canary battery for exactly this setting and the forward test.

# A50: corrections after the line-by-line reading of #50 (31 December 2026)

Findings, proof on the old code and the independent confirmation: `docs/audit/README.md` on the handoff branch and
[the review of 31 December](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8262339884).
Base: #50 at `2b8b31a8b149c218b66dfc43532894518d70de72`. Nothing here has run on the server.

## A. Corrected in the paper loop (these files are not protected)

Version 2, after the [review of `024f8af`](https://github.com/mikemitakidis/algotrading/pull/56#pullrequestreview-6579680756) (R56-1 to R56-8). **Two of its points were plain errors of mine:** I had written that trading stays stopped from a loss of 10 percent until the operator decides. It did not: it went on after a recovery. And I had counted such a day as a good day.

| Finding | At `024f8af` | Now |
|---|---|---|
| **R56-1** permanent stop | 100,000, 60,000, 90,100: trading again | From 10 percent below the highest value the loop **stops for good**. The stop is written in the same transaction as the reading, on every run, not only when a trade is due. It is also calculated again from all readings, so a crash cannot lose it. Recovery, deposit, restart or a new day end nothing. **Only the operator's signature does** (`permanent_stop.py`). A rise of more than 5 percent between two readings stops too: it is a deposit or a reset and would hide a later loss |
| **R56-1** new journal | highest value forgotten, trading at once | no trade before the operator has **signed a starting point**: for this journal, account, currency and value. The loop checks the signature again before every entry |
| **R56-3** gateway zone | not set counted as UTC | not set or unknown: no look is complete **and nothing is sent**, because after a crash nobody could say what became of the order |
| **R56-6** highest cost | market order; a fill could cost more than M14 had allowed | the entry is a **limit order**. One number everywhere: asked of M14, written in the journal, sent to the broker. A fill above it stops the loop for good. No short entries at all: a limit price does not bound them |
| **R56-7** limits | any name could store any number | the operator **signs the five numbers**, for this database and the policy exactly as stored. The loop trades only with these or lower ones. Fixed ceilings: capital 50,000, one trade 5,000, daily loss 3,000, positions 10, global 50,000. **The block `ibkr` is shared: the numbers are the limits of paper and of live.** The tool and the signed text say so |
| **R56-8** qualifying day | a day with a drawdown stop counted | it does not, not even with one stopped scan. Good operational evidence, but both counts start again from zero. The same for M14's own drawdown answer. Also a critical alarm `permanent_stop`, at any hour |

Unchanged from version 1: every limit must be set (A50-1); market, kill switch, D0, D1 and quote are asked again after the slow reading and once more right before the order (A50-3); no look is complete across midnight in UTC, New York or the gateway's zone (A50-4).

### New steps for the operator, in this order
1. His key, whose public half enters `bot/operator_approval.py` by a reviewed change. **Until then everything refuses.**
2. The five limits: `set_limits.py ... --text`, sign on his own computer, `--approval ... --write`. Then `check_limits.py`.
3. `IBKR_GATEWAY_TZ` in `.env`, after it has been measured (B6a).
4. The loop runs once without trading, so that a reading exists. Then the starting point: `permanent_stop.py --text`, sign, `--approval ... --write`.

### What this costs
- A limit order that the market runs away from stays open until the close. After 30 minutes the loop asks for a review (`NEEDS_REVIEW`). It does not cancel it itself.
- A deposit, a withdrawal or a reset of the paper account needs a signature.
- Four signatures at most before the first trade, one after every stop.

### Open
- **M14's own drawdown gate still does not work. The review says that 19 January needs it: the loop's stop alone is not enough.** See "M14's drawdown gate" below.
- **A journal replaced by an older copy of itself** has forgotten a later stop. A restored journal needs the operator's look before the loop runs again.
- Whoever can change the program on the server can change these checks too. The day evidence (#49) shows such a change; it does not prevent it.
- 5 percent for the rise and the five ceilings are proposals. Whether a day on which the **daily loss** limit was reached should count is open; today it does.
- The limit order at IBKR has not been tried. It belongs to the first supervised trade.
- Which midnight the gateway follows is to be measured on the paper gateway (B6a). Between the last look and the arrival at the exchange some seconds remain; the limit price now bounds what they can cost.
- #54 and #55 carry their own copy of the signature check. When they are merged they should use `bot/operator_approval.py`.

### M14's drawdown gate: what a repair needs (next proposal, not built yet)
Read on 1 January in the real files. All four are protected.

| File | Today | Needed |
|---|---|---|
| `bot/risk_authority/ibkr_paper_reader.py` | reads the account values only to see that they arrived | hand on `NetLiquidation` of exactly the paper account in its base currency, from the **same** read-only session |
| `tools/ingest_exposure_state.py` | builds the adapter without `account_reader` | pass it, for `ibkr_paper` only |
| `bot/risk_authority/ingest_exposure.py` | peak per day; **an unknown drawdown is stored as 0** | carry the peak over from earlier days; store unknown as unknown |
| `bot/risk_authority/engine.py` | 0 passes | for `ibkr_paper`: no known equity or no known peak is `drawdown_unknown` and blocks |

- **A lasting peak needs a way to end it.** Otherwise M14 would block for ever after a loss of 10 percent. Proposal: the same signature of the operator as for the loop, one text for both, kept in M14's database as well.
- It reads the paper account only. The LIVE account is neither read nor needed.
- **Question for the review before it is built:** is this the right scope? The alternative is to accept the loop's signed stop for the paper account until day 20, because only the loop trades there, and to repair M14 before anything else uses it.

## B. Proposals for protected files, not applied

`test_m21_a50_protected_proposals.py` applies them to copies and shows each case before and after.

### `engine.patch.txt` (`bot/risk_authority/engine.py`), rewritten for R56-2
**One new gate, `limits_set`, before every new trade, paper and live, at every broker:** capital, one trade, daily loss and positions of the trade's own broker and the global capital must be finite numbers above 0. Otherwise `limit_not_set`.
- A daily loss limit of 0 now blocks **also while the loss is still 0**. In version 1 the first trade of a day passed.
- A 0 at IBKR is no longer hidden by a number at eToro.
- **Closing a position is never blocked by it.** Version 1 turned the limits themselves into 0 and would have blocked closing as well. That part is gone; the limits work as before.
- It affects eToro too: as long as its limits are 0, M14 allows no new eToro trade. The dashboard has always said so.
- When it is applied, the fixed number of gates in `test_m14_e_engine.py` changes from 25 to 26.

### `dashboard.patch.txt` (`dashboard/app.py`)
- **A50-5:** only four settings can be written into `.env`, all of Telegram, each in its exact form. Everything is checked before anything is written.
- **A50-6:** the button is gone. The route changes nothing and names the tool.
- **R56-4, saving "Broker Allocation":** reading, checking and writing are **one transaction** on the stored text itself.
  - A damaged policy is refused, not replaced by the defaults.
  - The page sends back which stored text it was loaded from. If that has changed: refused, reload.
  - **Exception, for safety:** a kill switch that such an old page switches ON is switched on, nothing else.
  - The lanes and the end of the authorisation can only be sent as they are stored.
- **R56-5, everything that reaches the page as HTML:** 173 more places are escaped. A test reads all scripts of the page and accepts only the pieces of HTML that the page builds itself, each named. A second one runs the **whole real page** with hostile answers from every address and reads the result with an HTML parser. It found two places that the first version of the scan had missed.
- **A50-9:** a refused or failed stop reads "NOT confirmed as stopped" with the reason.
- **Not changed:** an error of the Telegram connection can contain the bot's token and is shown to the signed-in operator. The page shows an unknown drawdown as 0.00% and "Risk Status: OK" when there is no snapshot at all. The library for the charts is loaded from another server without a checksum. The server's own kill switch (`/api/kill-switch/activate`) has no button.

**Until these are approved and merged:** do not use the password button, the Telegram settings or the sentiment test. Do not rely on the page "Broker Allocation" or on the word "Done." after Stop: check the status.

## To apply a proposal later
Approval of the owner for the exact patch, `git apply`, new entry in `_protected_baselines.py` and the checksum in `test_m17_backtesting.py`, for the engine also the number of gates in `test_m14_e_engine.py`, removal of the `Today` test, full run.

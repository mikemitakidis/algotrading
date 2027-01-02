# A50: corrections after the line-by-line reading of #50 (31 December 2026)

Findings, proof on the old code and the independent confirmation: `docs/audit/README.md` on the handoff branch and
[the review of 31 December](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8262339884).
Base: #50 at `2b8b31a8b149c218b66dfc43532894518d70de72`. Nothing here has run on the server.

**State of 2 January 2027, after the [second review at `20d83d8`](https://github.com/mikemitakidis/algotrading/pull/56#pullrequestreview-6587312652).** Section 0 is new; where it differs from a later section, section 0 holds.

## 0. Corrections after the second review
Every line has a test that failed at `20d83d8`: `test_m21_second_review.py` (class `TheFindings`) and `test_m21_m14_drawdown_proposal.py`.

| Point | At `20d83d8` | Now |
|---|---|---|
| **Waiting purchase after the stop** | stayed at the broker and could still be filled | **withdrawn** in the run that sees the stop. Written down before the broker is asked. What became of it is read, never guessed. Bought completely in the meantime: a normal trade with both exits. Nothing bought: ended. **A part bought: sold at once**, because IBKR cancels the exits together with the entry. Uncertain: asked again on every run, after 30 minutes `NEEDS_REVIEW` and a critical alarm |
| **Same, kill switch on** | - | nothing bought: withdrawn all the same, it only reduces risk. A part bought: it is **not** withdrawn, because its sale is forbidden then; it keeps its exits and the operator is called |
| **Restored or older journal** | traded again | **does not trade.** `backup.py restore` writes a permanent stop into what it restores. And the last known state is kept outside the journal (`stop_witness.py`): an older copy, a new empty one or a lost record is found in the next run and becomes a permanent stop, with the highest value that was known. Only the operator's signature ends it. The starting point can then not be below that value |
| **Monitor** | asked the last scan; nothing to read was "OK" | asks the record that the loop itself obeys, signatures included. Missing, unreadable or old readings: `UNKNOWN`. New check `m14_permanent_stop` for M14's own record |
| **Warning that became critical** | counted from the warning | counts from the moment it became critical |
| **Days during a stop** | only the day of the stop failed | **no day counts until the operator's signature has ended the stop**, whatever the scans look like. M14's own stop counts as well |
| **Result and sample** | trades closed after a stop counted, also if bought before it | the count of 5 trades takes only trades **bought after** the last restart of the counts. Nothing is taken out of the history: the profit question keeps every trade since the first day |
| **Daily loss limit** | reached exactly: allowed. The day counted | **inclusive**: a loss equal to the limit blocks new trades (`engine.patch.txt`). The day does not qualify and ends the row of unattended days. Judged from the closed trades too, not only from the scans. **Open, the operator decides before day 1:** does it also set the count of 20 back to zero? Proposed: no |
| **Value of the account** | not checked whose and how old | another account, or a time more than 5 minutes off: no reading, no trade |
| **Dashboard** | no snapshot: "Risk Status: OK"; unknown drawdown: 0.00% | unknown is called unknown, also kill switch, loss streak, daily loss, exposure and portfolio value; a snapshot older than a day is not shown as the present state (`dashboard.patch.txt`) |
| **M14's own drawdown protection** | did not work | proposal `m14_drawdown.patch.txt`, see "M14's drawdown protection" |

**Found while testing this, older than #56:** a purchase filled in two steps was read only from its last step. Its closing then looked larger than the purchase, and late fees were never settled. With one share it cannot happen; corrected all the same.

**A50-12, found while reading `lock.py`, older than #56:** two starters that both find a leftover lock could both hold it, and a leftover lock whose process number meanwhile belongs to another program blocked the loop for good. Corrected.

**Who checks what.** A limit of 0 is refused by M14 itself, for everybody who asks. Whether the limits carry the operator's **signature** is checked by the paper loop only, before it asks M14. Nothing else trades unattended; if that ever changes, this check has to move into M14 first. The whole way (signature, page, M14, loop, closing) is tested with all proposals together: `InsideTheWholeWay`.

**An unexplained rise of more than 5 percent is not proof of a deposit.** It stops trading because it needs reconciliation: money from outside would hide a later loss.

**Not provable offline, to be measured with the first supervised paper order:** what the gateway does with the exits when a partly filled entry is cancelled (both possibilities are tested); that a cancellation from the loop's own client number is accepted; which field says how much of a completed order was filled.

**What the witness cannot see:** the whole server put back to an earlier day, journal and witness together. Runbook: after that the operator stops the loop by hand first.

## A. Corrected in the paper loop (these files are not protected)

Version 2, after the [review of `024f8af`](https://github.com/mikemitakidis/algotrading/pull/56#pullrequestreview-6579680756) (R56-1 to R56-8). **Two of its points were plain errors of mine:** I had written that trading stays stopped from a loss of 10 percent until the operator decides. It did not: it went on after a recovery. And I had counted such a day as a good day.

| Finding | At `024f8af` | Now |
|---|---|---|
| **R56-1** permanent stop | 100,000, 60,000, 90,100: trading again | From 10 percent below the highest value the loop **stops for good**. The stop is written in the same transaction as the reading, on every run, not only when a trade is due. It is also calculated again from all readings, so a crash cannot lose it. Recovery, deposit, restart or a new day end nothing. **Only the operator's signature does** (`permanent_stop.py`). A rise of more than 5 percent between two readings stops too: it needs reconciliation |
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
- A limit order that the market runs away from stays open until the close. After 30 minutes the loop asks for a review (`NEEDS_REVIEW`). It cancels it itself only after a permanent stop.
- A deposit, a withdrawal or a reset of the paper account needs a signature.
- Four signatures at most before the first trade, one after every stop.

### Open
- Whoever can change the program on the server can change these checks too. The day evidence (#49) shows such a change; it does not prevent it.
- 5 percent for the rise and the five ceilings are proposals.
- The limit order at IBKR has not been tried. It belongs to the first supervised trade.
- Which midnight the gateway follows is to be measured on the paper gateway (B6a). Between the last look and the arrival at the exchange some seconds remain; the limit price now bounds what they can cost.
- #54 and #55 carry their own copy of the signature check. When they are merged they should use `bot/operator_approval.py`.

## B. Proposals for protected files, not applied

`test_m21_a50_protected_proposals.py` applies them to copies and shows each case before and after.

### `engine.patch.txt` (`bot/risk_authority/engine.py`), rewritten for R56-2
**One new gate, `limits_set`, before every new trade, paper and live, at every broker:** capital, one trade, daily loss and positions of the trade's own broker and the global capital must be finite numbers above 0. Otherwise `limit_not_set`.
- A daily loss limit of 0 now blocks **also while the loss is still 0**. In version 1 the first trade of a day passed.
- A 0 at IBKR is no longer hidden by a number at eToro.
- **Closing a position is never blocked by it.** Version 1 turned the limits themselves into 0 and would have blocked closing as well. That part is gone; the limits work as before.
- **The daily loss limits are inclusive** (second review): a loss equal to the limit blocks. They block only new trades, never a closing.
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

### M14's drawdown protection: `m14_drawdown.patch.txt`, paper account only
To be applied **after** `engine.patch.txt`. Required before paper trading starts. Tests: `test_m21_m14_drawdown_proposal.py`, through the real ingestion command, the real database code and the real engine, on a copy.

| File | Change |
|---|---|
| `bot/risk_authority/ibkr_paper_reader.py` | hands on `NetLiquidation` of exactly the paper account, in its own currency, from the **same** read-only session as the positions. Two values, another account in the session, no number: unknown |
| `tools/ingest_exposure_state.py` | uses it for `ibkr_paper`. `ibkr_live` stays unwired |
| `bot/risk_authority/exposure_reading.py`, `ingest_ibkr_exposure.py` | carry that value with account, currency and time; never converted |
| `bot/risk_authority/paper_drawdown.py` (**new**) | M14's own record in `signals.db`: starting point, highest value and stop, **lasting across days**. The same code as the loop's stop, other tables, other number, other steps to sign, its own witness |
| `bot/risk_authority/ingest_exposure.py` | writes reading and stop in the transaction of the day's row |
| `bot/risk_authority/snapshot.py` | asks that record anew for every decision. Unknown is `None`, no longer 0 |
| `bot/risk_authority/engine.py` | `ibkr_paper`: stopped is `drawdown_throttle_hit`; not known or older than 120 seconds is the new `drawdown_unknown`. Both block. **Closing is never blocked by it** |
| `bot/risk_authority/dashboard_read.py` | says `known`, `stopped` or `unknown` with the reason |

- **No migration of old data is needed:** three new tables, made by the first reading; no column changes. The old column `drawdown_from_peak` must hold a number (`NOT NULL`); the engine no longer reads it for the paper account.
- **Two signatures, not one.** Loop and M14 each stop and are ended for themselves. One text names one database, its number and the event before, so a signature can never end the other stop: `permanent_stop.py --m14`.
- If M14 sees the stop first, the loop takes it over as its own, with the withdrawal of waiting purchases.
- The environment can make M14's 10 percent smaller, never larger.
- **The LIVE account is never read.** Live and eToro still have **no** working drawdown protection; it must be built before either trades.
- Before the signature M14 answers `drawdown_unknown`. That is intended.

## To apply a proposal later
Order: `engine`, `m14_drawdown`, `dashboard`. The other tests already fit both versions.

Approval of the owner for the exact patch, `git apply`, new entry in `_protected_baselines.py` and the checksum in `test_m17_backtesting.py`, for the engine also the number of gates in `test_m14_e_engine.py`, removal of the `Today` test, full run.

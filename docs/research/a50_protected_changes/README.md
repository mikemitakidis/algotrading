# A50: corrections after the line-by-line reading of #50 (31 December 2026)

Findings, proof on the old code and the independent confirmation: `docs/audit/README.md` on the handoff branch and
[the review of 31 December](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8262339884).
Base: #50 at `2b8b31a8b149c218b66dfc43532894518d70de72`. Nothing here has run on the server.

## A. Corrected in the paper loop (these files are not protected)

| Finding | Before | Now |
|---|---|---|
| **A50-1** limit of 0 | counted as "no limit"; 0 is the default | `risk_gate.py` does not even ask M14 unless capital, single trade, daily loss and positions of `ibkr` and the global capital are finite numbers above 0. `tools/paper_loop/check_limits.py` shows them, read-only. **`tools/paper_loop/set_limits.py` stores them** (see A50-8): only these five numbers, not while trading is authorised, shows first, writes only with `--write`, keeps old and new values |
| **A50-2** drawdown | M14 gets no equity of the paper account and sees 0 for ever | the loop compares the account's equity with the highest value its own journal has seen. From 10 percent below: no new entry. Another currency or an unreadable history: no new entry. The number can only be made smaller |
| **A50-3** end of the session | market checked, then up to 210 s of reading, then the order | after the reading: market, kill switch, D0, D1 and quote again. Right before the order leaves, when connection and contract stand: kill switch, policy and market once more. M14 is asked for the highest amount that the allowed price movement can cost |
| **A50-4** midnight | a look within 12 hours counted as complete | never complete across a midnight in UTC, in New York or in `IBKR_GATEWAY_TZ`. An order from before midnight that is not seen goes to the operator (`NEEDS_REVIEW`), never to "not submitted" |

**What this costs**
- Without stored limits the loop trades nothing. They must be set and checked before the first supervised trade.
- A withdrawal, or a reset of the paper account, of 10 percent or more stops new entries until the operator starts a new journal.
- A crash shortly before the end of the day ends in a review by the operator the next morning.
- M14 is asked for 2 percent more than the price of the moment, so the cap on one trade acts 2 percent earlier.
- One entry asks the market clock five times.
- **For the day rule (#49):** a day on which the loop's own drawdown limit stops new entries counts as a normal day, like M14's drawdown limit. Everything else that is new counts as technical. This is a proposal and belongs to the decisions about #49.

**Open**
- **M14's own drawdown gate still does not work.** `tools/ingest_exposure_state.py` passes no reader for the account's equity (known as R2-3). **New:** M14 also keeps the peak per day only (`ingest_exposure.py`, `_read_existing_row`): even with a reader it would forget the peak at every midnight in UTC. Protected files; its own proposal. Until then only the loop's own limit protects, and only the loop.
- Which midnight the gateway follows is to be measured on the paper gateway (B6a).
- Between the last look and the arrival at the exchange some seconds remain.

## B. Proposals for protected files, not applied

`test_m21_a50_protected_proposals.py` applies them to copies and shows each case before and after.

### `engine.patch.txt` (`bot/risk_authority/engine.py`)
A limit that is 0, missing or no number allows nothing. The dashboard has always told the operator exactly this ("no broker can place a trade until at least one positive cap is configured"). It affects every broker, also eToro.
**Precisely:** today not everything is unlimited. Fixed numbers remain that nobody chose: 1,000 USD per trade, 10 positions, 3,000 USD daily loss, 50,000 USD in all.
A daily loss limit of 0 means "no loss allowed", so the first trade of a day is still possible.
Not changed: the cap for one trade is the smallest positive one of both brokers. A 0 at IBKR is therefore hidden by a number at eToro. The paper loop refuses that case itself.

### `dashboard.patch.txt` (`dashboard/app.py`)
- **A50-5:** only four settings can be written into `.env`, all of Telegram, each in its exact form. Everything is checked before anything is written.
- **A50-6:** the button is gone. The route changes nothing and names the tool.
- **A50-7:** every value of the sentiment answer is shown as text. The same for fetch errors, stop reasons, risk rejections, gateway events and the errors when saving the policy.
- **A50-8 (new): the page "Broker Allocation" could store nothing.** Since the D0 lanes exist, the server demands them, and the page does not send them. Every save was refused with a message: limits **and the kill switches of that page**. Now what the page does not send stays as it is stored. **No other tool could set the limits either**, hence `set_limits.py`.
- **A50-9 (new): Start, Stop and Restart always said "Done."**, whatever the server answered. A refused or failed stop now reads "NOT confirmed as stopped" with the reason.
- **Not changed:** other places show values of the bot itself (symbols, numbers, versions) without protection. An error of the Telegram connection can contain the bot's token and is shown to the signed-in operator. The page shows an unknown drawdown as 0.00% and "Risk Status: OK" when there is no snapshot at all. The library for the charts is loaded from another server without a checksum. The server's own kill switch (`/api/kill-switch/activate`) has no button.

**Until these are approved and merged:** do not use the password button, the Telegram settings or the sentiment test. Do not rely on the page "Broker Allocation" or on the word "Done." after Stop: check the status.

## To apply a proposal later
Approval of the owner for the exact patch, `git apply`, new entry in `_protected_baselines.py` and the checksum in `test_m17_backtesting.py`, removal of the `Today` test, full run.

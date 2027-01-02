# IBKR PAPER gateway acceptance tests (real gateway, phases P0–P3)

**Status:** required before automated IBKR PAPER trading is activated. Each phase is a separate, operator-approved step on the VPS (see `docs/reviews/M21_IBKR_Paper_Operations_Plan_2026-11-07.md`). Nothing here is run by tests, CI, `deploy.sh` or the bot.

## Why this exists
`test_m21_paper_e2e_ibkr_paper.py` (PR #41) runs the real loop, gates, readers, writers, M14, journal and monitor against a **simulated** IBKR gateway. That is evidence about **our code's behaviour under modelled gateway answers**, not about the gateway itself. It cannot establish anything in the "Proves" column below. Those facts are established only by the tests on this page, against the real IBKR PAPER Gateway on the VPS. Passing the offline suite does not replace any of them (review: Issue #3 comment 6733991637, finding 5).

## Tests

| # | Phase | Method | Proves (cannot be shown offline) | Pass criterion | Offline counterpart (simulated) |
|---|---|---|---|---|---|
| A1 | P0 | `docs/runbooks/paper/paper_p0_timezone.py` (PR #34, read-only): IBC/`jts.ini` time zone, gateway process `TZ` / `-Duser.timezone`, start configuration, host. Repeat it once the gateway is running; P2 then confirms the zone through the API | The gateway's day boundary, which defines the start of `reqExecutions` "today" | Zone recorded. `IBKR_GATEWAY_TZ` is set to it only under a separate approval. The PR-b reader proves a UTC day only if that zone's day begins at or before UTC midnight; otherwise P&L stays UNKNOWN (trading blocked). | `Period` matrix in `test_m21_paper_b_pnl_source.py`; `test_gateway_zone_not_covering_the_utc_day_blocks` |
| A2 | P0 | Read-only: listening ports, IBC trading mode | Paper-only gateway. LIVE ports 4001 and 7496 are closed. | 4002 listening; 4001 and 7496 not listening; IBC mode paper | `test_gateway_in_live_mode`, `Isolation` tests |
| B1 | P2 | Read-only API session (client id 16, `readonly=True`), no orders | Account ids visible to the paper session | `managedAccounts` = the paper account only; no live account | `test_live_account_visible_blocks_without_reading_it` |
| B2 | P2 | Same session on a day with no paper trades | The `reqPnL` realised figure, base currency and `ExchangeRate` rows exist and behave as modelled | The PR-b reader returns a verified zero-trade day. Base currency and USD rate recorded. | `ZeroDayAndCoverage`, `CrossCheck` |
| B3 | P2 | Read-only session (client id 15) | The M15.5 exposure reader works against the real portfolio snapshot | Exposure known; the LIVE account is not read | `HappyPath` exposure refresh |
| B4 | P2 | Read-only | Client ids 15, 16 and 18 are free; no clash with other sessions | Both readers connect and disconnect cleanly | — |
| B5 | P2 | Read-only | Market-data policy for the loop's quote checks (real-time or delayed) | Recorded; the loop's quote freshness check passes or blocks as designed | `D23LiveQuote` (loop tests) |
| B6a | P2 | Read-only: `venv/bin/python3 -I -B tools/monitoring/broker_orders_reader.py` (client id 17, `readonly=True`) with no working orders. **Needs no journal** | The reader connects, `reqAllOpenOrders` completes on a read-only session, only the paper account is visible | `BROKER READER: OK, 0 working order record(s)`; no order created or changed | `Reader`, `test_the_real_ib_insync_request` |
| B6b | P2/P3 | First `tools/paper_loop/loop_journal_setup.py create` (**its own approval**: it creates an empty database), then `check`, then `run_checks.py --broker-orders` | The full comparison of the broker with the loop journal works on the real host. `permanent_stop` is UNKNOWN here: no reading of the account exists yet. It becomes OK only after the first run of the loop and the operator's signed starting point | Before `create`: UNKNOWN/CRITICAL is the correct result. After it: `JOURNAL READY` with zero rows, and `duplicate_orders_broker` = OK with 0 working orders | `JournalBeforeB6` |
| C1 | P3 | One supervised paper round trip (approved separately) | IBKR's accounting: closing `realizedPNL` includes both legs' commissions, and `reqPnL` `realizedPnL` equals their sum | Agreement within $1 (USD base); commission reports present; figures recorded | `ToleranceBound`, `test_after_the_fill_…` |
| C2 | P3 | Observe `reqPnL` across the gateway's day boundary | `reqPnL` reset time | Reset time recorded; no execution falls between it and UTC midnight during regular hours | `test_reset_basis_mismatch_is_unknown` |
| C3 | P3 | Gateway restart after C1 (approved separately) | Whether `reqExecutions` re-lists the day after a restart | Either the reader still proves the day, or it fails closed (`execution_disappeared_or_corrected`). Whichever happens is recorded; a fail-closed result keeps trading blocked for the rest of that day. | `test_gateway_restart_that_loses_the_day_blocks`, `RestartPersistence` |
| C4 | P3 | Loop restart with a working paper order (approved separately) | No duplicate order at the real broker | One parent order (`orderRef` `M21L:`) | `Duplication` |
| C5 | P3 | Throughout | The LIVE account is untouched | No LIVE port, session, read or order at any point; the LIVE holding is unchanged | `LiveIsolation` |
| C7 | P3 | The same run while the C1 bracket is working, and again after it closes (approved separately) | Real `permId`, side, type, quantity, filled quantity and `orderRef` of each leg are what the check expects; no order is left behind | OK while the bracket works (no false alarm); OK with 0 working orders after the close | `LegAwareCheck`, `WithTheRealLoop` |
| C8 | P3 | Two or more loop cycles in an open session | The loop saves the state of the bars it really used | `data_freshness` evaluated (OK or ALARM), not UNKNOWN; a stopped loop turns it UNKNOWN within 32 minutes | `DataStates`, `LoopSavesItsData` |
| C6 | P4 | Services installed disabled, then enabled under approval | Alarms fire on the real host | Heartbeat, gateway-down and risk-data-block alarms observed | `test_m21_paper_d_services.py` |

## Monitoring sources (built offline 29 Dec 2026; not verified on the real gateway)
Both gaps are closed in code. **Both must pass B6a, B6b, C7 and C8 before P4** (unattended operation).

- **Broker-side duplicate orders.** The monitor reads the paper account's working orders over its own read-only
  connection (port 4002, client id 17) and compares them with the loop journal **leg by leg**: the three orders of one
  bracket share one `orderRef`, so equal references are normal and two orders for the same leg are not. It also alarms on
  a working order of a finished trade, and on any order the journal does not know. Anything incomplete is UNKNOWN.
  The journal says which leg an order should be; the broker's own permanent id, side, type and quantity must agree. Two
  different records under one permanent id are an alarm whatever their order. An amended price is not a fault. An exit
  smaller than the trade is accepted only when the other exit's filled quantity explains the whole difference.
- **To observe in C7 (not provable offline):** whether IBKR sends the filled quantity with `reqAllOpenOrders`, and what it
  does to the two exit orders when the entry is only partly filled and then cancelled. Until that is seen, a smaller exit
  in that case is reported UNKNOWN/CRITICAL, not healthy.
- **Data freshness.** The loop saves the state of every bar each scan used in its own journal. The monitor judges the
  newest record: missing, older than two cycles, or malformed is UNKNOWN.
- **Expected and not a fault:** the loop does not scan while it is at its trade or daily entry limit, so data freshness
  turns UNKNOWN (a warning, not critical) about half an hour later. A manual order in the paper account raises the critical
  alarm, so keep that account free of manual orders during the unattended run.

## P4: both guards, and proof that the monitor runs (review of PR #42, finding D)
The loop and the monitor each have their **own** allow-file. systemd skips a service whose file is missing **without an
error**, so an enabled timer proves nothing. `install_paper_units.sh` refuses to run while either file exists. Order, each
step under the P4 approval:

1. Install the units. Timers stay disabled and both files stay absent.
2. **Monitor first.** `touch /var/lib/algo-trader/ALLOW_PAPER_MONITOR`, then
   `systemctl enable --now algo-paper-monitor.timer`.
3. **Prove it executed.** After the next five-minute mark, and again five minutes later:
   ```bash
   systemctl show algo-paper-monitor.service -p ConditionResult,ExecMainStartTimestamp,ExecMainStatus,Result
   grep -c "run done" /opt/algo-trader/logs/monitoring.log
   ```
   Pass: `ConditionResult=yes`; the start time is new both times; `ExecMainStatus` is 0 or 1 (2 means the run failed);
   the count goes up by one each time. `ConditionResult=no` means that the allow-file is missing.
4. Only then the loop: the day's D0 authorisation, `touch /var/lib/algo-trader/ALLOW_PAPER_LOOP`, and
   `systemctl enable --now algo-paper-loop.timer`. Check `algo-paper-loop.service` the same way after its first slot.
5. **To stop:** disable both timers, stop both services, remove **both** files (`install_paper_units.sh --uninstall` does all of
   it). To stop trading but keep watching, remove only `ALLOW_PAPER_LOOP` and disable only the loop timer.

## Daily operation: backups, disk, logs, summary (A14)
Offline evidence: `test_m21_paper_g_operations.py`. On the VPS each line needs its own approval; none touches a broker.

| Id | Phase | Step | Pass |
|---|---|---|---|
| O1 | before the journal is created | `venv/bin/python3 -I -B tools/operations/backup.py create`, then `drill` | `BACKUP OK … verified`; `RESTORE DRILL OK` with the expected number of databases. **The bot's data is not changed** |
| O2 | P3 | `install -m 0644 infra/logrotate/algo-paper /etc/logrotate.d/algo-paper`, then `logrotate -d /etc/logrotate.d/algo-paper` (a dry run) | no error; the seven logs are listed |
| O3 | P4 | the daily service, installed with the other units and enabled **after** the monitor: `systemctl enable --now algo-paper-daily.timer` | next day: a new backup, `logs/daily/<date>.txt`, and `backup_age` and `backup_complete` OK in the monitor |

- **Schedule:** 22:20 UTC every day. **Kept:** the newest 14 backups and the last one of each of 8 weeks.
- **The monitor now also reports** `disk_space` (warning under 5 GiB, critical under 2) `backup_age` (warning after 26 hours, critical after 50) and
  `backup_complete`. Until the first backup exists both are UNKNOWN, so O1 must pass before P4.
- **Not covered:** `.env` and the IBC settings are never backed up. The backups lie on the same server, so they do not help if the server is lost.
  A copy elsewhere needs its own decision.
- **Putting a backup back:** stop the loop, the monitor and the dashboard; `backup.py restore --to <new folder>`; move the present database aside; copy the
  restored one in; run `loop_journal_setup.py check`. The program itself never writes into `data/`. **The restored files do not trade:** they carry a
  permanent stop. Then: (1) `permanent_stop.py` must say `STOPPED: … restored_from_backup`; if not, do not start the loop. (2) Compare the broker's own
  statement with the journal: every trade, every working order, the account's value, since the time of the backup. (3) Start the loop once: it reads the account
  and, if the state kept outside the journal is newer, adds `journal_not_the_latest` with the highest value known then. (4) Sign the end of the stop; the same with
  `--m14` for `signals.db`. Keep the output of each step. If both are stopped, sign M14's first. **Before the signature nothing is enabled: loop, monitor timer and authorisation stay off.**
  **If the whole server was put back to an earlier day,** the program cannot see it. Loop and timers stay off. Take the newest file of
  `permanent_stop.py --checkpoint` from the operator's own computer and ask `--compare <file>`, for `paper_lifecycles.db` and, with `--m14`, for `signals.db`.
  `NOT THE LATEST`: repeat with `--write`, which writes the stop, then steps (2) to (4). `AT LEAST AS NEW` proves only that nothing from before that file is missing:
  compare with the broker all the same. No such file: restore the newest backup with the tool (this writes the stop).
- **Checkpoints:** after every signature, after every trading week and before every maintenance of the server:
  `permanent_stop.py --checkpoint <new file>`, the same with `--m14`. The operator copies both files to his own computer. They hold checksums, times and the
  highest value, no account number. They do not belong on GitHub.
- **Sound is not complete.** Every finished backup is read back and sound. It is a complete recovery set only if nothing is lost against the earlier ones: a
  database that is gone or empty, a table that is gone, or fewer records in the trade journal. (The loop makes a new, empty journal by itself.)
- **An incomplete backup** is kept, and the daily run (exit 1), the monitor (`backup_complete` ALARM, critical), `verify` and `drill` (exit 3) report it every day
  until the data is back or the operator confirms the loss (`create --accept-missing <name>`). `backup_age` counts complete backups only. No old backup is
  removed meanwhile, and `restore` without `--name` refuses to choose.
- A bot killed in the middle of a write also gives a failed backup until its next start has repaired the file.
- **"Clean day" in the summary is information only.** The preregistered evidence rule decides which days count.

## Recording results
Post each phase's redacted output on Issue #3, with the commit and the exact commands. Never post account ids, credentials or the VPS address.

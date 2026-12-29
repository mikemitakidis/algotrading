# Dependency conflict and gateway recovery: diagnostics, correction and procedure

**Date:** 29 December 2026. **Builds on:** PR #34 (`76179fa`), whose approved files are unchanged.
**Nothing here has been run on the VPS.** Three separate approvals are requested, in this order:

| # | What | Changes the VPS? | Needed by |
|---|---|---|---|
| **A** | Read-only diagnostic: dependency evidence and gateway evidence | No. It writes its own output to `/root/algo-trader-evidence` (mode 0700) | now |
| **B** | Remove `pandas-ta`, only if A says so | Yes: one unused Python package | before A-2.2 (6 Jan) |
| **C** | Controlled start of the paper gateway | Yes: one service | Thu 7 Jan; the date is lost after Fri 8 Jan |

A does **not** repeat the 29 December bundle.

## 1. The dependency conflict
**What is established offline:**
- `pandas-ta` 0.4.71b0 is the newest release on PyPI. Its metadata requires `pandas>=2.3.2`, **`numpy>=2.2.6`**, `numba==0.61.2` and
  `tqdm>=4.67.1`.
- So the VPS should have **two** conflicts. The precheck printed only the last line of `pip check`, which hid the NumPy one. A
  virtualenv built with the pinned versions plus this package gives exactly those two lines.
- No file mentions the package in the deployed commit `015d2ce`, in `main` (`963bb89`) or in PR #42, and it has never been in
  `requirements.txt`. Someone installed it by hand.
- **Upgrading to satisfy it is not an option:** it would replace the tested pandas 2.2.3 and NumPy 1.26.4.
- Removing only `pandas-ta` clears both conflicts. `numba`, `llvmlite` and `tqdm` stay: they conflict with nothing.

**What only the VPS can show** (`docs/runbooks/a2/a2_dependency_check.py`): the complete `pip check`; an independent calculation of every
conflict; what installed the package and what needs it; mentions in application files, other installed packages, `/opt`, home folders,
systemd and cron; whether a running process has loaded it; and whether an exact rollback is possible. It ends with one line:
`REMOVAL SUPPORTED BY THIS EVIDENCE: yes` or `NO`.

## 2. The correction (approval B)
`docs/runbooks/a2/a2_remove_pandas_ta.sh apply`
1. Refuses unless Gate A-0 holds, the installed version is exactly 0.4.71b0, and the diagnostic, run again at that moment, says yes.
2. Archives the package's exact files, with checksums, in `/root/algo-trader-deps/<time>/`.
3. Runs `pip uninstall` for that one package. Nothing is installed or downloaded.
4. Proves the result: only that package left the list; every other file in the virtualenv has the same hash and mode; `pip check` is
   clean; pandas, NumPy and the bot's libraries import as `nobody`; the dashboard process was not touched.

**Rollback:** `a2_remove_pandas_ta.sh rollback <folder>` restores the files from the local archive, without the Internet or pip, and
proves that every file matches. Exit codes: 0 done, 2 nothing changed, 3 changed but not verified (it prints the rollback command).

## 3. Why the gateway stopped
Recorded in the November reports: a failure on 1 September at 06:48 UTC; stop and restart requests on 3 September at 06:44:53, 06:45:12
and 06:45:25; then a stop at **06:46:27 with no start**. Every unexplained restart of any service fell between 06:14 and 06:48 UTC.

**Leading hypothesis (not proven):** Ubuntu's automatic updates run in that window, and on Ubuntu 24.04 they restart the affected services
by default ([Ubuntu's explanation](https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671)). Several
packages in one run would restart the gateway several times until systemd's start limit refused the last one.
**Why it matters now:** the same thing would stop the gateway during the 10-day run.

`docs/runbooks/paper/paper_gateway_evidence.py` tests this against the journal, the package history and the unit's real limits. It also checks
two things that affect a restart:
- **Endless rejected logins.** The unit restarts itself after 30 s. If systemd's limit window is its usual 10 s, three starts never fall inside
  it, so a wrong password would be retried without end, and repeated failures can lock the IBKR account.
- **A stale login error.** `bot/gateway_health.py` searches the last 64 KB of the log for a rejected login and ignores dates. An old rejection would
  make a healthy gateway report `service_active_login_error`, and every reader would refuse it.

## 4. Controlled recovery (approval C)
**Before:** the operator signs in once with the **paper** user, on the web or in TWS, and signs out. A's result is reviewed.
**Then:** `docs/runbooks/paper/paper_p2_gateway.sh check` (read-only), and with the approval `… start`:
- It refuses unless the bot is off, the kill switch is on, the paper loop is not armed, the IBC settings say paper and port 4002, `.env` has no LIVE
  setting and no LIVE port is open.
- It sets the old log aside (moved, not deleted), starts the service **once** and watches it for up to five minutes.
- It **stops the gateway again** at the first rejected login, restart, LIVE port or timeout, and proves that it stopped.
- It makes no API connection and places no order. Undo: `… stop`.

**One configuration change to approve with C, if A confirms that updates can restart the gateway.** Security updates continue; only the
automatic restart of these services stops:
```bash
echo '$nrconf{override_rc}{qr(^(ibgateway|algo-paper-(loop|monitor))\.service$)} = 0;' > /etc/needrestart/conf.d/90-algo-trader.conf
```
Undo: delete that file. Weekly, restart the gateway by hand outside US hours if an update asked for it.

**Acceptance in two parts, because the readers are not on the VPS yet:**

| Part | From | Evidence |
|---|---|---|
| **P2a** stability | 7 Jan | at least 2 trading days, one nightly restart, one weekend; no LIVE port; login after each restart; time zone confirmed (A1 repeated) |
| **P2b** readers | after #36–#42 are deployed (11 Jan) | B1–B5; B6a (reader alone); journal created; B6b (full comparison) |

## 5. LIVE routing isolation: decide before 19 January
**Finding.** The stored policy still lists `ibkr_live` in `routing.allowed_brokers`. **That entry alone cannot start a LIVE trade.** The scanner's LIVE
path also needs all of these: `BROKER=ibkr_live`, a time-limited LIVE lane, the family flag, `IBKR_LIVE_CONFIRMED=yes`, a LIVE account, a LIVE
port and a verified account. The paper loop has no LIVE path: it is fixed to port 4002 and the paper account.

**It should still go,** because one safeguard fails open: `bot/risk_authority/engine.py` treats a **missing or empty** list as "all
brokers allowed", while `bot/broker_allocation.py` treats it as "none". The other gates still block LIVE, but this one must not be relied on.

**Proposal:**
1. **Policy change (separate approval, before P4):** allowed brokers `paper` and `ibkr_paper` only; no LIVE or eToro route override. The daily D0
   command preserves this list and only ever adds `ibkr_paper`. **Do not save the dashboard's Broker Allocation page during the run:**
   its form fills an empty IBKR route with `ibkr_live`. With LIVE not allowed the save is refused, but ticking the LIVE box would bring it back. A save also drops that day's D0 authorisation, which stops the paper loop.
2. **Code change (lane 3, C02; protected transition):** an empty or malformed list allows nothing. Tested offline, merged by its own approval.
3. **P4 precondition:** a read-only isolation check must pass on the VPS on the day of activation.

## 6. Output capture for once-only commands
`docs/runbooks/a2/capture.sh` keeps the complete output (folder 0700, files 0600), the exit code and checksums, prints short output in full and long
output in parts below the limit that cut the 29 December result. Error text stays on the server; only its line count is shown.

## 7. Offline evidence
- `test_m21_a2_dependency_and_gateway.py`: 30 tests. The correction runs **real pip** in a throw-away virtualenv, then the rollback restores every
  file byte for byte. The gateway scripts run against fake system commands with planted secrets, none of which may appear in the output.
- **Full rehearsal with the real packages** in a clean namespace (Python 3.12.3, the pinned requirements, `pandas-ta` 0.4.71b0, the deployed
  source at `/opt/algo-trader`; only `systemctl` was faked): diagnostic `yes`; 189 files archived and removed; `pip check` clean; rollback
  identical to the start. It also refused correctly while working copies that name the package were visible.
- Mutation results and the full-suite result are in the PR.
- **Not provable offline:** the real cause of the stop, the real unit limits, the paper login, and real systemd behaviour.

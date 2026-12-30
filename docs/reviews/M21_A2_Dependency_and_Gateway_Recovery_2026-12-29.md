# Dependency conflict and gateway recovery: diagnostics, correction and procedure

**Date:** 29 December 2026, revised 30 December after ChatGPT's reviews of `4c15328` and `f4eebb8`. **Builds on:** PR #34 (`76179fa`), whose approved files are unchanged.
The reviewed diagnostic files (`a2_dependency_check.py`, `paper_gateway_evidence.py`, `capture.sh`) are also unchanged.

| Step | What | Changes the VPS? | Status |
|---|---|---|---|
| **A** | Read-only diagnostic | no | **COMPLETE**, run once on 29 December at 23:06 UTC. Not to be repeated |
| **B** | Remove `pandas-ta` | one unused Python package | revised, ready for independent verification |
| **C0** | Is the gateway program where IBC looks for it? | no, read-only | ready for review |
| **C1** | Automatic updates must not restart the gateway or the paper loop | one small configuration file | ready for review |
| **C** | Controlled start of the paper gateway | one service | **BLOCKED** until C0 is READY and C1 is in place; the start script now enforces both |

Every step needs its own approval. Target for C: Thursday 7 January; the date is lost after Friday 8 January.

## 0. What approval A showed
Evidence: dependency `3ca7e5e27dd1e4f1`, gateway `a0c2a895d5f04bfb` (hash prefixes). Exit codes 3, 3 and 3; no error output.

| Question | Answer |
|---|---|
| Conflicts | two, both from `pandas-ta`; none after its removal |
| Use of `pandas-ta` | none found in 7,582 files, and no running process has loaded it; no other package needs it |
| Exact rollback | possible: 371 files |
| 3 September | an update run from 06:44:13 to 06:46:40. The gateway was restarted at 06:44:53, 06:45:13 and 06:45:25; the fourth start, at 06:46:28, was refused: "too many starts" |
| Limit in force | 3 starts in 5 minutes. **This explains why it stayed off** |
| 1 September | the same pattern: one restart, 11 seconds after an update run began |
| Server restart, memory, `sudo` command | none seen |
| Exclusion from automatic restarts | **none**, so it can happen again |
| Gateway program 1037 | not in `~/Jts/ibgateway/1037`. **The check was too narrow:** IBC also accepts `~/Jts/1037`. A login completed on 3 September at 06:45:46, so the program worked then |

**What is not proven:** the journal does not name who asked for each stop. The timing, the limit and the missing exclusion fit automatic updates and nothing else that was seen.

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
1. Refuses unless Gate A-0 holds, the installed version is exactly 0.4.71b0, the bot's libraries import **before** the change, and the diagnostic,
   run again at that moment, says yes.
2. Archives the package's exact files and folders, with checksums, in `/root/algo-trader-deps/<time>/`.
3. **Restores the archive to a trial folder and compares it:** content, mode, owner and time. The removal starts only if they are identical.
4. Runs `pip uninstall` for that one package. Nothing is installed, upgraded or downloaded. No other package is removed.
5. Proves the result: only that package left the list; every other file and folder of the virtualenv is unchanged; `pip check` is clean; pandas, NumPy
   and the bot's libraries import as `nobody`; the dashboard process was not touched; Gate A-0 still holds.

**Rollback:** `a2_remove_pandas_ta.sh rollback <folder>` restores from the local archive, without the Internet or pip, and proves that every file and folder matches.
Exit codes: 0 done, 2 nothing changed, 3 changed but not verified, or interrupted (it prints the exact undo command).

**Corrected on 30 December:** folder times are now compared too. That showed that a rollback would have restored the folders with a new time; `tar` now
restores it (`--delay-directory-restore`), before the removal in the trial and in a rollback.

**Corrected since `b5245d0`, found in my own review:**
- A rollback would have restored the files but recreated the package's 24 folders readable by root only. Folders are now archived and compared.
- A library problem that already existed would have looked like damage from the removal. The import test now also runs first.
- An interrupted connection during the change is reported with the undo command. The saved lists are protected by checksums too.

## 3. Why the gateway stopped
Recorded in the November reports: a failure on 1 September at 06:48 UTC; stop and restart requests on 3 September at 06:44:53, 06:45:12
and 06:45:25; then a stop at **06:46:27 with no start**. Every unexplained restart of any service fell between 06:14 and 06:48 UTC.

**The diagnostic supports the automatic-updates explanation** (section 0). Ubuntu 24.04 restarts affected services by default during automatic updates
([Ubuntu's explanation](https://discourse.ubuntu.com/t/needrestart-changes-in-ubuntu-24-04-service-restarts/44671)).

**Exclusion (approval C1):** `docs/runbooks/paper/gateway_update_exclusion.sh check | apply | remove`
- It writes one file, `/etc/needrestart/conf.d/90-algo-trader.conf`. **Security updates continue.** Only the automatic restart of `ibgateway`,
  `algo-paper-loop` and `algo-paper-monitor` stops. The loop matters too: an update could otherwise kill it in the middle of an order.
- **Corrected on 30 December (review blocker 1).** ChatGPT asked for the complete configuration in the real order. Checking that showed more: `needrestart` goes
  through its rules in **random** order and takes the first match. With one other rule that asks to restart the gateway, its own code gave 30 times "keep" and
  30 times "restart" in 60 runs, while the old script said "excluded".
  - A service now counts as excluded only if **every** matching rule says so.
  - The complete configuration is loaded, with the new file in its real position among the others. The **only** difference must be this one rule.
  - An unreadable, broken or doubtful file, or another version of the program, is a refusal. After writing, the result is loaded again; if it is not as
    tested, the file is taken out and that is proven too.
- Tested with the real `needrestart` 3.6 on Ubuntu 24.04, with 14 competing configurations.
- **Consequence:** after an update the gateway keeps the old libraries until its next start. Restart it once a week, outside US hours.

**Two risks of a start:**
- **Repeated rejected logins.** With 3 starts in 5 minutes and a 30 s pause, the limit helps only if each attempt ends within about 70 seconds. The guarded start does
  not rely on it: it stops the gateway at the first rejection.
- **A stale login error.** Not present now: the log holds one completed login and no rejection. The start still sets the old log aside.

## 4. Controlled recovery (approval C)
**First, approval C0 (read-only):** `docs/runbooks/paper/paper_gateway_install_check.py` follows IBC's own rules: both accepted places, program files, the options
file for that place, Java, IBC, paper settings, log folder and display. If the program is in neither place, it searches the usual top folders. It ends with
`GATEWAY INSTALLATION: READY` or a list of what is missing. **No reinstallation is proposed before this result.**
**Corrected on 30 December (review blocker 2):** what systemd says about the service must be readable and complete, or the answer is INCOMPLETE. For a service that does
not exist, `systemctl show` returns exit 0 and an empty `User=`, which the old check took for root. It now also requires: loaded from the present file, runs as root, runs the
start script, normal file system, and a certain HOME.

**Before the start:** C0 READY; C1 in place; the manual sign-in with the PAPER user (**done on 29 December**).
**Then:** `docs/runbooks/paper/paper_p2_gateway.sh check` (read-only), and with the approval `… start`:
- It refuses unless the bot is off, the kill switch is on, the paper loop is not armed, the IBC settings say paper and port 4002, `.env` has no LIVE
  setting, no LIVE port is open, **and C0 and C1 both pass at that moment**.
- It sets the old log aside (moved, not deleted), starts the service **once** and watches it for up to five minutes.
- It **stops the gateway again** at the first rejected login, restart, LIVE port or timeout, and proves that it stopped.
- **Corrected on 30 December (review blocker 3):** all four IBKR ports must be closed before the start. Afterwards every listener on 4002 must be a process of
  `ibgateway.service` (its control group), otherwise the gateway is stopped. A failure to read the ports is never taken for "closed". A restart by somebody else is
  noticed (each start has its own number). **An open port does not prove which account is signed in;** that is check B1.
- It makes no API connection and places no order. Undo: `… stop`.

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
- `test_m21_a2_dependency_and_gateway.py`: 72 tests. The correction runs **real pip** in a throw-away virtualenv, then the rollback restores every
  file byte for byte. The gateway scripts run against fake system commands with planted secrets, none of which may appear in the output.
- **Full rehearsal with the real packages** in a clean namespace (Python 3.12.3, the pinned requirements, `pandas-ta` 0.4.71b0, the deployed
  source at `/opt/algo-trader`; only `systemctl` was faked): **371 files, the same number as on the VPS**, and 24 folders archived; `pip check` clean; after the
  rollback all 10,759 files and folders are identical in content, mode, owner and time.
- **C0, C1 and C against real systemd 255, `ss` and `needrestart` 3.6** in a throw-away copy of the system, with a stand-in for the gateway: good start; a foreign
  program on 4002 before and after the start; a LIVE port; a restart from outside; `ss` failing during the watch; a missing, foreign or changed service.
- **Second review of 30 December (`f4eebb8`).** Two further defects were reported: separators written as backslash-t in C1, and a port without a shown owner being
  overlooked in C. **Neither is in the published files** (checked byte by byte; the file hashes match): the separators were real TAB characters, which GitHub's
  interface shows as `\t`, and `\$` inside double quotes reaches `grep` as `$`. Both places were easy to misread, so they are now explicit: a named separator, no
  invisible character, and a port comparison without a pattern. With the two defects built in on purpose, the tests fail in 26 places. Hidden owners were also
  tried against real sockets on all four ports. **B and C0 are byte-identical to `f4eebb8`.**
- Mutation results and the full-suite result are in the PR.
- **Not provable offline:** where the gateway is installed and the gateway's own login with the stored credentials.

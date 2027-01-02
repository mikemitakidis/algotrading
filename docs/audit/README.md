# Audit register of all open pull requests

**State:** 2 January 2027. `main` is `963bb893c81c2482a08d78a11b1aafe98f542b51`. 24 open drafts, nothing merged. Requested by the owner on 31 December.

**Result: the audit is not complete.** The open pull requests hold 260 different file versions (a file that several of them change counts once per version).

| | All files | Code, scripts and settings (no tests, no documents) |
|---|---|---|
| **A** read completely, unchanged since | 8 | 7 |
| **B** looked at in part, unchanged since | 50 | 39 |
| **C** looked at earlier, **changed since** (or only its checksum) | 42 | 23 |
| **D** **not named in any review** | 160 | 57 |

**B is no complete reading either.** `bot/risk_authority/engine.py`, which decides about every order, is only B in its final form.

No complete test run by somebody else has passed yet: the one of 30 December failed in all 16 jobs.

A file counts as looked at only if a review **names or describes it**. Reviews that speak of "the changed files" in general may have covered more; that cannot be proven and is not counted.

## Pull requests

| PR | Head | Files | A | B | C | D | Present head reviewed? | Independent run | Author's own full run (not independent) |
|---|---|---|---|---|---|---|---|---|---|
| [#34](PR_34.md) | `76179faa4d1406c0f454a01033754efc8a5a8be6` | 20 | 1 | 1 | 5 | 13 | **no** | failed, 6 of 130 modules | 130 modules, 0 failed |
| [#36](PR_36.md) | `dc39c2e6598af141dd034b415644dd0305c5fc03` | 10 | 0 | 0 | 0 | 10 | yes, see page | failed, 6 of 136 modules | 136 modules, 0 failed |
| [#37](PR_37.md) | `2b51d66d860e8ff4824f77fda5a3df4487c4e23d` | 5 | 0 | 0 | 1 | 4 | **no** | failed, 6 of 137 modules | 137 modules, 0 failed |
| [#38](PR_38.md) | `f09543b7d2d0c32539db7e933b12799cb7f2e7cf` | 13 | 0 | 0 | 0 | 13 | **no** | failed, 6 of 138 modules | 138 modules, 0 failed |
| [#39](PR_39.md) | `b3207fdc9fadd38bcb94aa64d9751b34a23e98cb` | 12 | 0 | 0 | 2 | 10 | **no** | failed, 6 of 139 modules | 139 modules, 0 failed |
| [#40](PR_40.md) | `5f23352e7bd3fffc6747acc3b630b4f581d8b5b5` | 6 | 0 | 0 | 1 | 5 | **no** | failed, 6 of 140 modules | 140 modules, 0 failed |
| [#41](PR_41.md) | `187e787b90fda7c44203cf56943d232446c0ce3c` | 5 | 0 | 1 | 0 | 4 | yes, see page | failed, 6 of 142 modules | 142 modules, 0 failed |
| [#42](PR_42.md) | `a8a53fe3887313543e88b6654d04db3899f40c84` | 15 | 0 | 4 | 0 | 11 | yes, see page | failed, 6 of 143 modules | 143 modules, 0 failed |
| [#44](PR_44.md) | `2e4082ec62f3f5e85f0d011e1e2790bd59425128` | 11 | 3 | 3 | 2 | 3 | **no** | failed, 7 of 131 modules; older commit | 131 modules, 0 failed at `5dd7d21` |
| [#45](PR_45.md) | `08bb84408c1c81838e68e012cf9b7df8fc666eb2` | 9 | 0 | 4 | 0 | 5 | yes, see page | failed, 7 of 144 modules | 144 modules, 0 failed |
| [#46](PR_46.md) | `31ebed8b1603ef3127546afc901b88047dd73d62` | 7 | 0 | 1 | 0 | 6 | yes, see page | failed, 6 of 136 modules | 136 modules, 0 failed |
| [#47](PR_47.md) | `2e7212df1e1b3c185bd95167bf641a93bee6a661` | 16 | 0 | 5 | 0 | 11 | yes, see page | failed, 6 of 144 modules | 144 modules, 0 failed |
| [#48](PR_48.md) | `e91ba5117ad91705733f30ffbb57085b5da6bc96` | 1 | 0 | 1 | 0 | 0 | yes, see page | not in the run | none, document only |
| [#49](PR_49.md) | `6e5e3baebc46abd2df4d6e0966a466a14c059724` | 13 | 0 | 6 | 1 | 6 | yes, see page | failed, 6 of 145 modules | 145 modules, 0 failed |
| [#50](PR_50.md) | `2b8b31a8b149c218b66dfc43532894518d70de72` | 94 | 4 | 32 | 11 | 47 | yes, see page | failed, 8 of 150 modules; older commit | 150 modules, 0 failed |
| [#51](PR_51.md) | `b987e7cecf643d9f066dee3f7defdc00baeb0858` | 9 | 1 | 3 | 2 | 3 | **no** | failed, 6 of 138 modules; older commit | 138 modules, 0 failed |
| [#53](PR_53.md) | `2088bc723b062fe1b33d2ab791394db860673117` | 8 | 1 | 2 | 2 | 3 | **no** | failed, 6 of 136 modules; older commit | 136 modules, 0 failed |
| [#54](PR_54.md) | `98890069715349a9c8e1fda00fb1d8708d8932ea` | 13 | 2 | 3 | 5 | 3 | yes, see page | not in the run | 146 modules, 0 failed |
| [#55](PR_55.md) | `25184b3d0a77783457b9626d2dd0a5987a02fdca` | 8 | 0 | 3 | 0 | 5 | yes, see page | not in the run | 137 modules, 0 failed |
| [#56](PR_56.md) | `3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67` | 57 | 0 | 4 | 20 | 33 | **no** | not in the run | 157 modules, 0 failed |
| [#57](PR_57.md) | `d5534429b3ee0c35f3007b4acf260bf8f0512b69` | 6 | 0 | 0 | 0 | 6 | **no** | not in the run | 157 modules, 0 failed |
| [#58](PR_58.md) | `0823181d07c0b55f1a7a7c53d0bdb0c95e1700fc` | 3 | 0 | 0 | 0 | 3 | **no** | not in the run | 137 modules, 0 failed |
| [#59](PR_59.md) | `4888f66da7c4fad163e8089ca490237b7c0058c0` | 4 | 0 | 0 | 0 | 4 | **no** | not in the run | 131 modules, 0 failed |
| [#60](PR_60.md) | `e0ebc073620d349d988d4db5c3ed432948670198` | 7 | 0 | 0 | 0 | 7 | **no** | not in the run | 136 modules, 0 failed |

Each page lists every file with its number, the reviews, the tests that use it and the independent result. The same data for machines: `register.json`.

## Pull request #50: the 23 files that GitHub leaves out

GitHub shows 71 of 94 changes. For the other 23 it shows no text and reports **0 changed lines**; in truth they have 5692. The total at the top of the pull request is right (21,591 lines added), but the list adds up to only 15899.

All 94 files were fetched one by one and their numbers calculated again: all equal. **92 of the 94 are identical to a file in one of the smaller pull requests**, where the change can be read. The rest exist only in #50: `test_m17_backtesting.py`, `test_m18_ml.py`.

| Left out by GitHub | Lines | Read it in | Review |
|---|---|---|---|
| [test_m21_paper_g_operations.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/test_m21_paper_g_operations.py) | +808 −0 | #47 | B |
| [test_m21_paper_h_day_rule.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/test_m21_paper_h_day_rule.py) | +980 −0 | #49 | B |
| [test_m21_paper_p0_timezone.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/test_m21_paper_p0_timezone.py) | +318 −0 | #34 | D |
| [test_m21_readonly_bundle_output.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/test_m21_readonly_bundle_output.py) | +384 −0 | #34 | D |
| [test_m22_c02_paper_live_isolation.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/test_m22_c02_paper_live_isolation.py) | +456 −0 | #45 | B |
| [tools/historical_data/__init__.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/historical_data/__init__.py) | +1 −0 | #46 | D |
| [tools/historical_data/alpaca_history.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/historical_data/alpaca_history.py) | +355 −0 | #46 | B |
| [tools/ingest_risk_state.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/ingest_risk_state.py) | +47 −5 | #37 | B |
| [tools/monitoring/__init__.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/monitoring/__init__.py) | +0 −0 | #39 | D |
| [tools/monitoring/broker_orders_reader.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/monitoring/broker_orders_reader.py) | +159 −0 | #42 | B |
| [tools/monitoring/run_checks.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/monitoring/run_checks.py) | +249 −0 | #47 | C |
| [tools/operations/__init__.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/__init__.py) | +1 −0 | #47 | D |
| [tools/operations/backup.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/backup.py) | +402 −0 | #47 | B |
| [tools/operations/daily.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/daily.py) | +199 −0 | #49 | C |
| [tools/operations/day_evidence.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/day_evidence.py) | +330 −0 | #49 | B |
| [tools/operations/day_rule.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/day_rule.py) | +358 −0 | #49 | B |
| [tools/operations/market_calendar.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/market_calendar.py) | +99 −0 | #49 | B |
| [tools/operations/result_plan.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/result_plan.py) | +161 −0 | #49 | B |
| [tools/operations/us_market_calendar_2027.json](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/operations/us_market_calendar_2027.json) | +27 −0 | #49 | B |
| [tools/paper_loop/loop_journal_setup.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/paper_loop/loop_journal_setup.py) | +75 −0 | #42 | B |
| [tools/paper_loop/m21_1extra_d2_3_scheduler.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/paper_loop/m21_1extra_d2_3_scheduler.py) | +34 −8 | #42 | B |
| [tools/paper_loop/paper_live_isolation.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/paper_loop/paper_live_isolation.py) | +228 −0 | #45 | B |
| [tools/signal_scoring/evidence.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/signal_scoring/evidence.py) | +21 −0 | #42 | D |

## What still has to be read

Proposed order: the closer to orders, limits and keys, the earlier. **C** = changed since the review, **D** = not named in any review.

**First, for the merge of #50:** these 10 files decide about orders, limits, start and stop. Together 1296 added lines, in their final form.

| File | Lines | State | Change to read |
|---|---|---|---|
| [_protected_baselines.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/_protected_baselines.py) | +36 −3 | B | #36 #38 #40 #45 |
| [bot/paper_loop_d2/journal.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/paper_loop_d2/journal.py) | +19 −0 | B | #42 |
| [bot/paper_loop_d2/risk_gate.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/paper_loop_d2/risk_gate.py) | +18 −1 | B | #38 |
| [bot/paper_loop_d2/risk_refresh.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/paper_loop_d2/risk_refresh.py) | +139 −0 | B | #38 |
| [bot/risk_authority/engine.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/risk_authority/engine.py) | +189 −11 | B | #36 #38 #45 |
| [bot/risk_authority/ibkr_paper_pnl_reader.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/risk_authority/ibkr_paper_pnl_reader.py) | +511 −0 | B | #37 |
| [bot/risk_authority/snapshot.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/bot/risk_authority/snapshot.py) | +16 −0 | B | #38 |
| [dashboard/app.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/dashboard/app.py) | +287 −47 | B | #40 |
| [tools/ingest_risk_state.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/ingest_risk_state.py) | +47 −5 | B | #37 |
| [tools/paper_loop/m21_1extra_d2_3_scheduler.py](https://github.com/mikemitakidis/algotrading/blob/2b8b31a8b149c218b66dfc43532894518d70de72/tools/paper_loop/m21_1extra_d2_3_scheduler.py) | +34 −8 | B | #38 #42 |

### Reading of these ten files

ChatGPT read them **in part** on 31 December ([review](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8260817047)) and asked that none of them be set to A. The author has read them line by line at `2b8b31a8b149`. **That is not independent and changes no state.**

| File | Lines read by the author | Not read | Result |
|---|---|---|---|
| `_protected_baselines.py` | 1-191 of 191 |  | The texts say PENDING although the guard already lets the files pass. A green guard is therefore no proof of approval. |
| `bot/paper_loop_d2/journal.py` | 1-448 of 448 |  | nothing found |
| `bot/paper_loop_d2/risk_gate.py` | 1-236 of 236 |  | A50-3 |
| `bot/paper_loop_d2/risk_refresh.py` | 1-139 of 139 |  | A50-3 |
| `bot/risk_authority/engine.py` | 1-1005 of 1005 |  | A50-1, A50-2. Also: the comment at line 794 speaks of three fresh readings, the code asks for one; `leverage` is recorded but no gate looks at it (the eToro path refuses anything but 1 elsewhere) |
| `bot/risk_authority/ibkr_paper_pnl_reader.py` | 1-511 of 511 |  | nothing new. Counts realised losses only, as M14 is built |
| `bot/risk_authority/snapshot.py` | 1-310 of 310 |  | A50-2: an empty number is read as 0 (lines 181-190) |
| `dashboard/app.py` | 1-6366 of 6366; the page itself (251-4062) on 31 December, evening |  | A50-5 to A50-9. Also: line 5732 uses a name that does not exist, so a database error gives a plain error page; an unreadable kill switch is shown as "off" in `/api/health`; an unknown drawdown is shown as 0.00%; without a snapshot the page says "Risk Status: OK"; the server's kill switch has no button; the chart library comes from another server without a checksum |
| `tools/ingest_risk_state.py` | 1-287 of 287 |  | nothing found |
| `tools/paper_loop/m21_1extra_d2_3_scheduler.py` | 1-326 of 326 |  | nothing found in the file; A50-4 concerns the adapter it builds |

**Further files, read line by line by the author** at the same commit (1 and 2 January). Not independent either.

| File | Lines read | Result |
|---|---|---|
| `bot/monitoring/alarms.py` | 1-227 of 227 | **A50-10** |
| `bot/monitoring/broker_orders.py` | 1-164 of 164 | nothing found |
| `bot/monitoring/checks.py` | 1-197 of 197 | nothing found |
| `bot/monitoring/data_states.py` | 1-62 of 62 | nothing found |
| `bot/monitoring/host.py` | 1-52 of 52 | nothing found in the file; its two levels of severity are what A50-10 loses |
| `bot/monitoring/probe.py` | 1-53 of 53 | nothing found |
| `bot/monitoring/risk_data.py` | 1-55 of 55 | nothing found |
| `tools/monitoring/run_checks.py` | 1-249 of 249 | nothing found |
| `tools/operations/daily.py` | 1-199 of 199 | nothing found. On a holiday the summary names the holiday itself, not the last trading day |
| `infra/systemd/install_paper_units.sh` | 1-205 of 205 | nothing that could start something. A service that is just running answers "activating", not "active": the first check lets it pass, the last one finds it and rolls back |
| `infra/systemd/algo-paper-*.service, *.timer, infra/logrotate/algo-paper` | all | nothing found |
| `tools/operations/backup.py` | all 427, in the version of #56 (2 January) | nothing found in the file; what it gives back could trade again: R56b-2 |
| `tools/operations/day_rule.py` | all 463, in the version of #56 (2 January) | R56-8, R56b-3, R56b-4 |
| `tools/operations/day_evidence.py` | 1-330 of 330 (2 January) | nothing found. Installed packages are compared by their own lists of files, not by reading every file again |
| `tools/operations/result_plan.py` | 1-161 of 161 (2 January) | nothing found |
| `tools/operations/market_calendar.py` | 1-99 of 99 (2 January) | nothing found |
| `tools/monitoring/broker_orders_reader.py` | 1-159 of 159 (2 January) | nothing found |
| `bot/paper_loop_d2/broker_port.py` | all 442, in the version of #56 (2 January) | nothing found in the file |
| `bot/paper_loop_d2/sim_broker.py` | all 393, in the version of #56 (2 January) | knew no part fill, so no test could ask for one: R56b-1, A50-11 |
| `bot/paper_loop_d2/lock.py` | 1-149 of 149 (2 January) | **A50-12** |
| `bot/paper_loop_d2/candidates.py, gates.py, lifecycle.py, state.py` | all (2 January) | nothing found. `lifecycle.py` closes the whole position of a symbol in an emergency; only the older supervised proof uses it, not the loop |
| `bot/candidate_ledger/: all seven files` | all (2 January) | an order that the loop withdraws was called "not accepted": corrected in #56. The label WIN or LOSS is set once, before the fees are final if they come late; the journal has the final result. The ledger is off by default |
| `tools/paper_loop/paper_live_isolation.py` | 1-228 of 228 (2 January) | **A50-13** |
| `tools/paper_loop/context_audit.py, loop_journal_setup.py` | all (2 January) | nothing found |
| `docs/runbooks/a2/: a2_containment.sh, a2_precheck.sh, a2_deploy.sh, a2_rollback_code.sh, a2_alpaca_keys.sh, a2_dashboard_password.sh` | all (2 January) | nothing found that stops Gate A-2. The approval is an address here too; it records the approval and does not prove it (compare A50-13) |
| `infra/systemd/algo-paper-*.service and .timer: all six` | all (2 January) | nothing found |
| `docs/runbooks/paper/paper_gateway_evidence.py` | 1-265 of 265 (2 January) | nothing found |
| `docs/runbooks/paper/paper_p0_timezone.py` | 1-474 of 474 (2 January) | nothing found |
| `research/dataqa/acquisition.py` | 1-127 of 127 (2 January) | nothing found |
| `research/integrity/paper_question.py` | 1-26 of 26 (2 January) | nothing found |
| `tools/operations/us_market_calendar_2027.json` | all (2 January) | nothing found |
| `infra/systemd/algo-paper-daily.service and .timer` | all (2 January) | nothing found |
| `bot/paper_loop_d2/scheduler.py, risk_halt.py, stop_witness.py, limits.py, tools/operations/day_rule.py` | all, again, in the version of #56 at `3443a81` (2 January) | R56-9 to R56-11, R56c-1; after that only the changes were read |
| `tools/historical_data/alpaca_history.py` | 1-355 of 355 (2 January) | A46-1. Its approval is the address of a comment too (compare A50-13) |
| `docs/runbooks/paper/paper_gateway_install_check.py` | 1-219 of 219 (2 January) | nothing found in the file; it does not look at who can reach the port: A44-1 |
| `docs/runbooks/paper/paper_p2_gateway.sh` | 1-138 of 138 (2 January) | nothing found in the file; A44-1. Its approval is the address of a comment |
| `docs/runbooks/paper/gateway_update_exclusion.sh, docs/runbooks/a2/capture.sh` | all (2 January) | nothing found |
| `bot/risk_authority/ingest_exposure.py, ingest_ibkr_exposure.py, exposure_reading.py, tools/ingest_exposure_state.py` | all | A50-2 in detail: no reader for the account's value, the highest value is kept per day only, an unknown drawdown is stored as 0 |

Proof of every finding, on the real code and offline: `repro/findings_2026_12_31.py`, output in `repro/findings_2026_12_31.txt`. A50-8 and A50-9: the tests named `Today` in `test_m21_a50_protected_proposals.py` of #56. R56-1 to R56-8, A50-10, R56b-1 to R56b-5 and A50-12: the commits of #56 that contain only failing tests (`9e152c6`, `c1d68f2`, `e4047ee`, `d3b7fcf`).

**1. Limits and risk data** (6)

| File | In | Lines | State |
|---|---|---|---|
| [_protected_baselines.py](https://github.com/mikemitakidis/algotrading/blob/dc39c2e6598af141dd034b415644dd0305c5fc03/_protected_baselines.py) | #36 | +12 −0 | D |
| [_protected_baselines.py](https://github.com/mikemitakidis/algotrading/blob/f09543b7d2d0c32539db7e933b12799cb7f2e7cf/_protected_baselines.py) | #38 | +21 −9 | D |
| [_protected_baselines.py](https://github.com/mikemitakidis/algotrading/blob/5f23352e7bd3fffc6747acc3b630b4f581d8b5b5/_protected_baselines.py) | #40 | +10 −3 | D |
| [bot/paper_loop_d2/risk_halt.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/risk_halt.py) | #56 | +214 −0 | C |
| [bot/risk_authority/engine.py](https://github.com/mikemitakidis/algotrading/blob/dc39c2e6598af141dd034b415644dd0305c5fc03/bot/risk_authority/engine.py) | #36 | +115 −8 | D |
| [bot/risk_authority/engine.py](https://github.com/mikemitakidis/algotrading/blob/f09543b7d2d0c32539db7e933b12799cb7f2e7cf/bot/risk_authority/engine.py) | #38 | +71 −1 | D |

**2. Order loop, journal, start and stop** (15)

| File | In | Lines | State |
|---|---|---|---|
| [bot/paper_loop_d2/broker_port.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/broker_port.py) | #56 | +12 −2 | D |
| [bot/paper_loop_d2/central_risk.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/central_risk.py) | #56 | +69 −0 | D |
| [bot/paper_loop_d2/ibkr_adapter.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/ibkr_adapter.py) | #56 | +129 −9 | C |
| [bot/paper_loop_d2/journal.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/journal.py) | #56 | +67 −7 | C |
| [bot/paper_loop_d2/limits.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/limits.py) | #56 | +102 −0 | C |
| [bot/paper_loop_d2/lock.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/lock.py) | #56 | +38 −4 | D |
| [bot/paper_loop_d2/scheduler.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/scheduler.py) | #56 | +306 −43 | C |
| [bot/paper_loop_d2/sim_broker.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/sim_broker.py) | #56 | +58 −11 | D |
| [bot/paper_loop_d2/stop_witness.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/paper_loop_d2/stop_witness.py) | #56 | +155 −0 | D |
| [tools/paper_loop/check_limits.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/paper_loop/check_limits.py) | #56 | +50 −0 | C |
| [tools/paper_loop/loop_journal_setup.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/paper_loop/loop_journal_setup.py) | #56 | +2 −1 | D |
| [tools/paper_loop/m21_1extra_d2_3_scheduler.py](https://github.com/mikemitakidis/algotrading/blob/f09543b7d2d0c32539db7e933b12799cb7f2e7cf/tools/paper_loop/m21_1extra_d2_3_scheduler.py) | #38 | +9 −2 | D |
| [tools/paper_loop/m21_1extra_d2_3_scheduler.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/paper_loop/m21_1extra_d2_3_scheduler.py) | #56 | +5 −3 | D |
| [tools/paper_loop/paper_live_isolation.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/paper_loop/paper_live_isolation.py) | #56 | +6 −7 | D |
| [tools/paper_loop/permanent_stop.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/paper_loop/permanent_stop.py) | #56 | +205 −0 | C |

**3. Monitoring and services** (30)

| File | In | Lines | State |
|---|---|---|---|
| [bot/monitoring/broker_orders.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/monitoring/broker_orders.py) | #56 | +1 −1 | D |
| [bot/monitoring/checks.py](https://github.com/mikemitakidis/algotrading/blob/a8a53fe3887313543e88b6654d04db3899f40c84/bot/monitoring/checks.py) | #42 | +2 −1 | D |
| [bot/monitoring/checks.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/monitoring/checks.py) | #56 | +12 −3 | D |
| [bot/monitoring/data_states.py](https://github.com/mikemitakidis/algotrading/blob/a8a53fe3887313543e88b6654d04db3899f40c84/bot/monitoring/data_states.py) | #42 | +62 −0 | D |
| [bot/monitoring/probe.py](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/bot/monitoring/probe.py) | #39 | +1 −1 | D |
| [bot/monitoring/risk_data.py](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/bot/monitoring/risk_data.py) | #39 | +55 −0 | D |
| [bot/monitoring/risk_data.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/bot/monitoring/risk_data.py) | #56 | +35 −5 | C |
| [infra/logrotate/algo-paper](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/infra/logrotate/algo-paper) | #47 | +21 −0 | D |
| [infra/systemd/algo-paper-daily.service](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/infra/systemd/algo-paper-daily.service) | #47 | +23 −0 | D |
| [infra/systemd/algo-paper-daily.timer](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/infra/systemd/algo-paper-daily.timer) | #47 | +13 −0 | D |
| [infra/systemd/algo-paper-loop.service](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/infra/systemd/algo-paper-loop.service) | #39 | +33 −0 | D |
| [infra/systemd/algo-paper-loop.timer](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/infra/systemd/algo-paper-loop.timer) | #39 | +14 −0 | D |
| [infra/systemd/algo-paper-monitor.service](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/infra/systemd/algo-paper-monitor.service) | #39 | +30 −0 | D |
| [infra/systemd/algo-paper-monitor.service](https://github.com/mikemitakidis/algotrading/blob/a8a53fe3887313543e88b6654d04db3899f40c84/infra/systemd/algo-paper-monitor.service) | #42 | +5 −4 | D |
| [infra/systemd/algo-paper-monitor.service](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/infra/systemd/algo-paper-monitor.service) | #47 | +1 −1 | D |
| [infra/systemd/algo-paper-monitor.service](https://github.com/mikemitakidis/algotrading/blob/6e5e3baebc46abd2df4d6e0966a466a14c059724/infra/systemd/algo-paper-monitor.service) | #49 | +5 −2 | D |
| [infra/systemd/algo-paper-monitor.service](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/infra/systemd/algo-paper-monitor.service) | #56 | +1 −1 | D |
| [infra/systemd/algo-paper-monitor.timer](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/infra/systemd/algo-paper-monitor.timer) | #39 | +12 −0 | D |
| [infra/systemd/install_paper_units.sh](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/infra/systemd/install_paper_units.sh) | #39 | +204 −0 | C |
| [tools/monitoring/__init__.py](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/tools/monitoring/__init__.py) | #39 | +0 −0 | D |
| [tools/monitoring/run_checks.py](https://github.com/mikemitakidis/algotrading/blob/b3207fdc9fadd38bcb94aa64d9751b34a23e98cb/tools/monitoring/run_checks.py) | #39 | +188 −0 | C |
| [tools/monitoring/run_checks.py](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/tools/monitoring/run_checks.py) | #47 | +28 −3 | C |
| [tools/monitoring/run_checks.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/monitoring/run_checks.py) | #56 | +14 −4 | C |
| [tools/operations/__init__.py](https://github.com/mikemitakidis/algotrading/blob/2e7212df1e1b3c185bd95167bf641a93bee6a661/tools/operations/__init__.py) | #47 | +1 −0 | D |
| [tools/operations/backup.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/operations/backup.py) | #56 | +29 −4 | D |
| [tools/operations/daily.py](https://github.com/mikemitakidis/algotrading/blob/6e5e3baebc46abd2df4d6e0966a466a14c059724/tools/operations/daily.py) | #49 | +17 −0 | C |
| [tools/operations/day_evidence.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/operations/day_evidence.py) | #56 | +2 −1 | D |
| [tools/operations/day_rule.py](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/tools/operations/day_rule.py) | #56 | +189 −19 | C |
| [tools/operations/day_rule.py](https://github.com/mikemitakidis/algotrading/blob/d5534429b3ee0c35f3007b4acf260bf8f0512b69/tools/operations/day_rule.py) | #57 | +10 −9 | D |
| [tools/signal_scoring/evidence.py](https://github.com/mikemitakidis/algotrading/blob/a8a53fe3887313543e88b6654d04db3899f40c84/tools/signal_scoring/evidence.py) | #42 | +21 −0 | D |

**4. Scripts for the server** (10)

| File | In | Lines | State |
|---|---|---|---|
| [docs/runbooks/a2/a2_alpaca_keys.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/a2/a2_alpaca_keys.sh) | #34 | +115 −0 | D |
| [docs/runbooks/a2/a2_containment.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/a2/a2_containment.sh) | #34 | +81 −0 | C |
| [docs/runbooks/a2/a2_dashboard_password.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/a2/a2_dashboard_password.sh) | #34 | +121 −0 | D |
| [docs/runbooks/a2/a2_precheck.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/a2/a2_precheck.sh) | #34 | +203 −0 | C |
| [docs/runbooks/a2/a2_rollback_code.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/a2/a2_rollback_code.sh) | #34 | +39 −0 | D |
| [docs/runbooks/paper/operator_approval.py](https://github.com/mikemitakidis/algotrading/blob/0823181d07c0b55f1a7a7c53d0bdb0c95e1700fc/docs/runbooks/paper/operator_approval.py) | #58 | +4 −2 | D |
| [docs/runbooks/paper/paper_gateway_evidence.py](https://github.com/mikemitakidis/algotrading/blob/2e4082ec62f3f5e85f0d011e1e2790bd59425128/docs/runbooks/paper/paper_gateway_evidence.py) | #44 | +265 −0 | D |
| [docs/runbooks/paper/paper_p0_readonly.sh](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/paper/paper_p0_readonly.sh) | #34 | +331 −0 | C |
| [docs/runbooks/paper/paper_p0_timezone.py](https://github.com/mikemitakidis/algotrading/blob/76179faa4d1406c0f454a01033754efc8a5a8be6/docs/runbooks/paper/paper_p0_timezone.py) | #34 | +474 −0 | D |
| [docs/runbooks/paper/paper_port_reach.sh](https://github.com/mikemitakidis/algotrading/blob/4888f66da7c4fad163e8089ca490237b7c0058c0/docs/runbooks/paper/paper_port_reach.sh) | #59 | +54 −0 | D |

**5. Not connected: scanner gate, research, data** (16)

| File | In | Lines | State |
|---|---|---|---|
| [bot/scanner_risk/__init__.py](https://github.com/mikemitakidis/algotrading/blob/98890069715349a9c8e1fda00fb1d8708d8932ea/bot/scanner_risk/__init__.py) | #54 | +5 −0 | D |
| [bot/scanner_risk/permits.py](https://github.com/mikemitakidis/algotrading/blob/98890069715349a9c8e1fda00fb1d8708d8932ea/bot/scanner_risk/permits.py) | #54 | +264 −0 | C |
| [docs/research/a50_protected_changes/dashboard.patch.txt](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/docs/research/a50_protected_changes/dashboard.patch.txt) | #56 | +982 −0 | C |
| [docs/research/a50_protected_changes/m14_drawdown.patch.txt](https://github.com/mikemitakidis/algotrading/blob/3dd4a4b804f1d1f386108d7f7010ac4cccd4ba67/docs/research/a50_protected_changes/m14_drawdown.patch.txt) | #56 | +699 −0 | C |
| [docs/research/m14_short_exposure/proposed_change.patch.txt](https://github.com/mikemitakidis/algotrading/blob/25184b3d0a77783457b9626d2dd0a5987a02fdca/docs/research/m14_short_exposure/proposed_change.patch.txt) | #55 | +36 −0 | D |
| [research/dataqa/acquisition.py](https://github.com/mikemitakidis/algotrading/blob/31ebed8b1603ef3127546afc901b88047dd73d62/research/dataqa/acquisition.py) | #46 | +127 −0 | D |
| [research/dataqa/membership.py](https://github.com/mikemitakidis/algotrading/blob/b987e7cecf643d9f066dee3f7defdc00baeb0858/research/dataqa/membership.py) | #51 | +191 −0 | C |
| [research/dataqa/readiness.py](https://github.com/mikemitakidis/algotrading/blob/b987e7cecf643d9f066dee3f7defdc00baeb0858/research/dataqa/readiness.py) | #51 | +35 −6 | D |
| [research/drift/__init__.py](https://github.com/mikemitakidis/algotrading/blob/e0ebc073620d349d988d4db5c3ed432948670198/research/drift/__init__.py) | #60 | +1 −0 | D |
| [research/drift/detectors.py](https://github.com/mikemitakidis/algotrading/blob/e0ebc073620d349d988d4db5c3ed432948670198/research/drift/detectors.py) | #60 | +124 −0 | D |
| [research/drift/watch.py](https://github.com/mikemitakidis/algotrading/blob/e0ebc073620d349d988d4db5c3ed432948670198/research/drift/watch.py) | #60 | +140 −0 | D |
| [research/integrity/paper_question.py](https://github.com/mikemitakidis/algotrading/blob/6e5e3baebc46abd2df4d6e0966a466a14c059724/research/integrity/paper_question.py) | #49 | +26 −0 | D |
| [research/portfolio/__init__.py](https://github.com/mikemitakidis/algotrading/blob/2088bc723b062fe1b33d2ab791394db860673117/research/portfolio/__init__.py) | #53 | +1 −0 | D |
| [research/portfolio/combine.py](https://github.com/mikemitakidis/algotrading/blob/2088bc723b062fe1b33d2ab791394db860673117/research/portfolio/combine.py) | #53 | +130 −0 | C |
| [research/portfolio/exposure.py](https://github.com/mikemitakidis/algotrading/blob/2088bc723b062fe1b33d2ab791394db860673117/research/portfolio/exposure.py) | #53 | +263 −0 | C |
| [tools/historical_data/__init__.py](https://github.com/mikemitakidis/algotrading/blob/31ebed8b1603ef3127546afc901b88047dd73d62/tools/historical_data/__init__.py) | #46 | +1 −0 | D |

**6. Tests:** 98, see the pages.

**7. Documents:** 27, see the pages.

## Findings that are not finished

| No. | PR | Finding | Answer | State |
|---|---|---|---|---|
| A37-1 | #37 | profit-and-loss tolerance without an upper limit; day limits of the two sources not proven equal | `2b51d66` | corrected; **no review of the new commit on GitHub** |
| A39-1 | #39 | a check that never asked the broker reported OK | `b3207fd` | corrected; **no review of the new commit on GitHub** |
| A39-2 | #39 | installer did not verify the guard that systemd really applies | `b3207fd` | corrected; **no review of the new commit on GitHub**; real systemd check still to do |
| A40-1 | #40 | start and stop could hit other processes and report success too early | `eb84118`, `e01ec26` | corrected; **no review of the new commit on GitHub** |
| A44-5 | #44 | two tests depended on the host's cron folder | `2e4082e` (tests only) | corrected; not run independently yet |
| A51-2 | #51 | the readiness check does not have to use the new proof | red `981ce71`, fix `b987e7c` | corrected; **new commit not reviewed yet**; no real data |
| A53-3 | #53 | group limit used net amounts | red `83b7f4b`, fix `2088bc7` | corrected; **new commit not reviewed yet** |
| A54-3 | #54 | 60 seconds of not being seen freed the room of an order that could still arrive | red `1ac3dc5`, fix `1949864` | corrected; **new commit not reviewed yet** |
| A54-4 | #54 | shares that were there before counted as proof of a new order | red `1ac3dc5`, fix `1949864` | corrected; **new commit not reviewed yet** |
| A55-1 | #55 | M14 subtracts short positions from the capital in use | proposal only | **open on main**: protected file, needs the owner's approval |
| A55-2 | #55 | nothing stops the paper gateway from being accepted while a short position exists | `de0f95d`, `da30c59` | check built; **not reviewed, never run** |
| A50-2 | #50 | the drawdown limit never works for `ibkr_paper`: no reader delivers the account's value, and unknown is stored as 0 (`ingest_exposure.py` line 271) | #56: the loop's own limit `a80a79c` | reviewed: finding confirmed. Loop: see R56-1. M14's own protection: `m14_drawdown.patch.txt` of #56, **proposal only**, protected, **not reviewed yet**. Required before 19 January |
| R56-1 | #56 | the stop at 10 percent was not permanent: after a recovery trading went on, and a test of mine said that this was right. A new journal forgot the highest value | red `9e152c6`, fix `b436b94`; `risk_halt.py`, `permanent_stop.py` | corrected, reviewed at `20d83d8`: then R56b-1, R56b-2. **Last version not reviewed yet** |
| R56-2 | #56 | the proposal for M14 still allowed a trade with a daily loss limit of 0 | red `9e152c6`, fix `b436b94` (`engine.patch.txt`: one gate for all mandatory limits, paper and live) | **proposal only**, protected; corrected version reviewed at `20d83d8`: zero limits confirmed by 44 own assertions of the reviewer; then the inclusive daily loss, R56b-4. **Last version not reviewed yet** |
| R56-3 | #56 | a gateway zone that is not set counted as UTC | red `9e152c6`, fix `b436b94` | corrected, reviewed at `20d83d8`: offline direction confirmed by the review; the real zone is measured in B6a. **Last version not reviewed yet** |
| R56-4 | #56 | the proposal for the dashboard could replace a damaged policy by the defaults | red `9e152c6`, fix `b436b94` (`dashboard.patch.txt`: one transaction on the stored text) | **proposal only**, protected; corrected version reviewed at `20d83d8`: then tested together with the signature, M14 and the loop (`InsideTheWholeWay`). **Last version not reviewed yet** |
| R56-5 | #56 | not everything that reaches the page was escaped | red `9e152c6`, fix `b436b94` (`dashboard.patch.txt`; scan of all scripts and a run of the whole page with hostile answers) | **proposal only**, protected; corrected version reviewed at `20d83d8`: then R56b-3 (unknown values). **Last version not reviewed yet** |
| R56-6 | #56 | a market order has no highest price, so the amount allowed by M14 could be exceeded | red `9e152c6`, fix `b436b94`: limit order | corrected, reviewed at `20d83d8`: limit confirmed by the review; then R56b-1. **Last version not reviewed yet** |
| R56-7 | #56 | the limits could be set without the operator's signature and had no ceiling; they also apply to live | red `9e152c6`, fix `b436b94`; `limits.py`, `set_limits.py`, `check_limits.py` | corrected, reviewed at `20d83d8`: then the whole life of an approval tested; the signature is checked by the loop, not by M14. **Last version not reviewed yet** |
| R56-8 | #56 | a day with a drawdown stop counted as a good day | red `9e152c6`, fix `b436b94`; `day_rule.py` | corrected, reviewed at `20d83d8`: day of the stop confirmed by the review; then R56b-3. **Last version not reviewed yet** |
| A50-10 | #50 | `bot/monitoring/alarms.py` `evaluate`: an alarm raised as a warning keeps that severity when it becomes critical (disk below 2 GiB, no backup for 50 hours). No new message, no latch, and the day rule does not see it | #56: red `c1d68f2`, fix `3bb5d9c` | corrected; confirmed by the reviewer's own offline check at `20d83d8`. Also on main, where it is **open** |
| R56b-2 | #56 | a restored or older journal traded again | red `e4047ee`, fix `d912555` (`stop_witness.py`, `backup.py restore`, runbook) | normal cases confirmed by the reviewer's tests at `6b1880a`. The whole server put back: since `3443a81` visible with a checkpoint kept on another computer, **not reviewed yet** |
| R56b-3 | #56 | status and days: the monitor asked the last scan and called nothing OK; an alarm counted from its warning; days during a stop could count; the page showed unknown as 0 and OK | red `e4047ee`, fix `d912555`; page: `dashboard.patch.txt` | direction confirmed at `6b1880a`; **last version not reviewed yet**; the page is a proposal only |
| R56b-5 | #56 | M14 needs its own working drawdown protection before paper trading | red `e4047ee`, proposal `f8898ff`, last version at the head (`m14_drawdown.patch.txt`, nine protected files, one of them new) | **proposal only.** Design agreed at `6b1880a`, not the exact patch; then R56-9 to R56-11. **Last version (eleven files) not reviewed yet** |
| R56-9 | #56 | a waiting purchase stayed at the broker when the risk was no longer known, and M14's stop was heard only when a candidate came | red `bc37ed4`, fix `3443a81`, `6886518` (`scheduler.py` `_no_longer`, `_central`; `central_risk.py`) | corrected, **not reviewed yet** |
| R56-10 | #56 | a day on which the loss limit was reached counted as good if a later gain brought the sum back; M14 has no memory of it either | red `bc37ed4`, fix `3443a81` (`day_rule.py` `loss_limit`, `_account_loss`); M14: `m14_drawdown.patch.txt` | day rule corrected, M14 **proposal only**, **not reviewed yet** |
| R56-11 | #56 | an account worth zero or less was called unknown instead of a permanent stop, in the loop and in the proposal for M14 | red `bc37ed4`, fix `3443a81`; M14: `m14_drawdown.patch.txt` | loop corrected, M14 **proposal only**, **not reviewed yet** |
| R56c-1 | #56 | point of the same review: the exits of an open trade were assumed, not checked | fix `3443a81` (`scheduler.py` `_check_exits`) | corrected, **not reviewed yet**. In normal operation missing exits raise the alarm and stop new trades, a person decides; the list of the real gateway is not measured |
| R56c-2 | #56 | point of the same review: M14 does not check that the operator signed the five limits | proposal `m14_drawdown.patch.txt`, gate `limits_approved`, both IBKR scopes | **proposal only**, protected, **not reviewed yet**. eToro has no such signature and must stay disabled |
| R56c-3 | #56 | two different values of the same account in one answer of the gateway: the loop took the first | fix `3443a81` (`ibkr_adapter.py`) | corrected, **not reviewed yet** |
| R56c-4 | #56 | the proposed page showed 0.00% as the drawdown while trading was stopped for good | proposal `m14_drawdown.patch.txt` | **proposal only**, **not reviewed yet** |
| A50-13 | #50 | `tools/paper_loop/paper_live_isolation.py`: `restrict-routing` and above all `restore-routing`, which can bring back a route to live, accept the address of a GitHub comment as approval. An address proves nothing. Comes from #45 | #56: `restore-routing` switched off, fix `3443a81` | **switched off in #56, not reviewed yet.** Open on main and in #45. The review asks that it stays off until its approval has been reviewed on its own |
| DL-1 | #56 | `day_rule.py`: the report shows only the longest row of unattended days. 8 good days and then a day at the loss limit read "8 of 10 in a row", against the decision (0) | #57: red `1815511`, fix `d553442` | corrected in #57, **not reviewed yet**. The calculation itself was right |
| A44-1 | #44 | nothing recorded says whether port 4002 of the gateway can be reached from the internet, and neither C0 nor the start script asks | #59: `paper_port_reach.sh`, read-only | check built, **not reviewed yet**, never run on the server. **To be answered before the gateway starts** |
| A00-1 | main | `bot/heartbeat.py`: a late write can replace a newer one; `test_m15_2_health` can fail by chance | none | **open on main**: protected file, needs the owner's approval |

All 74 findings are on the pages.

## The independent run of 30 December

[Run 52831356388](https://github.com/mikemitakidis/algotrading/actions/runs/52831356388), 16 jobs, **all failed**. 1,298 of the 1,300 failing tests failed because of empty settings in the workflow file, two because of a test that read the machine's own folders. The results per module are recorded because they are real; **they are no acceptance**.

- Not in that run: #48 (a document), #54, #55, #56 to #60.
- An older commit was tested for: #44, #50, #51, #53.
- A second run needs the owner's approval. None is given. The corrected text is `independent-suite.yml.example`; `check_suite_definition.py` checks it offline.

## Limits of this register

- The author of the code built it. Please check it by sample; `build_register.py` builds it again from GitHub.
- "Tests that use it" means that a test names the file. It does not say how well it is tested.
- Reviews from chat are recorded only where the owner passed them on. **The last versions of #34 and #36 to #40 were approved in chat by 29 December; GitHub holds no text of those reviews**, so their files count as D or C.
- **A comment on GitHub does not prove who approved something:** the operator and both assistants write under the same account.
- `reviews.py` is kept by hand. A review that is missing there makes the picture worse than it is, never better.

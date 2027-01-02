"""Hand-kept input of the audit register: which review looked at which files, at which commit, and what it found.

Only what the review itself says is written here. ``how``: full = the review says that it read the file completely; part = it discusses
the file or its change, without saying that it read all of it; hash = the file's checksum was compared, not its content.
Reviews are ChatGPT's. They appear on GitHub under the owner's account.
"""
I3 = "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-%d"
PR = "https://github.com/mikemitakidis/algotrading/pull/%d#pullrequestreview-%d"
CHAT = "relayed by the owner in chat on 31 December 2026; recorded on Issue #3 together with this register"
A2, PAP = "docs/runbooks/a2/", "docs/runbooks/paper/"

TEN = ["_protected_baselines.py", "bot/paper_loop_d2/journal.py", "bot/paper_loop_d2/risk_gate.py", "bot/paper_loop_d2/risk_refresh.py", "bot/risk_authority/engine.py", "bot/risk_authority/ibkr_paper_pnl_reader.py",
       "bot/risk_authority/snapshot.py", "dashboard/app.py", "tools/ingest_risk_state.py", "tools/paper_loop/m21_1extra_d2_3_scheduler.py"]

# (pull request, commit reviewed, link, {how: [paths]}, what the review says about its own extent)
REVIEWS = [
    (34, "f44ca2f9f0bdb55f523176c1439765f9249ab9d4", I3 % 6711240818, dict(full=["docs/reviews/M21_Gate_A1_Review_Package_2026-11-06.md"]), "Gate A-1 package: embedded scripts read and their checksums recomputed"),
    (34, "ac3ef2b6cd020b953973dafff84977568d3ea93e", I3 % 6726669904, dict(part=[A2 + "a2_deploy.sh", A2 + "a2_precheck.sh", PAP + "paper_p0_readonly.sh", "docs/reviews/M21_Gate_A2_Deployment_Plan_2026-11-07.md", "docs/reviews/M21_IBKR_Paper_Operations_Plan_2026-11-07.md"]), "focused review of the plans; six change requests"),
    (34, "b16882988f1cdb29dcf8baec62c0cd3877e28f68", I3 % 6733991637, dict(part=[A2 + "a2_deploy.sh", A2 + "a2_containment.sh", A2 + "a2_precheck.sh", PAP + "paper_p0_readonly.sh"]), "targeted; passed for the read-only inventory only"),
    (36, "dc39c2e6598af141dd034b415644dd0305c5fc03", I3 % 6733991637, {}, "architecture confirmed in one sentence; no file named"),
    (37, "c3f5ce1a861f32139169b1454f7f8ed89588bda1", I3 % 6733991637, dict(part=["bot/risk_authority/ibkr_paper_pnl_reader.py"]), "one finding on tolerance and time"),
    (38, "2549899c9cc66f46ba1afa6fae1e806e1198f920", I3 % 6733991637, {}, "confirmed in half a sentence; no file named"),
    (39, "7ea6dee85bf8c6246ecd27e8dc42ea66b65de28b", I3 % 6733991637, dict(part=["tools/monitoring/run_checks.py", "infra/systemd/install_paper_units.sh"]), "two findings"),
    (40, "3e6a0fb6ce51b413b4c68a11cac666e5355a5ead", I3 % 6733991637, dict(part=["dashboard/app.py"]), "one finding"),
    (41, "6977c443eb6f2e19c347751a6cab1bdb392981ec", I3 % 6733991637, dict(part=["test_m21_paper_e2e_ibkr_paper.py"]), "limits of the simulation noted"),
    (41, "187e787b90fda7c44203cf56943d232446c0ce3c", PR % (41, 6558822830), dict(part=["test_m21_paper_e2e_ibkr_paper.py"]), "change of 65 lines only"),
    (42, "1eef12f64311f5257a580b86d82929c2c31c5870", PR % (42, 6557240675), dict(part=["bot/monitoring/broker_orders.py", "tools/monitoring/broker_orders_reader.py", "tools/monitoring/run_checks.py", "tools/paper_loop/loop_journal_setup.py"]), "says itself: complete changed-file audit not run"),
    (42, "a8a53fe3887313543e88b6654d04db3899f40c84", PR % (42, 6558823157), dict(part=["bot/monitoring/broker_orders.py"]), "small change only"),
    (44, "b5245d0397bd8bbba15ea6b8f151f031bec5b680", I3 % 8202932264, {}, "output of approval A from the server, not the files"),
    (44, "4c15328348e546af2316520165312dbbe75602ff", PR % (44, 6557230864), dict(full=[A2 + "a2_remove_pandas_ta.sh", A2 + "a2_dependency_check.py", A2 + "capture.sh", PAP + "paper_gateway_install_check.py", PAP + "gateway_update_exclusion.sh", PAP + "paper_p2_gateway.sh", "test_m21_a2_dependency_and_gateway.py", "docs/reviews/M21_A2_Dependency_and_Gateway_Recovery_2026-12-29.md"]), "read current complete scripts, test module and document"),
    (44, "f4eebb874ff3d370f20964d8a82fbdec255cc55d", I3 % 8217966136, dict(hash=[A2 + "a2_remove_pandas_ta.sh", A2 + "a2_dependency_check.py", A2 + "capture.sh", PAP + "paper_gateway_install_check.py"], part=[PAP + "gateway_update_exclusion.sh", PAP + "paper_p2_gateway.sh"]), "checksums of the runbook files: 6 of 6 equal"),
    (44, "f4eebb874ff3d370f20964d8a82fbdec255cc55d", PR % (44, 6558803363), dict(part=[A2 + "a2_remove_pandas_ta.sh", PAP + "paper_gateway_install_check.py", PAP + "gateway_update_exclusion.sh", PAP + "paper_p2_gateway.sh"]), "corrections of B, C0, C1 and C confirmed in source; two findings, both withdrawn later"),
    (44, "5dd7d21aa27bab8dbc0716a44b897244bbb4c045", PR % (44, 6562116137), dict(part=[PAP + "gateway_update_exclusion.sh", PAP + "paper_p2_gateway.sh"]), "withdrawal of two findings; technical GO to ask for B and C0"),
    (45, "cc1e637539ace280428c80f9e127c6a00241ed70", PR % (45, 6557240999), dict(part=["tools/paper_loop/paper_live_isolation.py", "bot/risk_authority/engine.py", "bot/paper_loop_d2/ibkr_adapter.py"]), "inspected; review pending"),
    (45, "08bb84408c1c81838e68e012cf9b7df8fc666eb2", PR % (45, 6558823462), dict(part=["tools/paper_loop/paper_live_isolation.py", "test_m22_c02_paper_live_isolation.py"]), "change only"),
    (46, "3ef93e00cd978c6844ef195ab5021aece4502088", PR % (46, 6557241650), dict(part=["tools/historical_data/alpaca_history.py"]), "inspected against the provider's documentation"),
    (46, "31ebed8b1603ef3127546afc901b88047dd73d62", PR % (46, 6558823750), dict(part=["tools/historical_data/alpaca_history.py"]), "change only"),
    (47, "f4de57ce8e26b47d6e58dce390dbd517b522a8ae", PR % (47, 6557241292), dict(part=["tools/operations/backup.py", "tools/operations/daily.py", "bot/monitoring/host.py", "infra/systemd/install_paper_units.sh"]), "inspected"),
    (47, "8d58d0c356716d91a14c6a24bb355367d6c8268f", PR % (47, 6558819702), dict(full=["tools/operations/backup.py", "bot/monitoring/host.py", "tools/operations/daily.py", "test_m21_paper_g_operations.py"]), "read completely; one blocker"),
    (47, "2e7212df1e1b3c185bd95167bf641a93bee6a661", PR % (47, 6562116937), dict(part=["tools/operations/backup.py", "bot/monitoring/host.py", "tools/operations/daily.py", "test_m21_paper_g_operations.py"]), "correction confirmed in source"),
    (48, "e91ba511", PR % (48, 6557241979), dict(part=["docs/research/M22_C05_etoro_feasibility_2026-12-29.md"]), "document compared with the official specification"),
    (49, "79f3858f082c2d6505499482d9d9c1f8bae27159", PR % (49, 6562117644), dict(full=["tools/operations/day_rule.py", "test_m21_paper_h_day_rule.py", "docs/research/M21_paper_day_rule_proposal_2026-12-30.md"]), "read completely; five points"),
    (49, "508c7a7a21c310a28504c5e725c1f969d65fa244", PR % (49, 6564742645), dict(part=["tools/operations/market_calendar.py", "tools/operations/us_market_calendar_2027.json", "tools/operations/day_rule.py", "tools/operations/day_evidence.py", "tools/operations/result_plan.py", "docs/research/M21_paper_day_rule_proposal_2026-12-30.md"]), "reviewed; one gap"),
    (49, "6e5e3baebc46abd2df4d6e0966a466a14c059724", PR % (49, 6565779180), dict(part=["tools/operations/market_calendar.py", "tools/operations/day_rule.py", "tools/operations/result_plan.py", "test_m21_paper_h_day_rule.py"]), "change of five files; gap closed in source"),
    (50, "b3ac4638789d323bc616b78f78e9b65602f074fd", PR % (50, 6564743056), {}, "structure only: all 14 heads are ancestors; not a review of the 94 files"),
    (50, "37630b018b53638f30d92a000f705e87d1ba6274", PR % (50, 6565780373), {}, "structure only"),
    (51, "b9da4c6cc0ac246db08d5231fa447749654da222", PR % (51, 6566566010), dict(full=["research/dataqa/adjustment.py", "research/dataqa/membership.py"], part=["test_m17_backtesting.py", "test_m18_ml.py", "test_m21_lane2_membership.py", "test_m21_lane2_price_adjustment.py"]), "both implementation files read, plus the changed parts of the rest"),
    (51, "531f139db6651425f80927064284e90972d05a7f", PR % (51, 6567321956), dict(part=["research/dataqa/membership.py", "test_m21_lane2_membership.py"]), "correction confirmed in source"),
    (53, "72e5fcde08c067159acc6edc630d847cb867be9c", PR % (53, 6566566332), dict(full=["research/portfolio/exposure.py", "research/portfolio/combine.py"], part=["test_m17_backtesting.py", "test_m18_ml.py"]), "two findings"),
    (53, "d4e2ce96474ca961d0c0c83df5bde0df2d64b477", PR % (53, 6567322346), dict(full=["research/portfolio/exposure.py", "research/portfolio/combine.py", "research/portfolio/identity.py"]), "corrections confirmed in source; one question"),
    (54, "0c74485c888a63eadd7bd4981a485605134f025b", PR % (54, 6566566692), dict(full=["bot/scanner_risk/gate.py", "bot/scanner_risk/governor_store.py"], part=["test_m22_c01_scanner_risk_gate.py", "test_m17_backtesting.py", "test_m18_ml.py"]), "one defect"),
    (54, "a218206d75c6d5051d3f1bd2bda38e58ca43bb81", PR % (54, 6567322724), dict(full=["bot/scanner_risk/permits.py", "bot/scanner_risk/gate.py"]), "correction confirmed in source; two questions"),
    (54, "1b7e4e66c80ec9e348dea7ea677e4c208d116cfb", CHAT, dict(part=["bot/scanner_risk/admission.py", "bot/scanner_risk/permits.py"]), "two findings"),
    (55, "a1ec1e0bbe59205e100a28246eec7375d49775c7", CHAT, {}, "defect confirmed; protected source files unchanged on the head"),
    (54, "6a78e505e4c47f3f766384c277a976eb82a1a86b", PR % (54, 6576856341), dict(full=["bot/scanner_risk/admission.py", "bot/scanner_risk/permits.py"], part=["test_m22_c01_admission.py"]), "two corrections confirmed in source; one new caution on the release"),
    (55, "da30c59afe1cb5f8cd6f3f649ecb2940395fd6ca", PR % (55, 6576856545), dict(full=[PAP + "paper_short_check.py", "test_m21_paper_short_check.py"]), "sound for offline development; two gaps: approval and working orders"),
    (50, "2b8b31a8b149c218b66dfc43532894518d70de72", I3 % 8260817047, dict(part=TEN), "targeted reading of the ten priority files; the review says itself: not a complete line-by-line audit, no file may be set to A"),
    (54, "98890069715349a9c8e1fda00fb1d8708d8932ea", PR % (54, 6577475557), dict(part=["bot/scanner_risk/admission.py", "bot/scanner_risk/session_proof.py", "bot/scanner_risk/operator_approval.py"]), "release corrected in source; targeted, not all 13 files; real broker visibility and an independent run still required"),
    (55, "25184b3d0a77783457b9626d2dd0a5987a02fdca", PR % (55, 6577475751), dict(part=[PAP + "paper_short_check.py", PAP + "operator_approval.py", "test_m21_paper_short_check.py"]), "approval and working orders corrected in source; targeted; visibility of all orders to be measured on the gateway"),
    (44, "5dd7d21aa27bab8dbc0716a44b897244bbb4c045", I3 % 8262339884, dict(full=[PAP + "gateway_update_exclusion.sh"]), "C1: conditional final technical GO to ask the owner for one execution"),
    (50, "2b8b31a8b149c218b66dfc43532894518d70de72", I3 % 8262339884, dict(part=TEN), "A50-1 to A50-7 confirmed in source and from the author's output; targeted sections only, states stay as they are"),
    (56, "024f8af09720f953ea9601aec83efc72a2c46a93", PR % (56, 6579680756), dict(
        full=["docs/research/a50_protected_changes/dashboard.patch.txt", "docs/research/a50_protected_changes/engine.patch.txt", "test_m21_a50_corrections.py", "test_m21_a50_protected_proposals.py", "tools/paper_loop/check_limits.py", "tools/paper_loop/set_limits.py"],
        part=["bot/paper_loop_d2/ibkr_adapter.py", "bot/paper_loop_d2/journal.py", "bot/paper_loop_d2/risk_gate.py", "bot/paper_loop_d2/scheduler.py", "docs/research/a50_protected_changes/README.md", "test_m17_backtesting.py", "test_m18_ml.py",
              "test_m21_1extra_d2_3_learning_loop.py", "test_m21_paper_e2e_ibkr_paper.py", "test_m21_paper_h_day_rule.py", "tools/operations/day_rule.py"]),
     "contents and checksums of all 17 changed files fetched, every changed part read; the six new files completely. The unchanged rest of old files and the 6366 lines of the dashboard were not. No test was run. **Changes required:** R56-1 to R56-8"),
    (56, "20d83d865fe31e6cb3744b72c67b0b8498b2d6a8", PR % (56, 6587312652), dict(
        part=["bot/monitoring/alarms.py", "bot/monitoring/risk_data.py", "bot/paper_loop_d2/ibkr_adapter.py", "bot/paper_loop_d2/journal.py", "bot/paper_loop_d2/limits.py", "bot/paper_loop_d2/risk_gate.py", "bot/paper_loop_d2/risk_halt.py", "bot/paper_loop_d2/scheduler.py",
              "docs/research/a50_protected_changes/README.md", "docs/research/a50_protected_changes/dashboard.patch.txt", "docs/research/a50_protected_changes/engine.patch.txt", "tools/monitoring/run_checks.py", "tools/operations/day_rule.py",
              "tools/paper_loop/permanent_stop.py", "tools/paper_loop/set_limits.py"]),
     "all 35 changed files fetched and their checksums compared; both patches apply; 46 existing tests, 7 own offline checks and 44 own assertions about the proposed gate passed. Targeted reading, **no complete reading and no full suite**; the review asks that no file be set to A for it. **Changes required:** R56b-1 to R56b-5"),
]

# (number, pull request, reviewed commit, link, finding, answer: commits, state)
FINDINGS = [
    ("A34-1", 34, "ac3ef2b", I3 % 6726669904, "deployment script checked the guards too early; two read-only scripts reported success on read errors", "`b168829`", "closed in source, confirmed"),
    ("A34-2", 34, "27acde9", "chat, 29 December", "P0 output could show text from logs and settings", "`f99e20e`", "closed; the scripts ran once on the server on 29 December"),
    ("A37-1", 37, "c3f5ce1", I3 % 6733991637, "profit-and-loss tolerance without an upper limit; day limits of the two sources not proven equal", "`2b51d66`", "corrected; **no review of the new commit on GitHub**"),
    ("A39-1", 39, "7ea6dee", I3 % 6733991637, "a check that never asked the broker reported OK", "`b3207fd`", "corrected; **no review of the new commit on GitHub**"),
    ("A39-2", 39, "7ea6dee", I3 % 6733991637, "installer did not verify the guard that systemd really applies", "`b3207fd`", "corrected; **no review of the new commit on GitHub**; real systemd check still to do"),
    ("A40-1", 40, "3e6a0fb", I3 % 6733991637, "start and stop could hit other processes and report success too early", "`eb84118`, `e01ec26`", "corrected; **no review of the new commit on GitHub**"),
    ("A41-1", 41, "613f256", I3 % 8214504193, "test depended on the time of day", "`187e787`", "closed, confirmed"),
    ("A42-1", 42, "ab277e8", "chat, 29 December", "four gaps in the duplicate check (A to D)", "`1eef12f`", "closed in source, confirmed"),
    ("A42-2", 42, "1eef12f", "found by the author", "order without a symbol counted as correct", "`a8a53fe`", "closed, confirmed"),
    ("A44-1", 44, "4c15328", PR % (44, 6557230864), "C1: other rules of the update tool not evaluated", "`f4eebb8`", "closed in source; C1 needs its own approval"),
    ("A44-2", 44, "4c15328", PR % (44, 6557230864), "C0: missing answers read as root", "`f4eebb8`", "closed in source"),
    ("A44-3", 44, "4c15328", PR % (44, 6557230864), "C: any listener on 4002 counted as the gateway", "`f4eebb8`", "closed in source; C needs its own approval"),
    ("A44-4", 44, "f4eebb8", PR % (44, 6558803363), "separators and bare ports misread", "`5dd7d21`", "**withdrawn** by the reviewer: not in the published files"),
    ("A44-5", 44, "5dd7d21", "independent run 52831356388", "two tests depended on the host's cron folder", "`2e4082e` (tests only)", "corrected; not run independently yet"),
    ("A45-1", 45, "cc1e637", PR % (45, 6557240999), "is the fallback policy reachable from running code?", "`08bb844`", "closed, confirmed"),
    ("A46-1", 46, "3ef93e0", PR % (46, 6557241650), "end of a request without a time; company list without proof", "`31ebed8`", "closed in source; the provider was never asked"),
    ("A47-1", 47, "f4de57c", PR % (47, 6557241292), "restore under constant writing, interruption, full disk not proven", "`f9bca78`", "closed in source"),
    ("A47-2", 47, "8d58d0c", PR % (47, 6558819702), "incomplete backup counted as healthy", "`cfc0e75`, `2e7212d`", "closed in source, confirmed"),
    ("A49-1", 49, "79f3858", PR % (49, 6562117644), "five points: complete calendar, daily setup evidence, unattended days, universe, statistics", "`4a93f28`, `508c7a7`", "closed in source; seven owner decisions open"),
    ("A49-2", 49, "508c7a7", PR % (49, 6564742645), "a wrong closed day could hide a failure; modelled costs looked observed", "`6e5e3ba`", "closed in source, confirmed"),
    ("A51-1", 51, "b9da4c6", PR % (51, 6566566010), "one old index list cannot show a company that came and went", "red `095139a`, fix `531f139`", "closed in source, confirmed"),
    ("A51-2", 51, "531f139", PR % (51, 6567321956), "the readiness check does not have to use the new proof", "red `981ce71`, fix `b987e7c`", "corrected; **new commit not reviewed yet**; no real data"),
    ("A53-1", 53, "72e5fcd", PR % (53, 6566566332), "opposite holdings at two brokers cancelled to zero", "red `11416a3`, fix `d4e2ce9`", "closed in source, confirmed"),
    ("A53-2", 53, "72e5fcd", PR % (53, 6566566332), "different companies with the same short name merged", "red `11416a3`, fix `d4e2ce9`", "closed in source, confirmed"),
    ("A53-3", 53, "d4e2ce9", PR % (53, 6567322346), "group limit used net amounts", "red `83b7f4b`, fix `2088bc7`", "corrected; **new commit not reviewed yet**"),
    ("A54-1", 54, "0c74485", PR % (54, 6566566692), "one permission usable for two orders", "red `08281de`, fix `a218206`", "closed in source, confirmed"),
    ("A54-2", 54, "a218206", PR % (54, 6567322724), "two approved orders can break a limit together; real legs; breakdown", "red `c60f31d`, fix `1b7e4e6`", "answered; led to A54-3 and A54-4"),
    ("A54-3", 54, "1b7e4e6", CHAT, "60 seconds of not being seen freed the room of an order that could still arrive", "red `1ac3dc5`, fix `1949864`", "corrected; **new commit not reviewed yet**"),
    ("A54-4", 54, "1b7e4e6", CHAT, "shares that were there before counted as proof of a new order", "red `1ac3dc5`, fix `1949864`", "corrected; **new commit not reviewed yet**"),
    ("A55-1", 55, "963bb89 (main)", "found by the author, confirmed by the review of 31 December", "M14 subtracts short positions from the capital in use", "proposal only", "**open on main**: protected file, needs the owner's approval"),
    ("A55-2", 55, "a1ec1e0", CHAT, "nothing stops the paper gateway from being accepted while a short position exists", "`de0f95d`, `da30c59`", "check built; **not reviewed, never run**"),
    ("A54-5", 54, "6a78e50", PR % (54, 6576856341), "the release believed the caller: who allows it, that the sender has ended, when the broker was asked", "red `5ff9523`, fix `ef15d6d`", "corrected in source, confirmed by targeted review"),
    ("A54-6", 54, "6a78e50", "found by the author", "the gateway lists executions only since midnight, so a look on the next day cannot see an order that was filled", "fix `ef15d6d`: the number of shares must be the one from before the order", "corrected in source, confirmed by targeted review"),
    ("A55-3", 55, "da30c59", PR % (55, 6576856545), "any address in the form of a comment counted as the operator's approval", "red `7cad759`, fix `25184b3`: signature of the operator, one run", "corrected in source, confirmed by targeted review; never run; the operator's key does not exist yet"),
    ("A55-4", 55, "da30c59", PR % (55, 6576856545), "working orders were not looked at", "red `7cad759`, fix `25184b3`", "corrected in source, confirmed by targeted review; never run"),
    ("W-1", 0, "4072a2a", I3 % 8260817047, "workflow text: a run could cancel another one", "`independent-suite.yml.example`", "corrected, confirmed in source; one new run may be requested, **not approved**"),
    ("W-2", 0, "4072a2a", I3 % 8260817047, "workflow text: `run_attempt == 1` does not stop a new run after another push", "only opening a pull request starts it; job \"gate\" refuses if there was any run besides the known one", "corrected, confirmed in source; one new run may be requested, **not approved**"),
    ("A50-1", 50, "2b8b31a", "author's reading", "`engine.py` lines 338-343, 653-655, 693-695, 724-726: **a limit of 0 in the policy means \"no limit\"**, and 0 is the default for capital, positions and daily loss", "#56: loop gate `a80a79c`, `024f8af`, `set_limits.py`; `engine.patch.txt`", "reviewed: finding confirmed. Loop corrected, then R56-7; engine: proposal only, protected, then R56-2"),
    ("A50-2", 50, "2b8b31a", "author's reading", "the drawdown limit never works for `ibkr_paper`: no reader delivers the account's value, and unknown is stored as 0 (`ingest_exposure.py` line 271)", "#56: the loop's own limit `a80a79c`", "reviewed: finding confirmed. Loop: see R56-1. M14's own protection: `m14_drawdown.patch.txt` of #56, **proposal only**, protected, **not reviewed yet**. Required before 19 January"),
    ("A50-3", 50, "2b8b31a", "author's reading", "`risk_gate.py` lines 196-222: the market is checked, then the refresh may take up to 210 s, then the order goes out. The session can be over by then; the price is not checked again either", "#56: `a80a79c`", "corrected, confirmed in source"),
    ("A50-4", 50, "2b8b31a", "author's reading", "`ibkr_adapter.py` line 333: a look within 12 hours counts as complete, but the gateway lists executions only since midnight. An order that was filled and closed before midnight is then written down as never sent", "#56: `a80a79c`", "corrected, direction confirmed in source; then R56-3. Which midnight counts is measured in B6a"),
    ("A50-5", 50, "2b8b31a", "author's reading", "`dashboard/app.py` `_write_env`: a line break in the Telegram token or the password writes any other setting into `.env`, also `IBKR_LIVE_CONFIRMED=yes`", "#56: `dashboard.patch.txt`", "finding and direction of the proposal confirmed. **Proposal only**, protected. Do not use the Telegram settings"),
    ("A50-6", 50, "2b8b31a", "author's reading", "`dashboard/app.py` `save_password`: with a password hash in place the button says \"saved\", the old password stays valid, and the new one is stored readable", "#56: `dashboard.patch.txt`", "finding and direction of the proposal confirmed. **Proposal only**, protected. Do not use the button"),
    ("A50-7", 50, "2b8b31a", "author's reading", "`dashboard/app.py` line 2292: news headlines are put into the page as code. A prepared headline could act with the operator's session", "#56: `dashboard.patch.txt`", "finding confirmed; then R56-5. **Proposal only**, protected. Do not use the sentiment test"),
    ("A50-8", 50, "2b8b31a", "author's reading", "`dashboard/app.py` `_baReadForm`, lines 3810-3854: the page \"Broker Allocation\" does not send the D0 lanes, which the server demands. **Every save is refused: limits and the kill switches of that page.** No other tool sets the limits", "#56: `dashboard.patch.txt`, `set_limits.py`", "confirmed by the review; then R56-4 and R56-7. Also on main. Page: proposal only, protected"),
    ("A50-9", 50, "2b8b31a", "author's reading", "`dashboard/app.py` `act`, lines 1268-1288: Start, Stop and Restart show \"Done.\" whatever the server answered, also when a stop failed", "#56: `dashboard.patch.txt`", "confirmed by the review. Also on main. Proposal only, protected"),
    ('R56-1', 56, "024f8af", PR % (56, 6579680756), 'the stop at 10 percent was not permanent: after a recovery trading went on, and a test of mine said that this was right. A new journal forgot the highest value', 'red `9e152c6`, fix `b436b94`; `risk_halt.py`, `permanent_stop.py`', 'corrected, reviewed at `20d83d8`: then R56b-1, R56b-2. **Last version not reviewed yet**'),
    ('R56-2', 56, "024f8af", PR % (56, 6579680756), 'the proposal for M14 still allowed a trade with a daily loss limit of 0', 'red `9e152c6`, fix `b436b94` (`engine.patch.txt`: one gate for all mandatory limits, paper and live)', '**proposal only**, protected; corrected version reviewed at `20d83d8`: zero limits confirmed by 44 own assertions of the reviewer; then the inclusive daily loss, R56b-4. **Last version not reviewed yet**'),
    ('R56-3', 56, "024f8af", PR % (56, 6579680756), 'a gateway zone that is not set counted as UTC', 'red `9e152c6`, fix `b436b94`', 'corrected, reviewed at `20d83d8`: offline direction confirmed by the review; the real zone is measured in B6a. **Last version not reviewed yet**'),
    ('R56-4', 56, "024f8af", PR % (56, 6579680756), 'the proposal for the dashboard could replace a damaged policy by the defaults', 'red `9e152c6`, fix `b436b94` (`dashboard.patch.txt`: one transaction on the stored text)', '**proposal only**, protected; corrected version reviewed at `20d83d8`: then tested together with the signature, M14 and the loop (`InsideTheWholeWay`). **Last version not reviewed yet**'),
    ('R56-5', 56, "024f8af", PR % (56, 6579680756), 'not everything that reaches the page was escaped', 'red `9e152c6`, fix `b436b94` (`dashboard.patch.txt`; scan of all scripts and a run of the whole page with hostile answers)', '**proposal only**, protected; corrected version reviewed at `20d83d8`: then R56b-3 (unknown values). **Last version not reviewed yet**'),
    ('R56-6', 56, "024f8af", PR % (56, 6579680756), 'a market order has no highest price, so the amount allowed by M14 could be exceeded', 'red `9e152c6`, fix `b436b94`: limit order', 'corrected, reviewed at `20d83d8`: limit confirmed by the review; then R56b-1. **Last version not reviewed yet**'),
    ('R56-7', 56, "024f8af", PR % (56, 6579680756), "the limits could be set without the operator's signature and had no ceiling; they also apply to live", 'red `9e152c6`, fix `b436b94`; `limits.py`, `set_limits.py`, `check_limits.py`', 'corrected, reviewed at `20d83d8`: then the whole life of an approval tested; the signature is checked by the loop, not by M14. **Last version not reviewed yet**'),
    ('R56-8', 56, "024f8af", PR % (56, 6579680756), 'a day with a drawdown stop counted as a good day', 'red `9e152c6`, fix `b436b94`; `day_rule.py`', 'corrected, reviewed at `20d83d8`: day of the stop confirmed by the review; then R56b-3. **Last version not reviewed yet**'),
    ("A50-10", 50, "2b8b31a", "author's reading, 1 January 2027", "`bot/monitoring/alarms.py` `evaluate`: an alarm raised as a warning keeps that severity when it becomes critical (disk below 2 GiB, no backup for 50 hours). No new message, no latch, and the day rule does not see it", "#56: red `c1d68f2`, fix `3bb5d9c`", "corrected; confirmed by the reviewer's own offline check at `20d83d8`. Also on main, where it is **open**"),
    ("R56b-1", 56, "20d83d8", PR % (56, 6587312652), "a purchase that waited at the broker when trading stopped for good stayed there and could still be filled, also in part", "red `e4047ee`, fix `d912555` (`scheduler.py` `_withdraw`, `ibkr_adapter.py` `withdraw_entry`)", "corrected offline, **not reviewed yet**. The gateway's treatment of the exits after a part fill is not measured"),
    ("R56b-2", 56, "20d83d8", PR % (56, 6587312652), "a restored or older journal traded again", "red `e4047ee`, fix `d912555` (`stop_witness.py`, `backup.py restore`, runbook)", "corrected, **not reviewed yet**. Not visible: the whole server put back"),
    ("R56b-3", 56, "20d83d8", PR % (56, 6587312652), "status and days: the monitor asked the last scan and called nothing OK; an alarm counted from its warning; days during a stop could count; the page showed unknown as 0 and OK", "red `e4047ee`, fix `d912555`; page: `dashboard.patch.txt`", "corrected, **not reviewed yet**; the page is a proposal only"),
    ("R56b-4", 56, "20d83d8", PR % (56, 6587312652), "a loss equal to the daily limit still allowed trades, and the day counted", "red `e4047ee`, fix `d912555`; M14: `engine.patch.txt`", "day rule corrected, M14 proposal only, **not reviewed yet**. Whether such a day sets the 20 back to zero: **open**, the operator decides"),
    ("R56b-5", 56, "20d83d8", PR % (56, 6587312652), "M14 needs its own working drawdown protection before paper trading", "red `e4047ee`, proposal `f8898ff`, last version at the head (`m14_drawdown.patch.txt`, nine protected files, one of them new)", "**proposal only**, **not reviewed yet**"),
    ("A50-11", 50, "2b8b31a", "author's tests, 2 January 2027", "`scheduler.py`: a purchase filled in two steps was read only from its last step. Its closing looked larger than the purchase, late fees were never settled. Impossible with one share", "#56: fix `d912555`, test in `test_m21_second_review.py`", "corrected, **not reviewed yet**. Also on main"),
    ("A50-12", 50, "2b8b31a", "author's reading, 2 January 2027", "`bot/paper_loop_d2/lock.py`: two starters that both find a leftover lock can both hold it; a leftover lock whose process number belongs to another program now blocks the loop for good", "#56: red `d3b7fcf`, fix `86c5269`", "corrected, **not reviewed yet**. Also on main"),
    ("A50-13", 50, "2b8b31a", "author's reading, 2 January 2027", "`tools/paper_loop/paper_live_isolation.py`: `restrict-routing` and above all `restore-routing`, which can bring back a route to live, accept the address of a GitHub comment as approval. An address proves nothing. Comes from #45", "none yet", "**open**. Do not use `restore-routing`. Needs the operator's signature like the other tools"),
    ("A00-1", 0, "963bb89 (main)", "found by the author", "`bot/heartbeat.py`: a late write can replace a newer one; `test_m15_2_health` can fail by chance", "none", "**open on main**: protected file, needs the owner's approval"),
]

# What ran on the server, by the owner's approval. Output seen by the reviewer, files not executed by him.
SERVER = {
    34: "`76179fa`: read-only checks, once, 29 December (containment 0, precheck 3, inventory 0, time zone 3). `f44ca2f`: containment check before and after the merges of 7 November",
    44: "`b5245d0`: approval A, once, 29 December (3 / 3 / 3, no error output). `f4eebb8`: **B and C0, once each, 31 December, both exit 0** ([evidence](https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-8261641351)). C1, C never ran",
}

# The author's own complete runs of the test suite in a fresh copy. NOT independent evidence. (commit, modules, failed)
AUTHOR = {34: ("76179fa", 130, 0), 36: ("dc39c2e", 136, 0), 37: ("2b51d66", 137, 0), 38: ("f09543b", 138, 0), 39: ("b3207fd", 139, 0), 40: ("5f23352", 140, 0), 41: ("187e787", 142, 0), 42: ("a8a53fe", 143, 0),
          44: ("5dd7d21", 131, 0), 45: ("08bb844", 144, 0), 46: ("31ebed8", 136, 0), 47: ("2e7212d", 144, 0), 49: ("6e5e3ba", 145, 0), 50: ("2b8b31a", 150, 0), 51: ("b987e7c", 138, 0), 53: ("2088bc7", 136, 0),
          54: ("9889006", 146, 0), 55: ("25184b3", 137, 0), 56: ("6b1880a", 155, 0)}

# What to read first: the closer a file is to orders, limits and keys, the earlier. (name, pattern)
ORDER = [
    ("1. Limits and risk data", r"bot/risk_authority/|bot/paper_loop_d2/risk_|_protected_baselines|tools/ingest_risk_state"),
    ("2. Order loop, journal, start and stop", r"bot/paper_loop_d2/|tools/paper_loop/|dashboard/"),
    ("3. Monitoring and services", r"bot/monitoring/|tools/monitoring/|infra/|tools/operations/|tools/signal_scoring/"),
    ("4. Scripts for the server", r"docs/runbooks/.*\.(sh|py)$"),
    ("5. Not connected: scanner gate, research, data", r"bot/scanner_risk/|research/|tools/historical_data/|docs/research/.*patch"),
    ("6. Tests", r"test_"),
    ("7. Documents", r".*\.md$"),
]

# The author's own complete reading. NOT independent: it changes no state A to D. (commit, {file: lines read, what was not read})
AUTHOR_READ = ("2b8b31a8b149c218b66dfc43532894518d70de72", {
    "_protected_baselines.py": ("1-191 of 191", "", "The texts say PENDING although the guard already lets the files pass. A green guard is therefore no proof of approval."),
    "bot/paper_loop_d2/journal.py": ("1-448 of 448", "", "nothing found"),
    "bot/paper_loop_d2/risk_gate.py": ("1-236 of 236", "", "A50-3"),
    "bot/paper_loop_d2/risk_refresh.py": ("1-139 of 139", "", "A50-3"),
    "bot/risk_authority/engine.py": ("1-1005 of 1005", "", "A50-1, A50-2. Also: the comment at line 794 speaks of three fresh readings, the code asks for one; `leverage` is recorded but no gate looks at it (the eToro path refuses anything but 1 elsewhere)"),
    "bot/risk_authority/ibkr_paper_pnl_reader.py": ("1-511 of 511", "", "nothing new. Counts realised losses only, as M14 is built"),
    "bot/risk_authority/snapshot.py": ("1-310 of 310", "", "A50-2: an empty number is read as 0 (lines 181-190)"),
    "tools/ingest_risk_state.py": ("1-287 of 287", "", "nothing found"),
    "tools/paper_loop/m21_1extra_d2_3_scheduler.py": ("1-326 of 326", "", "nothing found in the file; A50-4 concerns the adapter it builds"),
    "dashboard/app.py": ("1-6366 of 6366; the page itself (251-4062) on 31 December, evening", "", "A50-5 to A50-9. Also: line 5732 uses a name that does not exist, so a database error gives a plain error page; an unreadable kill switch is shown as \"off\" in `/api/health`; an unknown drawdown is shown as 0.00%; without a snapshot the page says \"Risk Status: OK\"; the server's kill switch has no button; the chart library comes from another server without a checksum"),
})

# More files read completely by the author, same commit. {file: (lines, result)}
AUTHOR_READ_MORE = ("2b8b31a8b149c218b66dfc43532894518d70de72", {
    "bot/monitoring/alarms.py": ("1-227 of 227", "**A50-10**"),
    "bot/monitoring/broker_orders.py": ("1-164 of 164", "nothing found"),
    "bot/monitoring/checks.py": ("1-197 of 197", "nothing found"),
    "bot/monitoring/data_states.py": ("1-62 of 62", "nothing found"),
    "bot/monitoring/host.py": ("1-52 of 52", "nothing found in the file; its two levels of severity are what A50-10 loses"),
    "bot/monitoring/probe.py": ("1-53 of 53", "nothing found"),
    "bot/monitoring/risk_data.py": ("1-55 of 55", "nothing found"),
    "tools/monitoring/run_checks.py": ("1-249 of 249", "nothing found"),
    "tools/operations/daily.py": ("1-199 of 199", "nothing found. On a holiday the summary names the holiday itself, not the last trading day"),
    "infra/systemd/install_paper_units.sh": ("1-205 of 205", "nothing that could start something. A service that is just running answers \"activating\", not \"active\": the first check lets it pass, the last one finds it and rolls back"),
    "infra/systemd/algo-paper-*.service, *.timer, infra/logrotate/algo-paper": ("all", "nothing found"),
    "tools/operations/backup.py": ("all 427, in the version of #56 (2 January)", "nothing found in the file; what it gives back could trade again: R56b-2"),
    "tools/operations/day_rule.py": ("all 463, in the version of #56 (2 January)", "R56-8, R56b-3, R56b-4"),
    "tools/operations/day_evidence.py": ("1-330 of 330 (2 January)", "nothing found. Installed packages are compared by their own lists of files, not by reading every file again"),
    "tools/operations/result_plan.py": ("1-161 of 161 (2 January)", "nothing found"),
    "tools/operations/market_calendar.py": ("1-99 of 99 (2 January)", "nothing found"),
    "tools/monitoring/broker_orders_reader.py": ("1-159 of 159 (2 January)", "nothing found"),
    "bot/paper_loop_d2/broker_port.py": ("all 442, in the version of #56 (2 January)", "nothing found in the file"),
    "bot/paper_loop_d2/sim_broker.py": ("all 393, in the version of #56 (2 January)", "knew no part fill, so no test could ask for one: R56b-1, A50-11"),
    "bot/paper_loop_d2/lock.py": ("1-149 of 149 (2 January)", "**A50-12**"),
    "bot/paper_loop_d2/candidates.py, gates.py, lifecycle.py, state.py": ("all (2 January)", "nothing found. `lifecycle.py` closes the whole position of a symbol in an emergency; only the older supervised proof uses it, not the loop"),
    "bot/candidate_ledger/: all seven files": ("all (2 January)", "an order that the loop withdraws was called \"not accepted\": corrected in #56. The label WIN or LOSS is set once, before the fees are final if they come late; the journal has the final result. The ledger is off by default"),
    "tools/paper_loop/paper_live_isolation.py": ("1-228 of 228 (2 January)", "**A50-13**"),
    "tools/paper_loop/context_audit.py, loop_journal_setup.py": ("all (2 January)", "nothing found"),
    "docs/runbooks/a2/: a2_containment.sh, a2_precheck.sh, a2_deploy.sh, a2_rollback_code.sh, a2_alpaca_keys.sh, a2_dashboard_password.sh": ("all (2 January)", "nothing found that stops Gate A-2. The approval is an address here too; it records the approval and does not prove it (compare A50-13)"),
    "infra/systemd/algo-paper-*.service and .timer: all six": ("all (2 January)", "nothing found"),
    "bot/risk_authority/ingest_exposure.py, ingest_ibkr_exposure.py, exposure_reading.py, tools/ingest_exposure_state.py": ("all", "A50-2 in detail: no reader for the account's value, the highest value is kept per day only, an unknown drawdown is stored as 0"),
})

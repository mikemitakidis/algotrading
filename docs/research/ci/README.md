# Research CI: inactive by design (E09)

`research-offline-ci.yml.example` is a ready-to-review GitHub Actions definition that runs all eight offline research suites (foundation, integrity, evidence, mllab, genome, data, agents, six-lane integration) and the guards (M17/M18 G10 hygiene, hygiene suite, quarantine, C5b, C5a) on pull requests touching `research/`. It is deliberately **not** in `.github/workflows/`, so it never runs. `test_m21_research_data` checks that every `test_m21_research_*.py` present in the tree is listed (comprehensive audit, PR #8: the agents and integration suites were missing).

Not yet verified: the example's install step (`pip install -r requirements.txt` plus `scipy lightgbm catboost`) has not been executed on a clean runner. Locally, the suites run under the production pins (Python 3.12.3, NumPy 1.26.4) without LightGBM/CatBoost, whose models are then skipped; that must be checked when E09 activation is approved.

Design rules:

- **Least privilege:** `permissions: contents: read`, `persist-credentials: false`, no secrets referenced, and broker variables forced empty.
- **No side effects:** no deployment, no artefact publishing, no PR comments, no scheduled triggers.
- **Pinned production requirements plus research extras.** This also closes an open verification item: the research suites have so far run locally on numpy 2.5 and Python 3.13, while `requirements.txt` pins numpy 1.26.4.

To enable it, the operator approves, then a reviewed PR moves the file to `.github/workflows/research-offline-ci.yml`. Any broader permission (writes, secrets, schedules, self-hosted runners) needs a separate approval.

## One independent run of the complete suite (inactive, waits for approval)

`independent-suite.yml.example` runs the **complete** test suite once on GitHub's own machines, for every open branch with code, and for the combined branch.
**Why:** so far every full run was made by the author of the code. ChatGPT cannot clone the repository. A GitHub run gives a public log that anybody can check.

| | |
|---|---|
| Access | read-only; no secrets, no broker, no server, no deployment |
| Cost | none for a public repository |
| Start | only a change of this one file in its own draft PR starts it. No other PR and no schedule ever does |
| Tested commit | each job checks that it really has the exact commit listed |
| Result | green only with `failed=0`, exactly one module without tests, and **exactly the number of test modules listed for that commit** |

**To run it, after the operator's explicit approval:**
1. In the draft PR of branch `ci/independent-suite`: `git mv docs/research/ci/independent-suite.yml.example .github/workflows/independent-suite.yml`, then push. The run starts by itself.
   **Push nothing else to that branch afterwards:** every further push would start the run again.
2. The reviewer compares the commit list with the open PRs and reads the logs of **all 16 jobs**. The gate is passed only if every one is green. Failed, cancelled, skipped, timed out or stopped for lack of disk means **not passed**. A second try needs a new decision.
3. The PR is closed. **It is never merged,** so nothing stays switched on.

**What it shows and what not:** that the tests pass on a computer the author does not control. The tests themselves were written by the author; whether they check the right things stays a question for the review.

**Rehearsed on 30 December** as an ordinary user without administrator rights, with a fresh clone from GitHub, Python 3.12 and packages installed only from `requirements.txt`. The rehearsal found that the tests need the
complete history of the repository (`fetch-depth: 0`), and more than 5 GB of free disk (checked first). Not rehearsed: GitHub's own machines.

# The change of protected files before paper trading, as one step

**State: prepared, not made.** Every file named here is protected. The step needs (1) ChatGPT's acceptance of the five patches, (2) the owner's approval for protected files. It is made on the combined branch, before the merge, never on the server.

## Why
Four patches waited, each tested on its own copy. Applied together on `13b462b70786728c53a01b796380f0f439283077`, 14 test modules turned red:

| Modules | Why | Now |
|---|---|---|
| 8: M15.3.A, A.2, B, C, M15.5, M16, M17, C5b | guards for protected files: they refuse a change that is not recorded. Right so | the record is prepared: `guards.patch.txt` |
| `test_m14_e_engine` | 25 gates expected, there are 27 | in the same patch |
| M17 and M18 again, seen only when the step is committed | they know by name every file that may differ from `main` | in the same patch |
| 5: #55's, #56's and the two reviews' tests | they apply the patch once more, or read "today" from a file that is no longer today's | they take both contents from `_protected_transition.py`, before and after the change |

**A second point came out of it.** The tests of `engine.patch.txt` and of #55 had never seen `m14_drawdown.patch.txt`. Against all four together they were refused by its two new gates, because the tests signed no limits and gave no value of the account. That was a gap of the tests, not a fault of the program. They now ask their questions to the file with all four patches.

**And a third.** Five of the thirteen files are held by no guard at all: `dashboard_read.py`, `ingest.py`, `ingest_ibkr.py`, `ingest_etoro_exposure.py` and the new `paper_drawdown.py`. `test_m21_protected_transition.py` now holds all thirteen: each must be exactly as before or exactly as after.

## The thirteen files
`_protected_transition.py` names them with their git contents before and after. All of them are `bot/risk_authority/`, except `dashboard/app.py` and `tools/ingest_exposure_state.py`.

## The step
```bash
# on the combined branch, clean checkout
for p in docs/research/a50_protected_changes/engine.patch.txt docs/research/a50_protected_changes/m14_drawdown.patch.txt \
         docs/research/a50_protected_changes/session.patch.txt docs/research/a50_protected_changes/dashboard.patch.txt docs/research/m14_short_exposure/proposed_change.patch.txt; do git apply "$p" || break; done
python3 -B -c 'import _protected_transition as T; assert T.state() == "after", T.state()'
git add bot/risk_authority dashboard/app.py tools/ingest_exposure_state.py && git commit     # first commit: the files
sed "s/@TRANSITION_COMMIT@/$(git rev-parse HEAD)/" docs/research/protected_transition/guards.patch.txt | git apply -
git add -u && git commit                                                                      # second commit: the record
```
Then the complete suite, then the independent run of that commit.

`git apply` refuses if a file is not what the patch expects. If a patch changes after a review, `test_the_recorded_contents_are_the_patches` fails until the record is made again (`python3 _protected_transition.py`, and the contents and checksums in `guards.patch.txt`).

**The way back** before the merge: throw the two commits away. After a deployment: the release script's way back (#62).

## What the guards keep
Every guard keeps its old starting point and its full list. Nothing is taken out of a list. A file is excused only if it was exactly as recorded before **and** is exactly as recorded now. One more line in any of the thirteen files is refused (tested for each).

## Not covered
- Whether the patches are right: that is the review of #56, of #55 and, for `session.patch.txt` (A51-1, the fifth, added here), of this pull request.
- The five guards' lists are not made longer. That would be a change of the guards themselves; I propose it for after the start.

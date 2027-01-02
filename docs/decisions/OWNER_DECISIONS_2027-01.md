# Decisions of the owner, January 2027: everything in one place

**Date:** 2 January 2027. Made because the owner is not available for some days. **Nothing here is approved.** Each line can be answered with its number and "yes" or "no".
Whoever runs something on the server needs the owner's own word in that chat, or his signature. A comment on GitHub alone is no approval, because all of us write under the same account.

## The one thing that cannot wait
**The gateway must have been started by Thursday 7 January, at the very latest Friday 8.** It has to run over a weekend before it is accepted. That takes the owner about **30 minutes once**: decisions 1 and 2, pasted to Claude Code on the server.
**Without that, 19 January is not possible**, whatever else is finished. The next start is Tuesday 26 January, for which the gateway must run by Friday 15 January.

| Session | When | Time | Decisions |
|---|---|---|---|
| **A. Gateway** | by Thu 7 January | 30 minutes | 1, 2, 3 |
| **B. Server and keys** | by Fri 8 January, can be together with A | 90 minutes, half of it waiting | 4, 5, 6 |
| **C. Release** | Mon 11 to Tue 12 January | 2 hours | 8 to 12 |
| **D. Supervised trades** | Tue 12 to Fri 15 January, 14:30 to 21:00 UTC | 2 to 3 sessions | 13, 14 |
| **E. Start** | Tue 19 January, before 14:30 UTC | 1 hour, then a few minutes each trading day until 16 February | 15 |

## Session A
### 1. Preparation check of the gateway (read-only)
- **Recommended: yes**, as soon as ChatGPT has written GO for block 1.
- **Otherwise:** start without it. Then an unmet condition or an open port is found only during the start.
- **Risk:** practically none. It reads and writes only its own evidence folder.
- **Exact scope:** *"I approve one execution of block 1 (preparation check, read-only) from Issue #3, comment 8314046450, unchanged. Nothing is started."*

### 2. One start of the paper gateway (approval C)
- **Recommended: yes, only if** ChatGPT has written GO for block 2 **and** block 1 ended with `preconditions=0`, **and** port 4002 is closed (`reach=0`, or the firewall of the hosting company blocks it).
- **Otherwise:** wait. Costs the start date, nothing else.
- **Risk:** the stored password could be wrong. The script then stops the gateway at the first refusal, so the account is not locked by repeated tries. No order, no connection of our programs.
- **Exact scope:** *"I approve one execution of block 2 (one start of the paper gateway) from Issue #3, comment 8314046450, with this approval's address filled in, and the matching stop if something is wrong. Nothing else is started."*
- **Afterwards, from his own computer (Windows):** `Test-NetConnection <server> -Port 4002` must say `TcpTestSucceeded : False`.

### 3. Real-time US data for the paper account (he only looks)
- In the IBKR Client Portal: is the market data of the live account shared with the paper account?
- **If not:** share it. If there is no real-time subscription at all, one has to be bought; that is a decision about money.
- **Risk of leaving it:** the loop refuses delayed prices, so **it would never trade**.

## Session B
### 4. Deploy `main` `963bb89` to the server (A-2.2)
- **Recommended: yes, if session B happens by 8 January.** Bot off, kill switch on, before and after.
- **Alternative: leave it out** and go directly to the release of 11 January in one step. Saves half an hour, but a fault is then harder to find because everything is new at once. **If the owner has no time before 11 January, this alternative is the better one.** #62 works from either commit.
- **Risk:** small. Databases are copied first, all tests run first, a way back exists (own approval). If the gateway is running, the tests share the memory with it.
- **Exact scope:** *"I approve one execution of the block 'A-2.2' in docs/decisions/OWNER_DECISIONS_2027-01.md."*

### 5. New Alpaca paper keys (A-2.3) and 6. dashboard password (A-2.4)
- **Recommended: yes, both.** The old ones were exposed. 5 is needed for the market clock and for the pilot download.
- **He types them himself** in a root terminal, never into a chat. Claude Code must not run these two.
- **Alternative for 6:** later. Not needed for 19 January, but the old password is known to have been exposed. **Never with the button in the dashboard** (A50-6).
- **Risk:** locking himself out of the dashboard; the way back is in the plan, section 5.
- **Exact scope:** *"I approve one execution of the block 'A-2.3'"*, and separately *"… 'A-2.4'"*.

### 7. Historical data: first the lists, then the prices
**7a. Free public lists, no prices.** Needed before the pilot can be planned: which companies left the index, and when they last traded.
- **Sources found on 2 January:** for the index, [sp500_constituents](https://github.com/hanshof/sp500_constituents) and [index-constitution](https://github.com/unliftedq/index-constitution) (MIT licence); several such lists come from Wikipedia, so **two of them are not automatically two independent sources**, which has to be checked. For the last trading day: the exchanges' own notices at the SEC, Form 25-NSE, electronic [since April 2006](https://www.sec.gov/rules/delist.shtml). That one is independent of every price provider.
- **Recommended: yes.** No cost, no account, no prices. **Otherwise:** lane 2 stands still.
- **Risk:** errors in the lists. Therefore two sources and a check, and the list is reviewed before any price is loaded.
- **Exact scope:** *"I approve reading and storing these free public lists (index changes; SEC Form 25-NSE notices) for the pilot's company list. No prices, no account, no purchase."*

**7b. Pilot download of prices: not ready to be decided.** Needs 7a, the new Alpaca keys (5) and the review of the list. No cost; about 90 requests. 8 January is no longer realistic; every day later moves lane 2, **not** 19 January.

## Session C: the release
### 8. Changes of protected files (tested, not applied)
| | Patch | Files | Needed for paper trading? | Recommended |
|---|---|---|---|---|
| 8a | `engine.patch.txt`: a limit of 0 blocks; a loss equal to the limit blocks | 1 | **yes** | yes, after ChatGPT's acceptance |
| 8b | `m14_drawdown.patch.txt`: M14's own 10 percent stop, loss of the day, signed limits | 11 | **yes** | yes, after ChatGPT's acceptance |
| 8c | `dashboard.patch.txt`: five faults, and unknown is called unknown | 1 | strongly advised | yes. Without it: do not use the password button, Telegram settings, sentiment test |
| 8d | `proposed_change.patch.txt` (#55): a short position no longer frees capital | 2 | only if the account ever holds a short | yes, together with the others |
| 8e | `session.patch.txt` (#67, found on 2 January): if IBKR's lists do not arrive, M14 says "unknown" and not "0 positions" | 1, already in 8b | **yes** | yes, after ChatGPT's acceptance |

All five apply together; the whole step was made in a throwaway copy on 2 January, with the record that the guards need (#66, `docs/research/protected_transition/`). Thirteen files in all.
**Alternative to 8a and 8b:** none that keeps the promise of a working 10 percent stop in M14. The loop has its own, but both reviews ask for both.
**Scope:** will be given as exact blob numbers once the reviewed version is final.

### 8f. One more GitHub run, of the combined branch only
- **Recommended: yes**, when the final commit exists (about 8 to 10 January). The run of 2 January passed 18 of 18, but it does not contain #56 and what came after it.
- **Otherwise:** the release rests on the author's own test run only.
- **Risk:** none for the server; free of charge; one job, about 20 minutes.
- **Exact scope:** will name the exact commit. Needs a new draft pull request, closed afterwards.

### 9. Merge of the combined branch, and 10. its release on the server
- **Recommended: yes, only after** acceptance of #56, a green independent run **of exactly that commit**, and 8.
- **10 needs his signature**, made on his own computer. The script (#62) prints the text. It covers the script, the commit and the complete list of changed files.
- **Risk:** the largest change so far on the server. Everything stays switched off afterwards. The way back is built and tested, with its own signature.

### 11. The five risk limits: HIS numbers
**No recommendation for the amounts: they are his decision, and nobody fills them in for him.** They also count for the live account, which stays disabled. What he should know:

| Limit | What it does in this test | Cannot be higher than |
|---|---|---|
| one trade | the loop buys **one share**. Every stock that costs more than this is never bought | 5,000 |
| capital (broker) and capital (all) | together in use. With one trade at a time it must be at least "one trade" | 50,000 each |
| daily loss | reached or exceeded: no new trade that day, the day does not count, the unattended row begins again at 0. With one share at a time a low number is rarely reached; **too low** costs days of the test, **too high** never protects | 3,000 |
| positions | the loop holds at most one anyway | 10 |

**Form:** `--capital … --single … --daily-loss … --positions … --global-capital …`, then his signature (`set_limits.py`). The numbers in the program's help text are only an example.

### 12. Backups outside the server
| Option | For | Against |
|---|---|---|
| **a. He copies the newest backup to his own computer, after each trading week at least** | no cost, no new access to the server | he must do it; up to a week can be lost |
| **b. Automatic backup of the hosting company** | daily, whole server, no work | a small monthly cost; the same company; a whole server put back needs the checkpoint |
| c. Encrypted storage elsewhere | independent, automatic | new account, new secret on the server, more to build |

**Recommended: a and b together.** b is a decision about money: he sees the price in the console. In every case: `permanent_stop.py --checkpoint` of both records, kept on his own computer.
Also here, one approval each: first backup and drill (O1), the empty trade journal, the candidate ledger, `IBKR_GATEWAY_TZ` after it was measured.

## Session D: supervised trades
### 13. One approval for each supervised step
He has to be present. The order is in the runbook (C1 to C8). The short check before them needs his **signature** each time.
**Recommended choice on missing exits:** if the exits of an open trade are not proven to work, the loop raises the alarm, buys nothing more, and **a person decides**. Selling by itself can be considered once the real gateway's list has been seen.

### 14. Rules of the 20 days (#49), by 15 January
| | Question | Recommended | Otherwise |
|---|---|---|---|
| 1 | limits of the day rule | as written | stricter: fewer days count; looser: they prove less |
| 2 | does a login during the session end the unattended row? | yes | the row proves less |
| 3 | does a day with a planned drill count? | no | |
| 4 | the question about profit: 200 trades, modelled costs of a 5,000 dollar order | as written | any change before day 1, none after |
| 5 | which stocks | all 536, if a supervised session shows that each scan takes at most 7 minutes | a fixed random 150 |
| 6 | lowest score | from the ranks seen in the supervised sessions, by the written method | 60 would probably mean no trades |
| 7 | at least 5 completed trades | yes | |
| – | daily loss limit | **decided on 2 January** | |

Also by 15 January: allow only paper as a route for orders (recommended: yes). Critical alarms by Telegram are optional and need a separate bot key.

## Session E
### 15. Registration and start
Registration posted before 14:30 UTC on 19 January, then the monitor, then the loop. **Every trading day until 16 February he runs one command before the US open** (at most 8 hours each) and, once a week outside US hours, allows a restart of the gateway. **If he cannot do this every day, a later start is better**: a missed day does not count.

## Blocks
<details><summary>A-2.2: deploy main. Claude Code on the server may run it</summary>

```bash
(
C=2b8b31a8b149c218b66dfc43532894518d70de72; D=/root/algo-trader-runbooks/${C:0:12}
[ "$(id -u)" = 0 ] && install -d -m 0700 "$D" && cd "$D" || { echo "STOP: not root, or no folder"; exit 1; }
for f in a2_containment.sh a2_deploy.sh capture.sh; do curl -fsSL -o "$f" "https://raw.githubusercontent.com/mikemitakidis/algotrading/$C/docs/runbooks/a2/$f" || { echo "STOP: download of $f failed"; exit 1; }; done
sha256sum --strict -c - <<'SUMS' || { echo "STOP: CHECKSUM MISMATCH. Nothing was run."; exit 1; }
8e64a183f8ec1cbe0e72f037cf24c3307666babcdb9ad7676ddbf2fef43f5233  a2_containment.sh
4d0b20dd76b52459761a2f8e38dd0facba69f6bb7e04b4ac5d3afcca01569645  a2_deploy.sh
950df239552a543de7286b3484963b4d88eba2a85bf3b2295e3ca08029e0223f  capture.sh
SUMS
export A2_APPROVAL_REF='<URL of this approval on Issue #3>'
bash capture.sh a2_deploy bash "$D/a2_deploy.sh"; echo "a2_deploy_exit=$?"
)
```
Good: `GATE A-2 CODE DEPLOYMENT DONE` and `a2_deploy_exit=0`. About 30 minutes.
</details>

<details><summary>A-2.3: Alpaca paper keys. Only the owner, in his own root terminal</summary>

```bash
(
C=2b8b31a8b149c218b66dfc43532894518d70de72; D=/root/algo-trader-runbooks/${C:0:12}
[ "$(id -u)" = 0 ] && install -d -m 0700 "$D" && cd "$D" || { echo "STOP: not root, or no folder"; exit 1; }
for f in a2_containment.sh a2_alpaca_keys.sh; do curl -fsSL -o "$f" "https://raw.githubusercontent.com/mikemitakidis/algotrading/$C/docs/runbooks/a2/$f" || { echo "STOP: download of $f failed"; exit 1; }; done
sha256sum --strict -c - <<'SUMS' || { echo "STOP: CHECKSUM MISMATCH. Nothing was run."; exit 1; }
8e64a183f8ec1cbe0e72f037cf24c3307666babcdb9ad7676ddbf2fef43f5233  a2_containment.sh
6d9237b7860f336efbb512cff333c379548f87a4feacb1880bcf092ec8173362  a2_alpaca_keys.sh
SUMS
export A2_APPROVAL_REF='<URL of this approval on Issue #3>'
bash "$D/a2_alpaca_keys.sh"; echo "exit=$?"
)
```
Good: `A-2.3 ALPACA PAPER KEYS DONE`. Requires A-2.2 or the present commit.
</details>

<details><summary>A-2.4: dashboard password. Only the owner, in his own root terminal</summary>

```bash
(
C=2b8b31a8b149c218b66dfc43532894518d70de72; D=/root/algo-trader-runbooks/${C:0:12}
[ "$(id -u)" = 0 ] && install -d -m 0700 "$D" && cd "$D" || { echo "STOP: not root, or no folder"; exit 1; }
for f in a2_containment.sh a2_dashboard_password.sh; do curl -fsSL -o "$f" "https://raw.githubusercontent.com/mikemitakidis/algotrading/$C/docs/runbooks/a2/$f" || { echo "STOP: download of $f failed"; exit 1; }; done
sha256sum --strict -c - <<'SUMS' || { echo "STOP: CHECKSUM MISMATCH. Nothing was run."; exit 1; }
8e64a183f8ec1cbe0e72f037cf24c3307666babcdb9ad7676ddbf2fef43f5233  a2_containment.sh
ab78a574209ad64d5e6da338410f40f7a752a74a12ad2574be16e0831ee22b62  a2_dashboard_password.sh
SUMS
export A2_APPROVAL_REF='<URL of this approval on Issue #3>' A2_ROTATE_SESSION_KEY=yes
bash "$D/a2_dashboard_password.sh"; echo "exit=$?"
)
```
Then sign in with the new password and the code from Google Authenticator.
</details>

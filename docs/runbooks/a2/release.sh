#!/usr/bin/env bash
# Puts ONE reviewed release on /opt/algo-trader and restarts the DASHBOARD once, or takes it back. NOT APPROVED, NEVER RUN ON THE SERVER.
#   bash release.sh text deploy|rollback NUMBER FROM UNTIL > approval.txt       the exact text for the operator to sign (times like 2027-01-11T12:00:00Z)
#   RELEASE_APPROVAL=approval.txt bash release.sh deploy                         needs approval.txt.sig next to it
#   RELEASE_APPROVAL=approval.txt bash release.sh rollback
# Why another script: a2_deploy.sh is made for one commit and refuses, rightly, every change of the dashboard, of infra and of other guarded files. The paper
# release changes them on purpose. So here the COMPLETE list of changed files is fixed in release.txt, and one file more or less stops everything.
# release.txt, next to this script, five lines:   from=<commit>  to=<commit>  tree=<tree of to>  modules=<number of test modules>
#   changed=<sha256 of: git diff --name-status --no-renames FROM TO>
# The signature covers this script, release.txt, the containment check and operator_approval.py. It counts once.
# It never runs deploy.sh, sync.sh, rollback.sh or pip, never starts the bot, the paper services or the gateway, never touches .env, the kill switch or a
# broker, and changes no database. Nothing is retried or taken back by itself.
# Exit 0 = done; 2 = stopped before any change; 3 = stopped after the code changed.
set -uo pipefail
export LC_ALL=C
APP=/opt/algo-trader
STORE=/var/lib/algo-trader/releases
TESTS=/var/tmp
USED=/root/algo-trader-evidence/approvals_used
DU=algo-trader-dashboard.service
QUIET="algo-trader.service algo-paper-loop.service algo-paper-loop.timer algo-paper-monitor.service algo-paper-monitor.timer algo-paper-daily.service algo-paper-daily.timer"
HERE=$(cd "$(dirname "$0")" && pwd)
PY=$APP/venv/bin/python3
MODE=${1:-}
CHANGED= LOCKED= SNAP= TESTDIR=
early() { echo "STOP: $*. Nothing was changed."; exit 2; }
stop() { echo "STOP: $*"; [ -n "$CHANGED" ] && exit 3; exit 2; }
value() { sed -nE "s/^$1=([0-9a-f]+)\$/\1/p" "$HERE/release.txt"; }

[ -f "$HERE/release.txt" ] && [ "$(grep -cvE '^(from|to)=[0-9a-f]{40}$|^tree=[0-9a-f]{40}$|^modules=[0-9]{2,4}$|^changed=[0-9a-f]{64}$' "$HERE/release.txt")" = 0 ] && [ "$(cut -d= -f1 "$HERE/release.txt" | sort | tr '\n' ' ')" = "changed from modules to tree " ] \
  || early "release.txt is missing or not in the expected form"
FROM=$(value from) TO=$(value to) TREE=$(value tree) MODULES=$(value modules) LIST=$(value changed)
[ "$FROM" != "$TO" ] || early "a release from a commit to itself"

approval() {     # text <step> <number> <from> <until>   |   check <step>
  /usr/bin/python3 -I -B - "$HERE" "$USED" "$@" <<'PYA'
import hashlib, importlib.util, os, sys
here, used, what, step, *rest = sys.argv[1:]
spec = importlib.util.spec_from_file_location("oa", os.path.join(here, "operator_approval.py")); oa = importlib.util.module_from_spec(spec); spec.loader.exec_module(oa)
subject = {"sha256-" + n.replace(".", "-"): hashlib.sha256(open(os.path.join(here, n), "rb").read()).hexdigest() for n in ("release.sh", "release.txt", "a2_containment.sh", "operator_approval.py")}
try:
    if what == "text":
        sys.stdout.write(oa.text("release_" + step, *rest, subject))
    else:
        oa.use_once(used, oa.check(os.environ.get("RELEASE_APPROVAL", ""), step="release_" + step, subject=subject))
        print("approval: the operator's signature for exactly this step, used now")
except oa.NotApproved as e:
    print("approval: %s" % e, file=sys.stderr if what == "text" else sys.stdout); sys.exit(2)
PYA
}
case "$MODE" in
text) case "${2:-}" in deploy|rollback) ;; *) early "usage: text deploy|rollback NUMBER FROM UNTIL";; esac; [ $# = 5 ] || early "usage: text deploy|rollback NUMBER FROM UNTIL"; approval text "$2" "$3" "$4" "$5"; exit;;
deploy|rollback) ;;
*) early "usage: text | deploy | rollback";;
esac

report() {
  rc=$?
  echo "----- STATE AT EXIT (exit=$rc) -----"
  echo "head=$(git -C "$APP" rev-parse --short=12 HEAD 2>&1) tracked_changes=$(git -C "$APP" status --porcelain --untracked-files=no 2>/dev/null | wc -l) dashboard=$(systemctl is-active $DU 2>&1) bot=$(systemctl is-enabled algo-trader.service 2>&1)/$(systemctl is-active algo-trader.service 2>&1)"
  [ -n "$SNAP" ] && echo "kept: $SNAP"
  [ -n "$TESTDIR" ] && rm -rf -- "$TESTDIR"
  [ -n "$LOCKED" ] && rmdir "$STORE/lock" 2>/dev/null
  case "$rc" in 0) ;; 2) echo "STOPPED BEFORE THE CODE CHANGED.";; *) echo "NOT COMPLETE. The code may have changed. Nothing was taken back by itself: a rollback needs its own signature.";; esac
}
trap report EXIT

# The reviewed containment check knows only the two commits of Gate A-2. The same text with the two commits of this release, and no other difference.
contained() {
  local t; t=$(sed -E "s/^  015d2cea927b9b4db3ee65604e0b4ebb58211e61\|963bb893c81c2482a08d78a11b1aafe98f542b51\) ;;\$/  $FROM|$TO) ;;/" "$HERE/a2_containment.sh") || return 1
  [ "$(diff <(cat "$HERE/a2_containment.sh") <(printf '%s\n' "$t") | grep -c '^>')" = 1 ] || { echo "the containment check is not the one this script knows"; return 1; }
  bash -c "$t" a2_containment.sh "$1" < /dev/null
}
quiet() { local u a; for u in $QUIET; do a=$(systemctl is-active "$u" 2>/dev/null); case "$a" in inactive|failed|unknown|"") ;; *) echo "$u is $a"; return 1;; esac; done; }
clean() { [ "$(git rev-parse HEAD)" = "$1" ] && [ -z "$(git status --porcelain --untracked-files=no)" ]; }

if [ "$MODE" = deploy ]; then A=$FROM B=$TO; else A=$TO B=$FROM; fi
echo "== release $MODE: ${A:0:12} -> ${B:0:12} at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
[ "$(id -u)" = 0 ] || stop "run as root"
mkdir -p "$STORE" && mkdir "$STORE/lock" 2>/dev/null || stop "another release holds the lock"
LOCKED=1
contained "$A" || stop "the containment check did not pass"
quiet || stop "a service of the bot is running"
cd "$APP" || stop "the program folder is missing"
clean "$A" || stop "the checkout is not ${A:0:12} without local changes"
BR=$(git symbolic-ref -q --short HEAD || echo DETACHED); case "$BR" in main|DETACHED) ;; *) stop "the checkout is on another branch";; esac
[ "$(systemctl is-active $DU)" = active ] || stop "the dashboard is not active"
PID0=$(systemctl show -p MainPID --value $DU)
PORT=$(ss -ltnpH 2>/dev/null | grep "pid=$PID0," | awk '{print $4}' | sed -E 's/.*:([0-9]+)$/\1/' | head -n1); [ -n "$PORT" ] || stop "the port of the dashboard was not found"

if [ "$MODE" = deploy ]; then
  git fetch --quiet --no-tags origin "+refs/heads/main:refs/remotes/origin/main" || stop "git fetch failed"
  git merge-base --is-ancestor "$TO" origin/main 2>/dev/null || stop "the release is not on GitHub's main"
  git merge-base --is-ancestor "$FROM" "$TO" || stop "the release does not build on the present commit"
  [ "$(git rev-parse "$TO^{tree}")" = "$TREE" ] || stop "the release has another content than reviewed"
fi
git cat-file -e "$B^{commit}" 2>/dev/null || stop "the commit to go to is not here"
[ "$(git diff --name-status --no-renames "$FROM" "$TO" | sha256sum | cut -d' ' -f1)" = "$LIST" ] || stop "the list of changed files is not the reviewed one"
git diff --quiet "$FROM" "$TO" -- requirements.txt || stop "the release needs other packages: that is no part of this script"
IN=$(git diff --name-only --diff-filter=A --no-renames "$A" "$B" | while IFS= read -r f; do [ -e "$f" ] || [ -L "$f" ] && echo "$f"; done)
[ -z "$IN" ] || stop "there are files of our own at paths the new commit brings: $(wc -l <<< "$IN")"
echo "verified: commit, content, $(git diff --name-only --no-renames "$FROM" "$TO" | wc -l) changed files as reviewed, no new packages"

SNAP=$(mktemp -d "$STORE/$(date -u +%Y%m%dT%H%M%SZ)_$MODE.XXXXXX") || stop "no folder for the copies"       # only root may look inside
stat -c '%s %Y' .env > "$SNAP/env.stat" || stop "the settings file is missing"
FREE=$(df -Pk "$STORE" | awk 'NR==2 {print $4}'); [ "$FREE" -ge $(( $(du -sk data | cut -f1) * 2 + 2097152 )) ] || stop "not enough free disk"
for db in data/*.db; do
  [ -e "$db" ] || continue
  "$PY" -I - "$db" "$SNAP/$(basename "$db")" <<'PYB' || stop "a database could not be copied"
import sqlite3, sys
s, d = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True, timeout=30), sqlite3.connect(sys.argv[2])
s.backup(d); s.close(); ok = d.execute("PRAGMA quick_check").fetchone()[0] == "ok"; d.close(); sys.exit(0 if ok else 4)
PYB
done
echo "databases copied and checked: $(find "$SNAP" -name '*.db' | wc -l)"

if [ "$MODE" = deploy ]; then
  # The complete suite of exactly this commit, with the server's own packages, in a copy, as nobody, without network, settings or real data.
  TESTDIR=$(mktemp -d "$TESTS/release_tests.XXXXXX") || stop "no folder for the tests"
  git clone --quiet --no-hardlinks --no-checkout "$APP" "$TESTDIR/r" && git -C "$TESTDIR/r" checkout --quiet --detach "$TO" && [ "$(git -C "$TESTDIR/r" rev-parse 'HEAD^{tree}')" = "$TREE" ] || stop "the copy for the tests could not be made"
  chmod 755 "$TESTDIR"; chown -R nobody "$TESTDIR/r" || stop "the copy for the tests could not be made"
  echo "tests: the complete suite, about 20 to 40 minutes"
  (cd "$TESTDIR/r" && unshare --mount --propagation private sh -c 'mount -t tmpfs -o mode=1777,size=1g tmpfs /tmp && exec runuser -u nobody -- env -i HOME=/tmp PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 OMP_NUM_THREADS=1 timeout 7200 "$0" _test_isolation.py --all' "$PY") > "$SNAP/tests.txt" 2>&1
  T=$?; grep -E '  FAIL|ISOLATED_RUN' "$SNAP/tests.txt" | tail -n 20 | cut -c1-200
  [ "$T" = 0 ] && grep -qxE "ISOLATED_RUN modules=$MODULES failed=0( no_tests=[0-9]+)? *" "$SNAP/tests.txt" || stop "the tests did not pass with the server's own packages"
  contained "$A" && quiet || stop "something changed during the tests"
fi
clean "$A" && [ "$(stat -c '%s %Y' .env)" = "$(cat "$SNAP/env.stat")" ] && [ "$(systemctl is-active $DU)" = active ] || stop "something changed meanwhile"
approval check "$MODE" || stop "not approved"           # last, so that an early stop does not use the signature up

CHANGED=1
if [ "$MODE" = deploy ] && [ "$BR" = main ]; then git merge --ff-only --quiet "$TO" || stop "git refused"; else git checkout --quiet --detach "$B" || stop "git refused"; fi
clean "$B" || stop "the checkout is not as expected"
LOG=$APP/logs/dashboard.systemd.err; L0=$(stat -c %s "$LOG" 2>/dev/null || echo 0)
systemctl restart $DU || stop "the dashboard could not be restarted"
OK=; for _ in $(seq 1 30); do
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "http://127.0.0.1:$PORT/" 2>/dev/null)
  [ "$(systemctl is-active $DU)/$c" = active/200 ] && [ "$(systemctl show -p MainPID --value $DU)" != "$PID0" ] && { OK=1; break; }; sleep 2; done
[ -n "$OK" ] || stop "the dashboard did not come back"
[ "$(tail -c +$((L0 + 1)) "$LOG" 2>/dev/null | grep -c Traceback)" = 0 ] || stop "the dashboard reports an error since the restart"
[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "http://127.0.0.1:$PORT/api/gateway/health")" = 401 ] || stop "a page behind the sign-in answered without one"
contained "$B" && quiet || stop "the containment check after the change did not pass"
[ "$(stat -c '%s %Y' .env)" = "$(cat "$SNAP/env.stat")" ] || stop "the settings file changed during the run"
echo "RELEASE $(tr a-z A-Z <<< "$MODE") DONE: ${B:0:12}; dashboard restarted; bot off; kill switch on."

#!/usr/bin/env bash
# Gate A-2 dependency correction: remove ONE unused package (pandas-ta 0.4.71b0) from the bot's virtualenv.
# CHANGES THE VPS. Run only under its own written approval:
#   A2_APPROVAL_REF='<Issue #3 approval comment URL>' bash a2_remove_pandas_ta.sh apply
#   A2_APPROVAL_REF='<same URL>'                      bash a2_remove_pandas_ta.sh rollback /root/algo-trader-deps/<stamp>
# apply:    repeats every precondition, archives the package's exact files, removes only that package, then proves that
#           nothing else changed. No package is installed, upgraded or downgraded and nothing is downloaded.
# rollback: puts the archived files back from the local archive. No Internet access and no pip.
# No service is stopped, started or restarted; no broker, database, .env or repository file is touched.
# Exit 0 = done and verified; 2 = stopped before any change; 3 = changed but not verified (the rollback command is printed).
set -uo pipefail
umask 077
APP=/opt/algo-trader
STORE=/root/algo-trader-deps
VENV=$APP/venv; PY=$VENV/bin/python3
PKG=pandas-ta; VERSION=0.4.71b0
HERE=$(cd "$(dirname "$0")" && pwd)
MODE=${1:-}; DIR=${2:-}
CHANGED=0
cd / || exit 2
stop() {
  echo "STOP: $*"
  if [ "$CHANGED" = 1 ]; then echo "The environment was changed but not verified. Undo with: bash a2_remove_pandas_ta.sh rollback $DIR"; exit 3; fi
  echo "Nothing was changed."; exit 2
}
[ "$(id -u)" = 0 ] || stop "run as root"
[[ "${A2_APPROVAL_REF:-}" =~ ^https://github\.com/mikemitakidis/algotrading/issues/3#issuecomment-[0-9]+$ ]] || stop "A2_APPROVAL_REF must be the Issue #3 approval comment"
[ -x "$PY" ] || stop "the virtualenv Python was not found"

# One line per file of the virtualenv except bytecode: hash, mode, path. `without` leaves the package's own files out.
inventory() { "$PY" -I -B - "$VENV" "$1" <<'PY'
import hashlib, os, sys
venv, what = os.path.realpath(sys.argv[1]), sys.argv[2]
own = set()
if what != "all":
    own = {l.rstrip("\n") for l in open(what, encoding="utf-8")}
for base, dirs, files in os.walk(venv):
    dirs[:] = sorted(d for d in dirs if d != "__pycache__")
    for f in sorted(files):
        p = os.path.join(base, f); r = os.path.relpath(p, venv)
        if r in own or f.endswith(".pyc"): continue
        h = os.readlink(p) if os.path.islink(p) else hashlib.sha256(open(p, "rb").read()).hexdigest()
        print("%s %o %s" % (h, os.lstat(p).st_mode & 0o7777, r))
PY
}
packages() { "$PY" -I -B -c 'import importlib.metadata as m
print("\n".join(sorted("%s==%s" % (d.metadata["Name"], d.version) for d in m.distributions())))'; }
contained() {   # Gate A-0: the bot stays off and the kill switch stays on
  [ "$(systemctl is-enabled algo-trader.service 2>/dev/null)/$(systemctl is-active algo-trader.service 2>/dev/null)" = disabled/inactive ] || return 1
  "$PY" -I -B -c 'import json, sys; sys.exit(json.load(open(sys.argv[1])).get("active") is not True)' "$APP/data/kill_switch.json" 2>/dev/null
}
dash() { systemctl show algo-trader-dashboard.service -p MainPID,ActiveState,NRestarts --no-pager 2>/dev/null; }

case "$MODE" in
apply)
  contained || stop "Gate A-0 containment is not in place"
  [ "$(packages | grep -ixE 'pandas[-_.]ta==.*' )" = "$PKG==$VERSION" ] || stop "$PKG $VERSION is not the installed version (already removed or different)"
  OUT=$("$PY" -I -B "$HERE/a2_dependency_check.py" 2>/dev/null < /dev/null); rc=$?
  [ "$rc" = 3 ] || stop "the dependency check did not run as expected (exit $rc)"
  grep -qx '  REMOVAL SUPPORTED BY THIS EVIDENCE: yes' <<< "$OUT" || stop "the dependency check does not support the removal"
  FREE=$(df -Pk "$(dirname "$STORE")" | awk 'NR==2{print $4}'); [ "${FREE:-0}" -ge 204800 ] || stop "less than 200 MiB free"
  DIR=$STORE/$(date -u +%Y%m%dT%H%M%SZ)
  install -d -m 0700 "$STORE" && mkdir -m 0700 "$DIR" || stop "cannot create the archive folder"
  printf '%s\n' "$OUT" > "$DIR/dependency_check.before"
  echo "approval=$A2_APPROVAL_REF" > "$DIR/plan.txt"
  # The package's files, relative to the virtualenv. Bytecode is listed when present so that it is restored too.
  "$PY" -I -B - "$VENV" "$PKG" > "$DIR/files.txt" <<'PY' || stop "the package's file list could not be read"
import csv, importlib.metadata as m, os, sys
venv, d = os.path.realpath(sys.argv[1]), m.distribution(sys.argv[2])
for row in csv.reader(d.read_text("RECORD").splitlines()):
    p = os.path.normpath(str(d.locate_file(row[0])))
    assert p.startswith(venv + os.sep), "outside the virtualenv"
    if os.path.isfile(p): print(os.path.relpath(p, venv))
    else: assert p.endswith(".pyc"), "missing file"
PY
  [ -s "$DIR/files.txt" ] || stop "the package's file list is empty"
  tar -C "$VENV" -cpf "$DIR/package.tar" --verbatim-files-from -T "$DIR/files.txt" || stop "the archive could not be written"
  tar -C "$VENV" -df "$DIR/package.tar" || stop "the archive does not match the installed files"
  (cd "$DIR" && sha256sum package.tar files.txt > SHA256SUMS) || stop "the archive could not be recorded"
  packages > "$DIR/packages.before" || stop "the package list could not be read"
  inventory all > "$DIR/inventory.all.before" || stop "the file inventory failed"
  inventory "$DIR/files.txt" > "$DIR/inventory.rest.before" || stop "the file inventory failed"
  D0=$(dash)
  echo "archived $(wc -l < "$DIR/files.txt") files to $DIR"
  CHANGED=1
  "$PY" -I -B -m pip --disable-pip-version-check --no-cache-dir uninstall -y "$PKG" > "$DIR/uninstall.log" 2>&1 < /dev/null || stop "pip uninstall failed"
  packages > "$DIR/packages.after"
  diff <(grep -vx "$PKG==$VERSION" "$DIR/packages.before") "$DIR/packages.after" > /dev/null || stop "another package changed"
  inventory "$DIR/files.txt" > "$DIR/inventory.rest.after"
  cmp -s "$DIR/inventory.rest.before" "$DIR/inventory.rest.after" || stop "a file of another package changed"
  "$PY" -I -B -m pip --disable-pip-version-check --no-cache-dir check > "$DIR/pip_check.after" 2>&1 || stop "pip check still fails"
  runuser -u nobody -- "$PY" -I -B -c 'import numpy, pandas, flask, sklearn, xgboost, pyarrow, ib_insync, yfinance, alpaca
assert (numpy.__version__, pandas.__version__) == ("1.26.4", "2.2.3")' > /dev/null 2>&1 || stop "the bot's libraries do not import"
  [ "$(dash)" = "$D0" ] || stop "the dashboard process changed"
  contained || stop "Gate A-0 containment changed"
  echo "REMOVED $PKG $VERSION. pip check: $(cat "$DIR/pip_check.after")"
  echo "numpy 1.26.4 and pandas 2.2.3 unchanged; every other package and file unchanged; dashboard untouched."
  echo "Undo if ever needed: bash a2_remove_pandas_ta.sh rollback $DIR";;
rollback)
  contained || stop "Gate A-0 containment is not in place"
  [[ "$DIR" = "$STORE"/* ]] && [ -f "$DIR/package.tar" ] && [ -f "$DIR/inventory.all.before" ] || stop "give the archive folder that apply printed"
  (cd "$DIR" && sha256sum --strict --status -c SHA256SUMS) || stop "the archive is damaged"
  D0=$(dash)
  CHANGED=1
  tar -C "$VENV" -xpf "$DIR/package.tar" || stop "the archive could not be restored"
  packages > "$DIR/packages.restored"
  cmp -s "$DIR/packages.before" "$DIR/packages.restored" || stop "the package list differs from the one before removal"
  inventory all > "$DIR/inventory.all.restored"
  cmp -s "$DIR/inventory.all.before" "$DIR/inventory.all.restored" || stop "the files differ from those before removal"
  [ "$(dash)" = "$D0" ] || stop "the dashboard process changed"
  echo "RESTORED $PKG $VERSION: every file is identical to before the removal. pip check fails again, as it did before.";;
*) stop "usage: apply | rollback <folder>";;
esac

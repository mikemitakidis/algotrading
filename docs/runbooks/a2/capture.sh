#!/usr/bin/env bash
# Keeps the COMPLETE output of a once-only check, so that a display limit can never lose part of it.
#   bash capture.sh <name> <command> [arguments]
# Writes to /root/algo-trader-evidence/<UTC time>_<name>/ (folder 0700, files 0600):
#   output.txt   everything the command printed (the checks themselves print sanitised, recognised values only)
#   errors.txt   error text, NOT sanitised: it stays on the server and only its line count is shown
#   exit_code    the command's own exit code, which is also this script's exit code
#   SHA256SUMS   checksums of the three files
# Prints the output in full when it is short; otherwise the end of it and the commands that show each part.
set -uo pipefail
umask 077
STORE=/root/algo-trader-evidence
LIMIT=16000                 # characters; well under the tool limit that cut the 29 December output
fail() { echo "CAPTURE STOP: $*. The command was not run."; exit 70; }
NAME=${1:-}; [[ "$NAME" =~ ^[a-z0-9_]{1,40}$ ]] || fail "give a simple name first"
shift; [ $# -gt 0 ] || fail "give a command"
[ "$(id -u)" = 0 ] || fail "run as root"
install -d -m 0700 "$STORE" || fail "cannot create the evidence folder"
D=$STORE/$(date -u +%Y%m%dT%H%M%SZ)_$NAME
mkdir -m 0700 "$D" || fail "cannot create a new folder"
"$@" > "$D/output.txt" 2> "$D/errors.txt" < /dev/null; rc=$?
echo "$rc" > "$D/exit_code"
(cd "$D" && sha256sum output.txt errors.txt exit_code > SHA256SUMS)
n=$(wc -c < "$D/output.txt"); l=$(wc -l < "$D/output.txt")
if [ "$n" -le "$LIMIT" ]; then cat "$D/output.txt"
else
  echo "[long output: the last 40 lines are below; read the rest with]"
  for ((a = 1; a <= l; a += 120)); do echo "  sed -n '$a,$((a + 119))p' $D/output.txt"; done
  tail -n 40 "$D/output.txt"
fi
echo "capture: $D exit=$rc lines=$l characters=$n error_lines=$(wc -l < "$D/errors.txt") sha256=$(cut -c1-16 "$D/SHA256SUMS" | head -1)"
exit "$rc"

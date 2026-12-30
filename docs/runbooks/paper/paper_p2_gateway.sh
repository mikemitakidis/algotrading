#!/usr/bin/env bash
# IBKR PAPER phase P2: controlled start of the paper gateway. No order and no IB API connection.
#   bash paper_p2_gateway.sh check                       READ-ONLY: every precondition of a start
#   P2_APPROVAL_REF='<Issue #3 approval URL>' PAPER_LOGIN_TESTED=yes bash paper_p2_gateway.sh start
#   P2_APPROVAL_REF='<Issue #3 approval URL>' bash paper_p2_gateway.sh stop
# start: sets the old gateway log aside (moved, never deleted), starts ibgateway.service ONCE and watches it for up to
#   5 minutes. It STOPS the gateway again at the first rejected login, second program start, LIVE port or timeout, because
#   the unit restarts itself and repeated rejected logins can lock the IBKR account.
# An open port alone proves nothing: all four IBKR ports must be closed before the start, and afterwards every listener on
#   4002 must be a process of ibgateway.service (its control group). If the owner cannot be established, the gateway is
#   stopped. Even then the port does not prove WHICH account is signed in; that is check B1, under its own rules.
# Keep PAPER_LOGIN_TESTED=yes for after the operator has signed in once with the PAPER user, and signed out again.
# It never reads or prints a credential, an account id or log text. It does not touch the bot, .env, IBC settings, code.
# Exit 0 = ready / running / stopped as asked; 2 = refused before any change; 3 = started and stopped again; 4 = STATE UNKNOWN.
set -uo pipefail
export LC_ALL=C
APP=/opt/algo-trader
UNIT=ibgateway.service
START=/opt/ibc/start_ibgateway.sh
HERE=$(cd "$(dirname "$0")" && pwd)
LOG=/var/log/ibgateway/ibgateway.log
PROC=/proc
WAIT=300; STEP=5; STEADY=30
MODE=${1:-}
REJECTED='Unrecognized[[:space:]]+Username[[:space:]]+or[[:space:]]+Password|Login[[:space:]]+Failed|Invalid[[:space:]]+(username|password|credentials)|Authentication[[:space:]]+(failed|error)|Username/Password[[:space:]]+is[[:space:]]+incorrect|Soft[[:space:]]+lockout'
refuse() { echo "REFUSED: $*. Nothing was changed."; exit 2; }
[ "$(id -u)" = 0 ] || refuse "run as root"

# Every listening socket on an IBKR port, one per line: "<port> <pid> <pid> ...". Fails if the sockets cannot be read, so
# that "could not look" is never taken for "nothing is open".
sockets() {
  local all; all=$(ss -ltnpH 2>/dev/null) || return 1
  awk '{ n = split($4, a, ":"); if (a[n] !~ /^(4001|4002|7496|7497)$/) next
         line = a[n]; rest = $0; while (match(rest, /pid=[0-9]+/)) { line = line " " substr(rest, RSTART + 4, RLENGTH - 4); rest = substr(rest, RSTART + RLENGTH) }
         print line }' <<< "$all"
}
# Is one of the ports $2 ... among the sockets $1? The port is the first field; it counts whether or not an owner is shown.
has() {
  local open=$1 port owners want; shift
  while read -r port owners; do
    for want in "$@"; do [ "$port" = "$want" ] && return 0; done
  done <<< "$open"
  return 1
}
# Every listener on 4002 names its processes, and each of them is in the control group of the service.
ours() {
  local group port pids pid seen=0; group=$(state ControlGroup); [[ "$group" = /*[!/] ]] || return 1
  while read -r port pids; do
    [ "$port" = 4002 ] || continue
    [ -n "$pids" ] || return 1
    for pid in $pids; do
      awk -v g="$group" '/^0::/ { c = substr($0, 4); if (c == g || index(c, g "/") == 1) ok = 1 } END { exit !ok }' "$PROC/$pid/cgroup" 2>/dev/null || return 1
    done
    seen=1
  done <<< "$1"
  [ "$seen" = 1 ]
}
state() { systemctl show "$UNIT" -p "$1" --value 2>/dev/null; }
setting() { sed -nE "s/^[[:space:]]*(export[[:space:]]+)?$2=[\"']?([^\"'[:space:]]*).*/\2/p" "$1" 2>/dev/null | tail -n 1; }

preconditions() {           # prints each result; returns 1 if any is not met
  local bad=0 ini mode port sm
  need() { if [ "$1" = ok ]; then echo "  ok      $2"; else echo "  NOT MET $2"; bad=1; fi; }
  need "$([ "$(systemctl is-enabled algo-trader.service 2>/dev/null)/$(systemctl is-active algo-trader.service 2>/dev/null)" = disabled/inactive ] && echo ok)" "the bot is disabled and inactive (Gate A-0)"
  need "$(python3 -I -c 'import json, sys; print("ok" if json.load(open(sys.argv[1])).get("active") is True else "")' "$APP/data/kill_switch.json" 2>/dev/null)" "the kill switch is active"
  need "$([[ "$(systemctl show algo-paper-loop.timer -p ActiveState --value 2>/dev/null)" =~ ^(inactive|failed)$ ]] && [ ! -e /var/lib/algo-trader/ALLOW_PAPER_LOOP ] && echo ok)" "the paper loop is not active"
  sm=$(setting "$START" TRADING_MODE | tr A-Z a-z)
  need "$([ -x "$START" ] && [ "${sm:-paper}" = paper ] && echo ok)" "the start script exists and is not set to live"
  ini=$(setting "$START" IBC_INI)
  mode=$( [ -r "${ini:-/nonexistent}" ] && setting "$ini" TradingMode | tr A-Z a-z); port=$( [ -r "${ini:-/nonexistent}" ] && setting "$ini" OverrideTwsApiPort)
  need "$([ "$mode" = paper ] && echo ok)" "the IBC settings the start script names say TradingMode=paper"
  need "$([ -z "$port" ] || [ "$port" = 4002 ] && echo ok)" "the API port is 4002 or left at the paper default"
  need "$(! grep -qiE '^[[:space:]]*(export[[:space:]]+)?(BROKER=["'\'']?ibkr_live|IBKR_LIVE_CONFIRMED=["'\'']?yes|IBKR_LIVE_ACCOUNT=["'\'']?[^"'\''[:space:]])' "$APP/.env" && [ -r "$APP/.env" ] && echo ok)" "no LIVE setting in .env"
  need "$(open=$(sockets) && ! has "$open" 4001 7496 && echo ok)" "no LIVE port (4001, 7496) is open"
  need "$(open=$(sockets) && ! has "$open" 4002 7497 && echo ok)" "no paper port (4002, 7497) is open yet"
  need "$(pgrep -x Xvfb > /dev/null 2>&1 || grep -q Xvfb "$START" 2>/dev/null; [ $? = 0 ] && echo ok)" "a virtual display is available"
  # These two have their own approvals (C0 and C1) and their own scripts, kept next to this one.
  need "$(python3 -I -B "$HERE/paper_gateway_install_check.py" > /dev/null 2>&1 < /dev/null && echo ok)" "the gateway program and everything it needs is installed (C0)"
  need "$(bash "$HERE/gateway_update_exclusion.sh" check > /dev/null 2>&1 < /dev/null && echo ok)" "automatic updates will not restart the gateway (C1)"
  return "$bad"
}

approved() { [[ "${P2_APPROVAL_REF:-}" =~ ^https://github\.com/mikemitakidis/algotrading/issues/3#issuecomment-[0-9]+$ ]] || refuse "P2_APPROVAL_REF must be the Issue #3 approval comment"; }

halt() {                    # stop and PROVE it; $1 = why
  systemctl stop "$UNIT" > /dev/null 2>&1
  for _ in 1 2 3 4 5 6; do case "$(state ActiveState)" in inactive|failed) break;; esac; sleep "$STEP"; done
  case "$(state ActiveState)" in inactive|failed) ;; *) echo "STATE UNKNOWN: $1, and the gateway did not confirm that it stopped. Act now: systemctl stop $UNIT"; exit 4;; esac
  local left; left=$(sockets) || { echo "STATE UNKNOWN: $1. The gateway is off, but the open ports could not be read"; exit 4; }
  [ -z "$left" ] || { echo "STATE UNKNOWN: $1. The gateway is off, but an IBKR port is still open: another program holds it"; exit 4; }
  echo "STOPPED: $1. The gateway is off and no IBKR port is open. Do not start it again before the cause is known."; exit 3
}

case "$MODE" in
check)
  echo "== P2 start preconditions (read-only)"
  preconditions && { echo "READY for an approved start. Nothing was changed."; exit 0; }
  echo "NOT READY. Nothing was changed."; exit 2;;
start)
  approved
  [ "${PAPER_LOGIN_TESTED:-}" = yes ] || refuse "sign in once with the PAPER user first, then set PAPER_LOGIN_TESTED=yes"
  case "$(state ActiveState)" in inactive|failed) ;; *) refuse "the gateway is not stopped (or its state is unreadable)";; esac
  echo "== P2 start preconditions"; preconditions || refuse "a precondition is not met"
  if [ -e "$LOG" ]; then
    OLD=$LOG.before-$(date -u +%Y%m%dT%H%M%SZ); [ ! -e "$OLD" ] && mv -- "$LOG" "$OLD" || refuse "the old log could not be set aside"
    echo "old log kept as ${OLD##*/}"
  fi
  trap 'halt "interrupted"' INT TERM HUP
  systemctl reset-failed "$UNIT" > /dev/null 2>&1
  RESTARTS=$(state NRestarts); T0=$SECONDS; UP=
  systemctl start "$UNIT" > /dev/null 2>&1 || halt "systemd could not start the gateway"
  RUN=$(state InvocationID); [ -n "$RUN" ] || halt "systemd did not identify this start"     # changes with every start, whoever asks for it
  while [ $((SECONDS - T0)) -lt "$WAIT" ]; do
    OPEN=$(sockets) || halt "the open ports could not be read"
    has "$OPEN" 4001 7496 && halt "a LIVE port opened"
    has "$OPEN" 7497 && halt "an unexpected IBKR port (7497) opened"
    grep -qiE "$REJECTED" "$LOG" 2>/dev/null && halt "IBKR rejected the login"
    [ "$(state ActiveState)/$(state NRestarts)/$(state InvocationID)" = "active/$RESTARTS/$RUN" ] || halt "the gateway program ended or restarted"
    if has "$OPEN" 4002; then
      ours "$OPEN" || halt "port 4002 is not proven to belong to the gateway service"
      UP=${UP:-$SECONDS}
      if [ $((SECONDS - UP)) -gt "$STEADY" ]; then
        trap - INT TERM HUP
        echo "RUNNING: port 4002 belongs to the gateway service and has been open for $STEADY s; no LIVE port, no rejected login, no restart."
        echo "This does not prove which account is signed in. No API connection was made."
        echo "Next: the read-only checks B1 to B5 under the same approval. Undo at any time: bash paper_p2_gateway.sh stop"; exit 0
      fi
    else UP=; fi
    sleep "$STEP"
  done
  halt "port 4002 was not steadily open within $WAIT s";;
stop)
  approved
  systemctl stop "$UNIT" > /dev/null 2>&1; sleep "$STEP"
  case "$(state ActiveState)" in inactive|failed) LEFT=$(sockets) && [ -z "$LEFT" ] && { echo "STOPPED as asked; no IBKR port is open."; exit 0; };; esac
  echo "STATE UNKNOWN: the gateway did not confirm that it stopped, or an IBKR port is still open or unreadable"; exit 4;;
*) refuse "usage: check | start | stop";;
esac

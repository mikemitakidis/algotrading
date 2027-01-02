#!/usr/bin/env bash
# Can somebody on the internet reach the API port of the paper gateway (4002)? READ-ONLY. Changes nothing, connects to nothing.
#   bash paper_port_reach.sh
# WHY. The gateway listens on every network address of the server. Whoever reaches port 4002 and is let in can trade in the account.
# Two things can keep strangers out, and each is looked at by itself:
#   1. this server's own firewall (ufw): active, incoming traffic refused unless a rule allows it, and no rule that could cover 4002;
#   2. what IBC answers to a connection from an address that is not trusted: "reject" keeps strangers out, "accept" lets them in.
# A firewall of the hosting company in front of the server cannot be seen from here. That one the operator checks in its own console.
# PRINTS recognised words, counts and yes/no only. No address, no rule text, no other setting.
# Exit 0 = the server's own firewall keeps 4002 closed for the internet; 3 = NOT PROVEN; 2 = could not look.
set -uo pipefail
export LC_ALL=C
START=/opt/ibc/start_ibgateway.sh
UFW=/usr/sbin/ufw
DEFAULTS=/etc/default/ufw
PORT=4002
[ "$(id -u)" = 0 ] || { echo "REFUSED: run as root"; exit 2; }
setting() { sed -nE "s/^[[:space:]]*(export[[:space:]]+)?$2=[\"']?([^\"'[:space:]]*).*/\2/p" "$1" 2> /dev/null | tail -n 1; }

INI=$(setting "$START" IBC_INI)
if [ -n "$INI" ] && [ -r "$INI" ]; then
  A=$(setting "$INI" AcceptIncomingConnectionAction | tr A-Z a-z)
  case "$A" in accept|reject|manual) ;; "") A="not set";; *) A="another word";; esac
else A="unknown"; fi
echo "IBC, connection from an address that is not trusted: $A"

L=$(ss -Hltn 2> /dev/null) || { echo "REFUSED: the open ports cannot be read"; exit 2; }
N=$(awk -v p="$PORT" '{ n = split($4, a, ":"); if (a[n] == p) { h = substr($4, 1, length($4) - length(p) - 1); print (h ~ /^(127\.|\[::1\]$|\[::ffff:127\.)/) ? "loopback" : "every or an outside address" } }' <<< "$L" | sort -u | paste -sd, -)
echo "port $PORT listens now on: ${N:-nothing, the gateway is off}"

no() { echo "NOT PROVEN: $1. Before the gateway is started, the operator checks the firewall of the hosting company, or this one is set up under its own approval."; exit 3; }
[ -x "$UFW" ] || no "this server has no ufw firewall"
U=$("$UFW" status verbose 2> /dev/null) || no "the firewall could not be read"
grep -qx 'Status: active' <<< "$U" || no "the firewall is not active"
grep -qE '^Default: (deny|reject) \(incoming\)' <<< "$U" || no "the firewall does not refuse incoming traffic by default"
# Without this, ufw leaves all traffic of the newer internet protocol alone.
[ "$(setting "$DEFAULTS" IPV6 | tr A-Z a-z)" = yes ] || no "the firewall does not cover IPv6"
# Every rule that lets something in must name ports, and 4002 must not be among them. A name or a rule without a port is a doubt.
R=$(awk -v port="$PORT" '
  /^--/ { on = 1; next }
  !on || !NF { next }
  !/ (ALLOW|LIMIT)( |$)/ { next }
  / (ALLOW|LIMIT) (OUT|FWD)/ { next }
  { rules++; to = $0; sub(/ +(ALLOW|LIMIT).*/, "", to); sub(/ \(.*\)$/, "", to)
    if (to ~ /^(OpenSSH|Nginx Full|Nginx HTTP|Nginx HTTPS|Apache|Apache Full|Apache Secure)$/) next
    if (to !~ /^[0-9]+([:,][0-9]+)*(\/(tcp|udp))?$/) { doubt++; next }
    sub(/\/.*/, "", to); k = split(to, part, ",")
    for (i = 1; i <= k; i++) { m = split(part[i], e, ":"); lo = e[1] + 0; hi = (m > 1 ? e[m] : e[1]) + 0; if (lo <= port && port <= hi) hit++ } }
  END { printf "%d %d %d", rules, hit, doubt }' <<< "$U")
read -r RULES HIT DOUBT <<< "$R"
echo "firewall: active, incoming refused by default, IPv6 covered; $RULES rules let something in"
[ "$HIT" = 0 ] || no "$HIT of them cover port $PORT"
[ "$DOUBT" = 0 ] || no "$DOUBT of them cannot be judged here"
echo "CLOSED: this server's own firewall keeps port $PORT closed for the internet."

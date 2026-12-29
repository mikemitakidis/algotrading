#!/usr/bin/env bash
# Approval C1: automatic updates must not restart the paper gateway or the paper-loop services.
#   bash gateway_update_exclusion.sh check                                   READ-ONLY
#   C1_APPROVAL_REF='<Issue #3 approval URL>' bash gateway_update_exclusion.sh apply | remove
# apply writes ONE small file, /etc/needrestart/conf.d/90-algo-trader.conf. Security updates keep installing as before;
# only `needrestart` stops restarting these three services by itself. Every other service keeps its present behaviour, and
# the script proves that by asking needrestart's own configuration before and after. No service is started or restarted.
# A syntax error in that folder would break needrestart, so the file is tested before it is put in place.
# After an update the gateway keeps using the old libraries until its next start: restart it weekly, outside US hours.
# Exit 0 = in place / removed / (check) excluded; 1 = (check) not excluded; 2 = refused or failed, nothing left changed.
set -uo pipefail
MAIN=/etc/needrestart/needrestart.conf
DROP=/etc/needrestart/conf.d
FILE=$DROP/90-algo-trader.conf
LINE='$nrconf{override_rc}{qr(^(?:ibgateway|algo-paper-loop|algo-paper-monitor)\.service$)} = 0;'
BODY="# algo-trader: updates must not restart these services during a trading day (Issue #3, approval C1).
$LINE"
OURS="ibgateway.service algo-paper-loop.service algo-paper-monitor.service"
OTHERS="ssh.service cron.service nginx.service systemd-resolved.service algo-trader-dashboard.service algo-trader.service dbus.service unattended-upgrades.service my-ibgateway.service ibgateway.service.d"
MODE=${1:-}
refuse() { echo "REFUSED: $*. Nothing was changed."; exit 2; }
[ "$(id -u)" = 0 ] || refuse "run as root"
[ -f "$MAIN" ] && [ -d "$DROP" ] && command -v perl > /dev/null || refuse "needrestart's configuration was not found"

# Loads the configuration as needrestart does and applies its rule: the first matching pattern decides, else "restart".
# $1 = an extra file to load last, or "". Prints "<service> <restart|keep>" per line; fails on any error.
decide() { MAIN=$MAIN EXTRA=$1 perl -e '
  use strict; use warnings; our %nrconf = (override_rc => {}, blacklist_rc => [], defno => 0);
  for my $f ($ENV{MAIN}, grep { length } $ENV{EXTRA}) {
    open my $h, "<", $f or die; local $/; my $c = <$h>; close $h;
    { no strict; no warnings; eval $c; die "bad" if $@; }
  }
  for my $rc (@ARGV) {
    my $r = !$nrconf{defno};
    for my $re (sort keys %{$nrconf{override_rc}}) { next unless $rc =~ /$re/; $r = $nrconf{override_rc}{$re}; last; }
    print "$rc ", ($r ? "restart" : "keep"), "\n";
  }' $OURS $OTHERS 2> /dev/null; }
excluded() { local s; for s in $OURS; do grep -qx "$s keep" <<< "$1" || return 1; done; }
rest() { grep -vE "^($(tr ' ' '|' <<< "$OURS" | sed 's/\./\\./g')) " <<< "$1"; }
approved() { [[ "${C1_APPROVAL_REF:-}" =~ ^https://github\.com/mikemitakidis/algotrading/issues/3#issuecomment-[0-9]+$ ]] || refuse "C1_APPROVAL_REF must be the Issue #3 approval comment"; }

NOW=$(decide "") || refuse "needrestart's present configuration could not be read"
case "$MODE" in
check)
  sed 's/^/  /' <<< "$(grep -E "^(ibgateway|algo-paper|algo-trader|ssh)" <<< "$NOW" | grep -v 'service\.d')"
  if excluded "$NOW"; then echo "EXCLUDED: updates will not restart the gateway or the paper-loop services."; exit 0; fi
  echo "NOT EXCLUDED: updates can restart the gateway."; exit 1;;
apply)
  approved
  if [ -e "$FILE" ]; then
    [ "$(cat "$FILE")" = "$BODY" ] && excluded "$NOW" && { echo "ALREADY IN PLACE. Nothing was changed."; exit 0; }
    refuse "a different file is already there"
  fi
  T=$(mktemp) || refuse "no temporary file"
  trap 'rm -f "$T"' EXIT
  printf '%s\n' "$BODY" > "$T"
  NEW=$(decide "$T") || refuse "the new rule could not be loaded"
  excluded "$NEW" && [ "$(rest "$NEW")" = "$(rest "$NOW")" ] || refuse "the new rule does not do exactly what is intended"
  install -o root -g root -m 0644 "$T" "$FILE" || refuse "the file could not be written"
  AFTER=$(decide "") && [ "$AFTER" = "$NEW" ] && [ "$(cat "$FILE")" = "$BODY" ] || { rm -f "$FILE"; refuse "the result was not as tested, so the file was taken out again"; }
  echo "IN PLACE: updates will not restart ibgateway, algo-paper-loop or algo-paper-monitor. Other services are unchanged. Updates continue."
  echo "Undo: bash gateway_update_exclusion.sh remove";;
remove)
  approved
  [ -e "$FILE" ] || { echo "NOT THERE. Nothing was changed."; exit 0; }
  [ "$(cat "$FILE")" = "$BODY" ] || refuse "the file is not the one this script wrote"
  rm -f "$FILE"
  AFTER=$(decide "") && ! excluded "$AFTER" && [ "$(rest "$AFTER")" = "$(rest "$NOW")" ] || { echo "REMOVED, but the configuration is not as expected. Run check."; exit 2; }
  echo "REMOVED: the previous behaviour is back.";;
*) refuse "usage: check | apply | remove";;
esac

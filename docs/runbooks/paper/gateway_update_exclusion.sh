#!/usr/bin/env bash
# Approval C1: automatic updates must not restart the paper gateway or the paper-loop services.
#   bash gateway_update_exclusion.sh check                                   READ-ONLY
#   C1_APPROVAL_REF='<Issue #3 approval URL>' bash gateway_update_exclusion.sh apply | remove
# apply writes ONE small file, /etc/needrestart/conf.d/90-algo-trader.conf. Security updates keep installing as before;
# only `needrestart` stops restarting these three services by itself. No service is started or restarted.
#
# HOW IT IS PROVEN. The COMPLETE configuration is loaded as needrestart loads it: the main file, which itself loads every
# conf.d/*.conf in name order. needrestart goes through its rules in RANDOM order and takes the first one that matches, so a
# service counts as excluded only if at least one rule matches it and EVERY matching rule says "do not restart".
# Before anything is written, a copy of the whole folder with the new file in its real position is loaded. The only difference
# to the present configuration must be this one rule; that is what leaves every other service as it was.
# An unreadable, broken or doubtful configuration file is a refusal, never "excluded".
# After an update the gateway keeps using the old libraries until its next start: restart it weekly, outside US hours.
# Exit 0 = in place / removed / (check) excluded; 1 = (check) not excluded; 2 = refused or failed, nothing left changed;
#      3 = STATE UNKNOWN: a file was written or removed and the result could not be confirmed.
set -uo pipefail
export LC_ALL=C
MAIN=/etc/needrestart/needrestart.conf
DROP=/etc/needrestart/conf.d
PROGRAM=/usr/sbin/needrestart
FILE=$DROP/90-algo-trader.conf
LINE='$nrconf{override_rc}{qr(^(?:ibgateway|algo-paper-loop|algo-paper-monitor)\.service$)} = 0;'
BODY="# algo-trader: updates must not restart these services during a trading day (Issue #3, approval C1).
$LINE"
RULE='(?^:^(?:ibgateway|algo-paper-loop|algo-paper-monitor)\.service$)'       # the same pattern as Perl prints it
OURS="ibgateway.service algo-paper-loop.service algo-paper-monitor.service"
SHOWN="$OURS algo-trader.service algo-trader-dashboard.service ssh.service"
TAB=$'\t'                 # the separator that the Perl program below prints; never typed as an invisible character
MODE=${1:-}
refuse() { echo "REFUSED: $*. Nothing was changed."; exit 2; }
unknown() { echo "STATE UNKNOWN: $*. Run check."; exit 3; }
[ "$(id -u)" = 0 ] || refuse "run as root"
[ -f "$MAIN" ] && [ -r "$MAIN" ] && [ -d "$DROP" ] && command -v perl > /dev/null || refuse "needrestart's configuration was not found"
# The proof rests on how this program reads its rules. Another version may do it differently.
grep -qF "our \$opt_c = '/etc/needrestart/needrestart.conf';" "$PROGRAM" 2> /dev/null \
  && grep -qF 'foreach my $re (keys %{$nrconf{override_rc}}) {' "$PROGRAM" && grep -qF 'my $restart = !$nrconf{defno};' "$PROGRAM" \
  || refuse "the installed needrestart is not the version this script understands"

files_ok() {     # every file needrestart would load is an ordinary readable file
  local f
  for f in "$1"/*.conf; do
    [ -e "$f" ] || [ -L "$f" ] || continue                                    # no file at all
    [ -f "$f" ] && [ -r "$f" ] || return 1
  done
}
# Prints the complete configuration with folder $1 in the place of conf.d: one line per rule, one per other setting.
# Any error AND any warning is a failure (needrestart itself only warns about a file it cannot open).
load() { files_ok "$1" && MAIN=$MAIN DROP=$DROP FOLDER=$1 perl -MData::Dumper -e '
  use strict; use warnings; my $LOGPREF = "[main]";
  our %nrconf = (verbosity => 0, defno => 0, blacklist => [], blacklist_rc => [], override_rc => {}, override_cont => {});
  local $SIG{__WARN__} = sub { die "warning\n" };
  open my $h, "<", $ENV{MAIN} or die; my $c = do { local $/; <$h> }; close $h;
  my $loads = () = $c =~ /^[^#\n]*<\Q$ENV{DROP}\E\/\*\.conf>/mg; die "conf.d is not loaded exactly once\n" unless $loads == 1;
  $c =~ s/\Q$ENV{DROP}\E(?![\w.-])/$ENV{FOLDER}/g;
  { local $@; eval $c; die "bad\n" if $@; }
  die "bad\n" unless ref $nrconf{override_rc} eq "HASH" && ref $nrconf{blacklist_rc} eq "ARRAY";
  $Data::Dumper::Sortkeys = 1; $Data::Dumper::Indent = 0; $Data::Dumper::Terse = 1; $Data::Dumper::Useqq = 1;
  for my $k (sort keys %nrconf) { next if $k eq "override_rc"; print "setting\t$k\t", Dumper($nrconf{$k}), "\n"; }
  for my $re (sort keys %{$nrconf{override_rc}}) { die "bad\n" if $re =~ /[\t\n]/; print "rule\t$re\t", ($nrconf{override_rc}{$re} ? 1 : 0), "\n"; }
  for my $rc (@ARGV) {
    my %v = map { ($nrconf{override_rc}{$_} ? "restart" : "keep") => 1 } grep { $rc =~ /$_/ } keys %{$nrconf{override_rc}};
    print "service\t$rc\t", (!%v ? ($nrconf{defno} ? "keep, by the general default only" : "restart") : keys %v == 1 ? (keys %v)[0] : "CONFLICT: rules disagree, the result is random"), "\n";
  }' $SHOWN 2> /dev/null; }
excluded() { local s; for s in $OURS; do grep -qxF "service${TAB}$s${TAB}keep" <<< "$1" || return 1; done; }
conflict() { grep -qE "^service${TAB}($(sed 's/\./\\./g; s/ /|/g' <<< "$OURS"))${TAB}CONFLICT" <<< "$1"; }
config() { grep -v "^service${TAB}" <<< "$1"; }                                    # without the lines derived from it
approved() { [[ "${C1_APPROVAL_REF:-}" =~ ^https://github\.com/mikemitakidis/algotrading/issues/3#issuecomment-[0-9]+$ ]] || refuse "C1_APPROVAL_REF must be the Issue #3 approval comment"; }

NOW=$(load "$DROP") || refuse "needrestart's present configuration could not be read completely"
case "$MODE" in
check)
  echo "configuration files read: main file and $(find "$DROP" -maxdepth 1 -name '*.conf' | wc -l) in conf.d; $(grep -c "^rule${TAB}" <<< "$NOW") rules"
  awk -F "$TAB" '$1 == "service" { print "  " $2 ": " $3 }' <<< "$NOW"
  if excluded "$NOW"; then echo "EXCLUDED: updates will not restart the gateway or the paper-loop services."; exit 0; fi
  if conflict "$NOW"; then echo "NOT EXCLUDED: another rule asks for the opposite, and needrestart picks one at random."
  else echo "NOT EXCLUDED: updates can restart the gateway."; fi; exit 1;;
apply)
  approved
  if [ -e "$FILE" ] || [ -L "$FILE" ]; then
    [ -f "$FILE" ] && [ ! -L "$FILE" ] && [ "$(cat "$FILE")" = "$BODY" ] || refuse "a different file is already there"
    excluded "$NOW" && { echo "ALREADY IN PLACE. Nothing was changed."; exit 0; }
    refuse "the file is in place, but another rule works against it. Run check"
  fi
  T=$(mktemp -d) || refuse "no temporary folder"
  trap 'rm -f -- "$T"/conf.d/*; rmdir "$T/conf.d" "$T" 2> /dev/null' EXIT
  mkdir "$T/conf.d" || refuse "no temporary folder"
  for f in "$DROP"/*.conf; do [ -e "$f" ] || continue; cp -L -- "$f" "$T/conf.d/" || refuse "the present configuration could not be copied"; done
  SAME=$(load "$T/conf.d") && [ "$SAME" = "$NOW" ] || refuse "a copy of the present configuration does not behave like the original"
  printf '%s\n' "$BODY" > "$T/conf.d/${FILE##*/}" || refuse "the new file could not be prepared"
  NEW=$(load "$T/conf.d") || refuse "the new rule could not be loaded"
  DIFF=$(diff <(config "$NOW") <(config "$NEW") | grep '^[<>]')
  [ "$DIFF" = "> rule${TAB}$RULE${TAB}0" ] || refuse "with the new file, more or less than this one rule would change"
  excluded "$NEW" || refuse "another rule asks to restart one of these services, so the exclusion would not be reliable"
  undo() { rm -f -- "$FILE"; local a; a=$(load "$DROP") && [ ! -e "$FILE" ] && [ "$a" = "$NOW" ] || unknown "$1, and taking the file out again could not be confirmed"; refuse "$1; the file was taken out again"; }
  trap 'undo "interrupted"' INT TERM HUP
  install -o root -g root -m 0644 "$T/conf.d/${FILE##*/}" "$FILE" || undo "the file could not be written"
  AFTER=$(load "$DROP") && [ "$AFTER" = "$NEW" ] && [ "$(cat "$FILE")" = "$BODY" ] || undo "the result was not as tested"
  trap - INT TERM HUP
  echo "IN PLACE: updates will not restart ibgateway, algo-paper-loop or algo-paper-monitor. This one rule is the only change. Updates continue."
  echo "Undo: bash gateway_update_exclusion.sh remove";;
remove)
  approved
  [ -e "$FILE" ] || [ -L "$FILE" ] || { echo "NOT THERE. Nothing was changed."; exit 0; }
  [ -f "$FILE" ] && [ ! -L "$FILE" ] && [ "$(cat "$FILE")" = "$BODY" ] || refuse "the file is not the one this script wrote"
  rm -f -- "$FILE"
  AFTER=$(load "$DROP") && [ ! -e "$FILE" ] || unknown "the file was to be removed, and the configuration cannot be read"
  DIFF=$(diff <(config "$NOW") <(config "$AFTER") | grep '^[<>]')
  case "$DIFF" in "< rule${TAB}$RULE${TAB}0"|"") ;; *) unknown "the file is removed, but more than this one rule changed";; esac
  echo "REMOVED: this script's rule is gone. Every other rule and setting is as before.";;
*) refuse "usage: check | apply | remove";;
esac

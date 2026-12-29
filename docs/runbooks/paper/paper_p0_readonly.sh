#!/usr/bin/env bash
# IBKR PAPER plan, phase P0: READ-ONLY inventory of the gateway, LIVE isolation, broker policy, M14 state and the loop
# journal. Run as root on the VPS (root reads the IBC config and gateway log). It changes nothing: no service action,
# no IB API connection (TCP listener checks only), no Alpaca/Internet call, databases opened read-only.
# OUTPUT IS AN ALLOWLIST, not a masked copy: text from logs, command lines, configs, .env and databases is never printed.
# Each printed value is a recognised event name, a timestamp, a count, yes/no, a number, or a word from a fixed list;
# anything else appears as <other> or <set, not shown>. No account id, IP address, hostname, P&L or position is printed.
# Exit 0 = inventory complete, nothing needs attention; 3 = attention items (listed at the end; a required read that
# failed is always one); 1 = could not run.
set -u
ATT=()
att() { ATT+=("$*"); echo "  ATTENTION: $*"; }
APP=/opt/algo-trader
PY=$APP/venv/bin/python3
IBC=/opt/ibc
GL=/var/log/ibgateway/ibgateway.log
echo "== IBKR PAPER P0 read-only inventory at $(date -u +%Y-%m-%dT%H:%M:%SZ)"
[ "$(id -u)" = 0 ] || { echo "run as root (read-only)"; exit 1; }

# Shared by every block below. Values reach the output only through these functions or as literals.
LIB=$(cat <<'PY'
import contextlib, io, json, os, re, subprocess, sys
def failed(t, e, tb):                       # never a traceback: it can quote data
    print("P0ATT: a check stopped early (%s)" % (t.__name__ if t.__module__ == "builtins" else "other error"), flush=True)
sys.excepthook = failed
NOT_SHOWN = "<set, not shown>"
def text(v): return v if isinstance(v, str) else ""
def word(v, allowed, other="<other>"):      # a word from a fixed list
    return v if isinstance(v, str) and v in allowed else ("<empty>" if v in ("", None) else other)
def shape(v, pattern, other="<other>"):     # a value that is entirely of a harmless shape (numbers, times)
    return v if isinstance(v, str) and re.fullmatch(pattern, v, re.A) else ("<empty>" if v in ("", None) else other)
def number(v): return repr(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else ("None" if v is None else "<other>")
def flag(v): return repr(v) if v is None or isinstance(v, bool) else (repr(v) if v in (0, 1) else "<other>")
STAMP = r"\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d{1,9})?)?(?:Z|[+-]\d\d:?\d\d)?)?"
def stamp(v): return shape(v, STAMP)
DIRS = {"", "opt", "ibc", "root", "home", "etc", "var", "log", "usr", "lib", "bin", "local", "share", "systemd", "system", "run",
        "Jts", "jts", "ibgateway", "tws", "config", "scripts", "logs", "java", "jre", "~", "$HOME", "${HOME}",
        "ibgateway.service.d", "algo-trader"}
FILES = r"start_ibgateway\.sh|gatewaystart\.sh|ibcstart\.sh|config(?:\.(?:live|paper))?\.ini|ibgateway\.service|\d{3,4}"
def path(v):                                # known names only; other components are <dir> / <file>
    if not text(v): return "<empty>"
    p = v.split("/")
    ok = lambda x: x in DIRS or re.fullmatch(FILES, x, re.A)
    return "/".join([x if ok(x) else "<dir>" for x in p[:-1]] + [p[-1] if ok(p[-1]) else "<file>"])
def host(v):
    if not text(v): return "<empty>"
    return "loopback" if v in ("127.0.0.1", "localhost", "::1", "[::1]") else "all interfaces" if v in ("0.0.0.0", "*", "::", "[::]") else "<other address>"
def hosts(v):
    k = [host(x) for x in re.split(r"[,;\s]+", v) if x]
    return ", ".join("%s x%d" % (x, k.count(x)) for x in dict.fromkeys(k)) or "<empty>"
def stat(p):
    s = os.stat(p); return "mode=%o owner=%s" % (s.st_mode & 0o7777, "root" if s.st_uid == 0 else "not root")
def run(*argv):
    r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=60)
    return r.stdout
def lines(p):
    with open(p, encoding="utf-8", errors="replace") as f: return f.read().splitlines()
def setting(ls, key):                       # last assignment of key, unquoted; None if absent
    r = None
    for l in ls:
        m = re.match(r"\s*(?:export\s+)?%s=(.*)$" % re.escape(key), l)
        if m: r = m.group(1).strip().strip("\"'")
    return r
def attention(m): print("P0ATT: " + m)
PY
)
# block <what> <interpreter> <code> [args]: print its lines, collect its attention items, require completion.
block() {
  local what=$1 py=$2 code=$3 o l; shift 3
  o=$(cd / && "$py" -I -B -c "$LIB"$'\n'"$code"$'\n''print("P0_DONE")' "$@" 2>/dev/null)
  [ -n "$o" ] && grep -vE '^(P0ATT: |P0_DONE$)' <<< "$o"
  while IFS= read -r l; do att "$what: ${l#P0ATT: }"; done < <(grep '^P0ATT: ' <<< "$o")
  grep -qx 'P0_DONE' <<< "$o" || att "$what: did not complete"
}

echo "== 1. gateway unit"
block "gateway unit" python3 '
W = r"[a-z-]{1,20}"
T = r"[A-Z][a-z]{2} \d{4}-\d\d-\d\d \d\d:\d\d:\d\d [A-Z]{2,5}|n/a"
KEYS = {"UnitFileState": W, "ActiveState": W, "SubState": W, "Result": W, "ExecMainStatus": r"\d{1,3}", "NRestarts": r"\d{1,6}",
        "ActiveEnterTimestamp": T, "InactiveEnterTimestamp": T}
kv = dict(l.split("=", 1) for l in run("systemctl", "show", "ibgateway.service", "-p", ",".join(list(KEYS) + ["FragmentPath", "DropInPaths"]), "--no-pager").splitlines() if "=" in l)
if not kv.get("ActiveState"): attention("systemctl gave no state for the gateway unit")
for k, p in KEYS.items(): print("  %s=%s" % (k, shape(kv.get(k), p)))
print("  FragmentPath=%s" % path(kv.get("FragmentPath")))
print("  DropInPaths: %d" % len((kv.get("DropInPaths") or "").split()))
unit = run("systemctl", "cat", "ibgateway.service").splitlines()
for l in unit:
    k, eq, v = l.partition("=")
    if not eq: continue
    if k in ("ExecStart", "ExecStop"):
        a = v.strip().lstrip("@-:+!").split()
        print("  %s: program %s, %d argument(s), not shown" % (k, path(a[0]) if a else "<empty>", max(len(a) - 1, 0)))
    elif k == "Restart": print("  Restart=%s" % word(v, ("no", "always", "on-success", "on-failure", "on-abnormal", "on-abort", "on-watchdog")))
    elif k == "User": print("  User=%s" % ("root" if v == "root" else "<not root>"))
    elif k in ("RestartSec", "TimeoutStopSec", "StartLimitIntervalSec", "StartLimitInterval", "StartLimitBurst"):
        print("  %s=%s" % (k, shape(v, r"\d{1,6}(?:ms|s|min|h)?|infinity")))
x = [re.findall(r"(?<=\s):\d{1,3}\b", l) for l in run("pgrep", "-a", "Xvfb").splitlines()]
print("  Xvfb processes: %d, display(s): %s" % (len(x), " ".join(d for a in x for d in a[:1]) or "none"))
print("  gateway/IBC java processes: %d" % sum(1 for l in run("pgrep", "-a", "java").splitlines() if re.search(r"ibgateway|ibcalpha|IBC\.jar", l, re.I)))
'

echo "== 2. IBC start script and configs (recognised settings only)"
block "IBC configuration" python3 '
import glob
ibc = sys.argv[1]
m = re.search(r"path=([^ ;]+)", run("systemctl", "show", "-p", "ExecStart", "--value", "ibgateway.service"))
ss = m.group(1) if m else ibc + "/start_ibgateway.sh"
show = lambda p: path("/opt/ibc" + p[len(ibc):] if p.startswith(ibc + "/") else p)
ini = None
try:
    s = lines(ss)
    print("  start script: %s (%s)" % (show(ss), stat(ss)))
except OSError as e:
    s = []
    print("  start script: %s could not be read (%s)" % (show(ss), type(e).__name__)); attention("the gateway start script could not be read")
for k in ("TWS_MAJOR_VRSN", "TRADING_MODE", "TWOFA_TIMEOUT_ACTION", "IBC_INI", "IBC_PATH", "TWS_PATH", "TWS_SETTINGS_PATH", "LOG_PATH", "JAVA_PATH"):
    v = setting(s, k)
    if v is None: continue
    if k == "TWS_MAJOR_VRSN": o = shape(v, r"\d{3,5}")
    elif k == "TRADING_MODE": o = word(v, ("paper", "live"))
    elif k == "TWOFA_TIMEOUT_ACTION": o = word(v, ("exit", "restart"))
    else: o = show(v) if v else "<empty>"
    print("    %s=%s" % (k, o))
if any(re.match(r"\s*(export\s+)?TRADING_MODE=[\"\x27]?live", l, re.I) for l in s): attention("the gateway start script sets TRADING_MODE=live")
ini = setting(s, "IBC_INI")
WORDS = ("yes", "no", "true", "false", "accept", "reject", "manual", "primary", "primaryoverride", "secondary", "paper", "live", "ignore")
TIME = r"(?:(?:Mon|Tues?|Wed(?:nes)?|Thu(?:rs)?|Fri|Sat(?:ur)?|Sun)(?:day)? )?\d{1,2}:\d\d(?: ?[AaPp][Mm])?"
PLAIN = ("TradingMode", "AcceptIncomingConnectionAction", "ReadOnlyApi", "ReadOnlyLogin", "OverrideTwsApiPort", "ExistingSessionDetectedAction",
         "AutoRestartTime", "ColdRestartTime", "ClosedownAt", "AllowBlindTrading", "AcceptNonBrokerageAccountWarning", "CommandServerPort",
         "StoreSettingsOnServer", "ReloginAfterSecondFactorAuthenticationTimeout", "SecondFactorAuthenticationExitInterval", "FIX")
files = sorted(glob.glob(ibc + "/*.ini") + glob.glob(ibc + "/config/*.ini"))
if not files: print("  no IBC .ini file found")
def is_live(p): return any(re.match(r"\s*TradingMode=live", l, re.I) for l in lines(p))
for f in files:
    try: ls, st = lines(f), stat(f)
    except OSError as e:
        print("  %s could not be read (%s)" % (show(f), type(e).__name__)); attention("an IBC config could not be read"); continue
    print("  %s (%s)%s" % (show(f), st, " [used by the start script]" if ini and os.path.realpath(ini) == os.path.realpath(f) else ""))
    for k in PLAIN:
        v = setting(ls, k)
        if v is not None: print("    %s=%s" % (k, v if v.lower() in WORDS else shape(v, r"\d{1,6}|" + TIME)))
    for k in ("BindAddress", "ControlFrom", "TrustedTwsApiClientIPs"):
        v = setting(ls, k)
        if v is not None: print("    %s: %s" % (k, hosts(v)))
    for k in ("IbLoginId", "IbPassword", "FIXLoginId", "FIXPassword", "SecondFactorDevice", "OverrideTwsMasterClientID"):
        v = setting(ls, k)
        if v is not None: print("    %s=%s" % (k, "<set>" if v else "<empty>"))
if ini:
    try:
        if is_live(ini): attention("the IBC config the gateway uses has TradingMode=live")
    except OSError as e: attention("the IBC config named by the start script could not be read (%s)" % type(e).__name__)
' "$IBC"

echo "== 3. gateway log and unit history (recognised events only; no log text)"
if [ -r "$GL" ]; then
block "gateway log" python3 '
from datetime import datetime, timezone
st = os.stat(sys.argv[1])
print("  gateway log: %.1f MiB, last write %s UTC" % (st.st_size / 1048576, datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")))
COUNT = (("credentials rejected", r"Unrecognized Username or Password"), ("login completed", r"Login has completed"),
         ("API server listening", r"API server listening"), ("second factor", r"Second Factor"),
         ("existing session detected", r"Existing session detected"), ("closing or shutdown", r"Closing|Shutdown|shutdown"),
         ("exception or error", r"Exception|ERROR"))
EVENT = COUNT[:5] + (("restart", r"restart"), ("shutdown", r"Shutdown"), COUNT[6], ("other login message", r"Login|login"),
                     ("other API or session message", r"API|listening|session"))
KNOWN = ("ConnectException", "SocketTimeoutException", "UnknownHostException", "SocketException", "SSLHandshakeException", "SSLException",
         "IOException", "EOFException", "FileNotFoundException", "NullPointerException", "IllegalStateException", "IllegalArgumentException",
         "InterruptedException", "TimeoutException", "ClassNotFoundException", "NoClassDefFoundError", "OutOfMemoryError", "HeadlessException", "AWTError")
n, seen = [0] * len(COUNT), []
with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
    for l in f:
        for i, (_, p) in enumerate(COUNT): n[i] += bool(re.search(p, l))
        for name, p in EVENT:
            if re.search(p, l):
                if name == "exception or error":
                    k = [x for x in KNOWN if re.search(r"\b%s\b" % x, l)]
                    name += " (%s)" % (k[0] if k else "type not recognised")
                t = re.match(r"\[?(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\b", l, re.A)
                seen = (seen + [(t.group(1) if t else "no timestamp", name)])[-25:]
                break
for (name, _), c in zip(COUNT, n): print("    count %-26s %d" % (name, c))
print("    last %d recognised events:" % len(seen))
for t, name in seen: print("      %-20s %s" % (t, name))
' "$GL"
else echo "  gateway log: not readable"; fi
block "gateway unit history" python3 '
EV = (("started", r"Started "), ("stopping", r"Stopping "), ("stopped", r"Stopped "), ("failed", r"Failed "), ("main process exited", r"Main process exited"), ("deactivated", r"Deactivated"))
r = []
for l in run("journalctl", "-u", "ibgateway.service", "--since", "2026-08-25", "--no-pager", "-o", "short-iso").splitlines():
    for name, p in EV:
        if re.search(p, l) or (name == "failed" and "Failed" in l):
            t = re.match(STAMP + r"(?=\s)", l, re.A)
            if name == "main process exited":
                m = re.search(r"code=(exited|killed|dumped), status=(\d{1,3})\b", l, re.A)
                name += " (%s, status %s)" % m.groups() if m else ""
            r.append((t.group(0) if t else "no timestamp", name)); break
print("    unit history since 2026-08-25: %d event(s), last %d:" % (len(r), len(r[-20:])))
for t, name in r[-20:]: print("      %-26s %s" % (t, name))
'

echo "== 4. LIVE isolation (listeners only; no API call)"
block "IBKR listeners" python3 '
o = subprocess.run(["ss", "-ltnpH", "( sport = :4001 or sport = :4002 or sport = :7496 or sport = :7497 )"], capture_output=True, text=True, errors="replace", timeout=60)
if o.returncode != 0: attention("the listener check failed")
live, n = False, 0
for l in o.stdout.splitlines():
    c = l.split()
    if len(c) < 4: continue
    a, _, p = c[3].rpartition(":"); n += 1
    live = live or p in ("4001", "7496")
    print("  listener port %s on %s, process: %s" % (word(p, ("4001", "4002", "7496", "7497")), host(a), "java" if "((\"java\"" in l else "<other or unknown>"))
if not n and o.returncode == 0: print("  no IBKR API listener")
if live: attention("a LIVE IBKR API port (4001/7496) is listening")
'
block ".env broker settings" "$PY" '
app = sys.argv[1]
d = {}
for l in lines(app + "/.env"):
    m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$", l)
    if m: d[m.group(1)] = m.group(2).strip().strip("\"\x27")
exp = None
try:
    sys.path.insert(0, app)
    with contextlib.redirect_stdout(io.StringIO()):
        from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT as exp
except Exception: pass
g = lambda k, f: "<absent>" if k not in d else f(d[k])
port = lambda v: shape(v, r"\d{1,5}")
print("  BROKER=%s IBKR_HOST=%s IBKR_PORT=%s IBKR_LIVE_PORT=%s IBKR_LIVE_CONFIRMED=%s" % (
    g("BROKER", lambda v: v.lower() if v.lower() in ("paper", "ibkr", "ibkr_paper", "ibkr_live", "etoro", "etoro_paper", "etoro_real") else word(v, ())),
    g("IBKR_HOST", host), g("IBKR_PORT", port), g("IBKR_LIVE_PORT", port), g("IBKR_LIVE_CONFIRMED", lambda v: v.lower() if v.lower() in ("yes", "no", "true", "false", "0", "1") else word(v, ()))))
print("  IBKR_ACCOUNT %s; matches the expected paper account of the loop: %s; IBKR_LIVE_ACCOUNT %s" % (
    "set" if d.get("IBKR_ACCOUNT") else "absent (code default used)",
    "n/a" if exp is None else ("yes" if d.get("IBKR_ACCOUNT", exp) == exp else "NO"), "SET" if d.get("IBKR_LIVE_ACCOUNT") else "absent"))
if d.get("BROKER", "").lower() == "ibkr_live": attention("BROKER=ibkr_live")
if d.get("IBKR_LIVE_CONFIRMED", "").lower() == "yes": attention("IBKR_LIVE_CONFIRMED=yes")
if d.get("IBKR_LIVE_ACCOUNT"): attention("IBKR_LIVE_ACCOUNT is set")
if exp is not None and d.get("IBKR_ACCOUNT", exp) != exp: attention("IBKR_ACCOUNT is not the expected paper account of the loop")
' "$APP"

echo "== 5. broker policy and M14 state (signals.db, read-only; flags, windows, statuses and ages only)"
# REQUIRED reads (a failure is an attention item): the policy row's table, daily_state_per_broker, risk_decisions.
# OPTIONAL: auto_trading_authorizations (absent until the first D0 action).
block "signals.db" "$PY" '
import sqlite3
SCOPES = ("ibkr_paper", "ibkr_live", "etoro_paper", "etoro_real")
ANY = SCOPES + ("GLOBAL", "ibkr", "etoro", "paper", "global")
def main():
    try:
        c = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True, timeout=10)
        c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    except Exception as e:
        print("  signals.db not readable: %s" % type(e).__name__); attention("signals.db could not be opened or read (%s)" % type(e).__name__); return
    def q(sql, *a, required=True, label=""):
        try: return c.execute(sql, a).fetchall()
        except Exception as e:
            if not required and "no such table" in str(e): return "ABSENT"
            attention("required read failed: %s (%s)" % (label, type(e).__name__)); return "ERR:%s" % type(e).__name__
    r = q("SELECT value FROM portfolio_risk_state WHERE key=?", "broker_allocation_policy", label="portfolio_risk_state")
    if isinstance(r, list) and r:
        try:
            p = json.loads(r[0][0]); assert isinstance(p, dict)
        except Exception as e: p = {}; attention("broker_allocation_policy is not valid JSON (%s)" % type(e).__name__)
        for blk in ("global", "ibkr_paper", "ibkr_live", "ibkr", "etoro"):
            b = p.get(blk) if isinstance(p.get(blk), dict) else {}
            u = b.get("auto_trading_enabled_until_utc")
            print("  policy %-10s auto=%s kill=%s until=%s caps(capital,single,daily_loss,positions)=(%s)" % (blk, flag(b.get("auto_trading_enabled")),
                  flag(b.get("kill_switch")), "None" if u is None else stamp(u),
                  ", ".join(number(b.get(k)) for k in ("max_auto_trading_capital", "max_single_trade_amount", "max_daily_loss", "max_open_positions"))))
        rt = p.get("routing") if isinstance(p.get("routing"), dict) else {}
        ab = rt.get("allowed_brokers")
        print("  routing.allowed_brokers=%s" % ("[%s]" % ", ".join(word(x, ANY) for x in ab) if isinstance(ab, list) else "None" if ab is None else "<other>"))
    else: print("  broker_allocation_policy: %s" % (r if r else "absent (DEFAULT_POLICY: auto-trading off everywhere)"))
    a = q("SELECT COUNT(*), MAX(created_at_utc) FROM auto_trading_authorizations", required=False, label="auto_trading_authorizations")
    print("  D0 authorisation audit: %s" % ("table absent (no D0 action recorded yet)" if a == "ABSENT" else a if isinstance(a, str) else "%d row(s), last %s" % (a[0][0], stamp(a[0][1]))))
    rows = q("SELECT broker_scope, MAX(date) FROM daily_state_per_broker GROUP BY broker_scope ORDER BY 1", label="daily_state_per_broker")
    print("  M14 daily_state_per_broker latest day per scope: %s" % (rows if isinstance(rows, str) else ", ".join("%s %s" % (word(s, ANY), stamp(t)) for s, t in rows) or "no rows"))
    for scope in SCOPES:
        r = q("SELECT date, daily_pnl_source, daily_pnl_available, fresh_reads_count, last_ingested_at, lifecycle_json "
              "FROM daily_state_per_broker WHERE broker_scope=? ORDER BY date DESC LIMIT 1", scope, label="daily_state_per_broker")
        if not isinstance(r, list) or not r:
            print("    %-11s %s" % (scope, r if r else "no row (M14 treats P&L and exposure as UNKNOWN)")); continue
        day, src, avail, fr, ing, lj = r[0]
        try: ex = (json.loads(lj) or {}).get("exposure_status") if lj else None
        except (ValueError, AttributeError): ex = "unparseable"
        print("    %-11s date=%s pnl_source=%s pnl_available=%s exposure_status=%s fresh_reads=%s last_ingested=%s" % (scope, stamp(day), word(src, ANY + ("unavailable",)),
              flag(avail), word(ex, ("exposure_fresh", "exposure_partial", "exposure_unknown", "absent", "unparseable")), number(fr), stamp(ing)))
    r = q("SELECT broker_scope, result, COUNT(*) FROM risk_decisions WHERE taken_at >= ? GROUP BY 1, 2 ORDER BY 1, 2", "2026-06-01", label="risk_decisions")
    print("  M14 risk_decisions since 2026-06-01: %s" % (r if isinstance(r, str) else ", ".join("%s %s x%d" % (word(s, ANY), word(x, ("allow", "block", "downgrade_then_block")), n) for s, x, n in r) or "none"))
    c.close()
main()
' "$APP/data/signals.db"
if [ -e "$APP/data/paper_lifecycles.db" ]; then
block "paper_lifecycles.db" "$PY" '
import sqlite3
c = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True)
t = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type=?", ("table",))]
K = ("loop_cycles", "loop_orders", "loop_order_events", "loop_meta", "loop_exec_claims", "paper_trade_outcomes", "paper_equity_snapshots", "sqlite_sequence")
print("  paper_lifecycles.db tables: %s; other tables: %d" % (", ".join(k for k in K if k in t) or "none", len([x for x in t if x not in K])))
' "$APP/data/paper_lifecycles.db"
else echo "  paper_lifecycles.db: absent (optional: the loop journal is created on the first loop run)"; fi
echo "  loop lock data/d2_loop.lock: $([ -e $APP/data/d2_loop.lock ] && echo present || echo absent)"

echo "== 6. M15.4 gateway health (systemd + TCP connect-and-close + config + log patterns; no IB API call)"
block "M15.4 gateway health" "$PY" '
os.chdir(sys.argv[1]); sys.path.insert(0, sys.argv[1])
with contextlib.redirect_stdout(io.StringIO()):
    from bot.gateway_health import assemble_health
    h = assemble_health()
print("  status=%s ready_for_ibkr_trading=%s mode=%s expected_port=%s login_error_detected=%s" % (word(h.get("status"), (
      "service_down", "service_active_port_closed", "service_active_login_error", "service_active_api_port_open", "unknown")), flag(h.get("ready_for_ibkr_trading")), word(h.get("mode"), ("paper", "live", "unknown")),
      number(h.get("expected_port")), flag(h.get("login_error_detected"))))
if h.get("mode") == "live": attention("the gateway health layer reports LIVE mode")
' "$APP"

echo "== 7. universe and focus (committed registry files; no network)"
block "universe" "$PY" '
os.chdir(sys.argv[1]); sys.path.insert(0, sys.argv[1])
with contextlib.redirect_stdout(io.StringIO()):
    from bot.universe.active_selection import get_scan_ready_symbols
    s = get_scan_ready_symbols()
assert s, "no scan-ready symbols"
print("  scan-ready symbols: %d; the loop default --focus-size 150 scans the first 150 alphabetically (%s..%s)" % (len(s), shape(s[0], r"[A-Z][A-Z.\-]{0,6}"), shape(s[min(149, len(s) - 1)], r"[A-Z][A-Z.\-]{0,6}")))
' "$APP"

echo "== RESULT"
if [ ${#ATT[@]} -eq 0 ]; then echo "P0 INVENTORY COMPLETE: no attention items. Nothing was changed. Send this output."; exit 0; fi
echo "P0 INVENTORY: ${#ATT[@]} attention item(s). Nothing was changed. Send this output:"
printf '  - %s\n' "${ATT[@]}"
exit 3

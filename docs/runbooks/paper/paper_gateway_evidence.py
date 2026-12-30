#!/usr/bin/env python3
"""IBKR PAPER phase P2 preparation: READ-ONLY evidence on why the gateway stopped and what a start would meet.

Adds only what the P0 inventory did not show. Run as root. It answers:
  1. what the 1 and 3 September stops were: automatic updates, a person, the bot, memory, or a start limit;
  2. whether a start could repeat a rejected login without end (IBKR locks accounts after repeated failures);
  3. when logins last worked and last failed, and whether an OLD failure in the log would make the health check
     report a healthy gateway as broken;
  4. whether the programs a start needs are present.
It starts, stops and changes nothing and makes no broker or network connection.
OUTPUT IS AN ALLOWLIST: times, counts, numbers, yes/no and event names from this file. No log text, account,
address, host name, user name or command line is printed.
Exit 0 = nothing needs attention; 3 = attention items (listed at the end); 2 = could not run or incomplete.
"""
import glob
import gzip
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

UNIT = "ibgateway.service"
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:[+-]\d\d:?\d\d|Z)", re.A)
IBC_TIME = re.compile(r"\[?(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)\b", re.A)
TAIL = 64 * 1024                      # the part of the log that bot/gateway_health.py reads
REJECTED = re.compile(r"Unrecognized\s+Username\s+or\s+Password|Login\s+Failed|Invalid\s+(?:username|password|credentials)|"
                      r"Authentication\s+(?:failed|error)|Username/Password\s+is\s+incorrect|Soft\s+lockout", re.I)
COMPLETED = re.compile(r"Login has completed", re.I)
# (window, UTC start, UTC end)
WINDOWS = (("1 September", "2026-09-01 06:30:00", "2026-09-01 07:05:00"), ("3 September", "2026-09-03 06:30:00", "2026-09-03 07:05:00"))
EVENTS = (                            # first match wins; the message part of a journal line only
    ("gateway: start refused, too many starts", r"ibgateway\.service: (?:Start request repeated too quickly|.*start-limit-hit)"),
    ("gateway: out of memory", r"(?:oom-kill|Out of memory).*(?:ibgateway|java)|ibgateway\.service: .*oom-kill"),
    ("gateway: stop requested", r"Stopping (?:ibgateway\.service|.*(?:Gateway|IBC))"),
    ("gateway: started", r"Started (?:ibgateway\.service|.*(?:Gateway|IBC))"),
    ("gateway: automatic restart scheduled", r"ibgateway\.service: Scheduled restart job"),
    ("gateway: program ended", r"ibgateway\.service: Main process exited"),
    ("gateway: marked failed", r"ibgateway\.service: Failed with result|Failed to start .*(?:ibgateway|Gateway|IBC)"),
    ("systemctl run on the gateway through sudo", r"COMMAND=\S*systemctl .*ibgateway"),
    ("automatic updates: started", r"Start(?:ing|ed) (?:apt-daily-upgrade|Daily apt upgrade)"),
    ("automatic updates: finished", r"Finished (?:apt-daily-upgrade|Daily apt upgrade)"),
    ("systemd re-executed or reloaded", r"^(?:Reloading|Reexecuting|Reload requested|systemd \d+\S* running in system mode)"),
    ("bot unit event", r"(?:Start|Stopp)(?:ed|ing) .*(?:algo-trader\.service|Algo Trad)"),
    ("server start or shutdown", r"Startup finished|System is (?:rebooting|powering down)|Reached target .*(?:[Ss]hutdown|[Rr]eboot)"),
    ("login over SSH", r"^Accepted (?:publickey|password)"),
)


WORDS = {"active", "inactive", "failed", "activating", "deactivating", "running", "dead", "auto-restart", "start", "stop-sigterm", "success", "exit-code",
         "signal", "core-dump", "timeout", "oom-kill", "start-limit-hit", "resources", "enabled", "disabled", "masked", "static", "always", "no",
         "on-failure", "on-success", "on-abnormal", "on-abort", "on-watchdog", "yes", "infinity"}


def run(*argv):
    r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=90, env=dict(os.environ, LC_ALL="C", TZ="UTC"))
    return r.returncode, r.stdout


def seconds(v):
    """systemd's '1min 30s' / 'infinity' -> seconds, None if unreadable."""
    if v == "infinity":
        return float("inf")
    unit = {"us": 1e-6, "ms": 1e-3, "s": 1, "min": 60, "h": 3600, "d": 86400, "w": 604800}
    parts = re.findall(r"(\d+(?:\.\d+)?)(us|ms|s|min|h|d|w)\b", v or "")
    if v == "0":
        return 0
    return sum(float(n) * unit[u] for n, u in parts) if parts and re.fullmatch(r"(?:\d+(?:\.\d+)?(?:us|ms|s|min|h|d|w)\s*)+", v) else None


def journal(lines):
    """[(time, event)] for recognised lines; also how many lines carried a time."""
    out, n = [], 0
    for l in lines:
        t = STAMP.match(l)
        if not t:
            continue
        n += 1
        msg = l[t.end():].strip().split(": ", 1)
        msg = msg[1] if len(msg) == 2 else ""
        for name, p in EVENTS:
            if re.search(p, msg):
                out.append((t.group(0)[:19].replace("T", " "), name))
                break
    return out, n


def update_runs(paths, days):
    """Automatic or manual package runs per day from apt's history: {day: [(start time, packages)]}. Names are not kept."""
    out = {d: [] for d in days}
    read = 0
    for p in paths:
        try:
            with (gzip.open if p.endswith(".gz") else open)(p, "rt", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        read += 1
        for b in text.split("\n\n"):
            m = re.search(r"^Start-Date: (\d{4}-\d\d-\d\d)\s+(\d\d:\d\d:\d\d)$", b, re.M | re.A)
            if m and m.group(1) in out:
                n = sum(len(re.findall(r":[a-z0-9]+ \(", x)) for x in re.findall(r"^(?:Upgrade|Install): (.*)$", b, re.M))
                out[m.group(1)].append((m.group(2), n))
    return {d: sorted(v) for d, v in out.items()}, read


def logins(path):
    done, bad, size = [], [], os.path.getsize(path)
    pos = 0
    with open(path, "rb") as f:
        for raw in f:
            l = raw.decode("utf-8", "replace")
            k = done if COMPLETED.search(l) else bad if REJECTED.search(l) else None
            if k is not None:
                t = IBC_TIME.match(l)
                k.append((t.group(1).replace("T", " ") if t else "no time", pos))
            pos += len(raw)
    return done, bad, size


def main(etc="/etc", log="/var/log", ibc="/opt/ibc", home="/root", proc="/proc", tmp="/tmp"):
    att = []

    def attention(m):
        att.append(m)
        print("  ATTENTION: " + m)

    def yes(v):
        return "yes" if v else "no"
    print("== IBKR PAPER gateway evidence (read-only)")
    if os.geteuid() != 0:
        print("run as root (read-only)")
        return 2

    print("== 1. unit limits in force")
    keys = ("ActiveState", "SubState", "Result", "ExecMainStatus", "NRestarts", "UnitFileState", "Restart", "RestartUSec", "StartLimitIntervalUSec",
            "StartLimitBurst", "NeedDaemonReload")
    rc, o = run("systemctl", "show", UNIT, "-p", ",".join(keys), "--no-pager")
    kv = dict(l.split("=", 1) for l in o.splitlines() if "=" in l)
    if rc or not kv.get("ActiveState"):
        attention("systemctl gave no state for the gateway unit")
    for k in keys:
        v = kv.get(k, "")
        print("  %s=%s" % (k, v if v in WORDS or re.fullmatch(r"\d{1,9}", v, re.A) or seconds(v) is not None else ("<empty>" if not v else "<other>")))
    active = kv.get("ActiveState") == "active"
    wait, span, burst = seconds(kv.get("RestartUSec")), seconds(kv.get("StartLimitIntervalUSec")), kv.get("StartLimitBurst", "")
    burst = int(burst) if re.fullmatch(r"\d{1,6}", burst, re.A) else None
    if kv.get("Restart") != "no":
        if None in (wait, span, burst):
            attention("the restart limit could not be worked out")
        else:
            # systemd refuses start number burst+1 inside the interval; restarts are at least `wait` apart.
            limited = bool(burst and span) and burst * wait < span
            print("  the limit could stop repeated starts after a rejected login: %s" % ("only if each attempt ends quickly" if limited else "no"))
            if not limited:
                attention("a rejected login would be retried without end (each restart waits longer than the limit's window): the start must be watched")
    with open(proc + "/stat") as f:
        b = [int(l.split()[1]) for l in f if l.startswith("btime ")]
    print("  server last started: %s UTC" % datetime.fromtimestamp(b[0], timezone.utc).strftime("%Y-%m-%d %H:%M"))

    print("== 2. the stops of 1 and 3 September (recognised events, UTC)")
    found = {}
    for name, a, z in WINDOWS:
        rc, o = run("journalctl", "--since", a, "--until", z, "--no-pager", "-o", "short-iso")
        ev, n = journal(o.splitlines())
        found[name] = [e for _, e in ev]
        print("  %s: %d journal line(s), %d recognised" % (name, n, len(ev)))
        for t, e in ev[-60:]:
            print("    %s  %s" % (t, e))
        if len(ev) > 60:
            print("    (first %d not shown)" % (len(ev) - 60))
        if rc or not n:
            attention("the journal for %s is empty or unreadable" % name)
    days = [a[:10] for _, a, _ in WINDOWS]
    runs, read = update_runs(sorted(glob.glob(log + "/apt/history.log*")), days)
    print("  apt history files read: %d" % read)
    if not read:
        attention("no apt history could be read")
    for d in days:
        print("    %s package runs: %s" % (d, ", ".join("%s (%d packages)" % r for r in runs[d]) or "none"))
    print("  needrestart installed: %s" % yes(os.path.exists("/usr/sbin/needrestart")))
    conf = ""
    for p in [etc + "/needrestart/needrestart.conf"] + sorted(glob.glob(etc + "/needrestart/conf.d/*.conf")):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                conf += "\n".join(l for l in f.read().splitlines() if not l.lstrip().startswith("#")) + "\n"
        except OSError:
            pass
    m = re.findall(r"\$nrconf\{restart\}\s*=\s*['\"]([ila])['\"]", conf)
    print("  needrestart mode: %s" % ({"a": "restarts services automatically", "l": "lists only", "i": "asks"}[m[-1]] if m else
                                      "not set (Ubuntu's default during automatic updates: restarts services)"))
    excluded = "ibgateway" in conf
    print("  gateway excluded from automatic restarts: %s" % yes(excluded))
    if not excluded and os.path.exists("/usr/sbin/needrestart"):
        attention("automatic updates may restart the gateway again (needs an exclusion before the unattended run)")
    s = found["3 September"]
    print("  3 September shows: automatic updates %s; start refused %s; a sudo command %s (a root shell leaves no such line); server restart %s; out of memory %s" % tuple(
        yes(x) for x in (any(e.startswith("automatic updates") for e in s) or bool(runs[days[1]]), "gateway: start refused, too many starts" in s,
                         "systemctl run on the gateway through sudo" in s, "server start or shutdown" in s, "gateway: out of memory" in s)))

    print("== 3. logins in the gateway log")
    p = log + "/ibgateway/ibgateway.log"
    try:
        done, bad, size = logins(p)
        print("  log size %.1f MiB; completed logins %d; rejected logins %d" % (size / 1048576, len(done), len(bad)))
        print("  last completed: %s" % (", ".join(t for t, _ in done[-3:]) or "none"))
        print("  last rejected:  %s" % (", ".join(t for t, _ in bad[-3:]) or "none"))
        if bad and (not done or bad[-1][1] > done[-1][1]):
            attention("the newest login result is a rejection: check the PAPER password before any start")
        stale = bool(bad) and bad[-1][1] >= size - TAIL
        print("  an old rejection is inside the part the health check reads: %s" % yes(stale))
        if stale and not active:
            attention("after a start the health check would report a login error from the old log: set the log aside first")
    except OSError as e:
        attention("the gateway log could not be read (%s)" % type(e).__name__)

    print("== 4. what a start needs")
    try:
        with open(ibc + "/start_ibgateway.sh", encoding="utf-8", errors="replace") as f:
            script = f.read()
        print("  start script: present, executable: %s" % yes(os.access(ibc + "/start_ibgateway.sh", os.X_OK)))
    except OSError:
        script = ""
        attention("the start script could not be read")
    v = re.search(r"^\s*(?:export\s+)?TWS_MAJOR_VRSN=[\"']?(\d{3,5})\b", script, re.M | re.A)
    have = sorted({os.path.basename(x) for x in glob.glob(home + "/Jts/ibgateway/*") if re.fullmatch(r"\d{3,5}", os.path.basename(x), re.A)})
    print("  gateway versions installed: %s; version the start script asks for: %s" % (", ".join(have) or "none in the usual folder", v.group(1) if v else "not stated"))
    if v and v.group(1) not in have:
        attention("the gateway version named by the start script was not found in the usual folder")
    elif v:
        print("  program files of that version: %d" % len(glob.glob("%s/Jts/ibgateway/%s/jars/*.jar" % (home, v.group(1)))))
    print("  IBC program: %s" % ("present" if os.path.exists(ibc + "/IBC.jar") else "not in the usual place"))
    x = False
    for d in os.listdir(proc):
        if d.isdigit():
            try:
                with open(os.path.join(proc, d, "cmdline"), "rb") as f:
                    a = f.read().split(b"\0")
            except OSError:
                continue
            x = x or (os.path.basename(a[0]) == b"Xvfb" and b":99" in a)
    print("  virtual display :99 running: %s; its lock file present: %s; the start script starts it: %s" % (
        yes(x), yes(os.path.exists(tmp + "/.X99-lock")), yes("Xvfb" in script)))
    if not x and "Xvfb" not in script:
        attention("the virtual display is not running and the start script does not start it")
    with open(proc + "/meminfo") as f:
        mem = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in f if ":" in l}
    print("  memory available: %d MiB; swap free: %d MiB" % (mem.get("MemAvailable", 0), mem.get("SwapFree", 0)))
    if mem.get("MemAvailable", 0) < 1024:
        attention("less than 1 GiB of memory is available (the gateway needs about that)")

    print("== RESULT")
    print("GATEWAY EVIDENCE COMPLETE: %d attention item(s). Nothing was changed." % len(att))
    for a in att:
        print("  - " + a)
    return 3 if att else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:                       # never a traceback: it can quote data
        print("GATEWAY EVIDENCE INCOMPLETE (%s). Nothing was changed." % type(e).__name__)
        code = 2
    sys.exit(code)

#!/usr/bin/env python3
"""IBKR PAPER plan, phase P0, acceptance test A1: READ-ONLY gateway time-zone evidence.

    /opt/algo-trader/venv/bin/python3 -I paper_p0_timezone.py        (as root on the VPS)

Why: IBKR's reqExecutions lists executions since midnight of the GATEWAY's day, so the paper P&L reader (PR #37) needs
the gateway's zone. This script collects every place that can set it and says whether they agree. It does not choose:
IBKR_GATEWAY_TZ is set later, by a separate approval, and is confirmed against the real gateway API in phase P2.

It changes nothing: files are opened for reading, and the only commands are `systemctl show` and `timedatectl show`.
No IB API connection, no network, no attach to the JVM (jcmd/jstack would start a thread in the gateway).

What it prints is an allowlist: time-zone names that exist in the IANA database, yes/no answers, counts, dates and
known directory names. Any other value is printed as <unrecognised>, any other path component as <dir>. Command lines,
environments, vmoptions, IBC files and logs are searched for the time-zone settings only and are never printed.

Exit 0 = one running gateway, all evidence present and in agreement, and the zone covers the UTC day during US trading
hours; 3 = attention items (missing, unreadable, unrecognised or conflicting evidence: always listed); 1 = could not run.
"""
import os
import re
import shlex
import subprocess
import sys
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

UNIT = "ibgateway.service"
DEFAULT_START_SCRIPT = "/opt/ibc/start_ibgateway.sh"
GATEWAY_LOG = "/var/log/ibgateway/ibgateway.log"
JAVA_OPTION_VARS = ("_JAVA_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS")
SHOWN_DIRS = {"", "opt", "ibc", "root", "home", "etc", "var", "log", "usr", "local", "share", "Jts", "ibgateway", "tws",
              "config", "scripts", "current", "latest"}
SHOWN_FILE = re.compile(r"(jts\.ini|config(\.(live|paper))?\.ini|[A-Za-z_]{2,20}\.sh|(tws|ibgateway)\.vmoptions|localtime"
                        r"|timezone|\d{3,4})\Z")
D_ZONE = re.compile(r"-Duser\.timezone=(\"[^\"]*\"|'[^']*'|[^\s\"']*)")
ZONES = available_timezones()


def usable(name):
    return name in ZONES and name not in ("localtime", "posixrules", "Factory")


def same_rules(a, b):
    """Equal UTC offsets around every hour-3 instant of the last and next year (US/Eastern = America/New_York)."""
    if a == b:
        return True
    t0 = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=366)
    za, zb = ZoneInfo(a), ZoneInfo(b)
    return all((t0 + timedelta(hours=h)).astimezone(za).utcoffset()
               == (t0 + timedelta(hours=h)).astimezone(zb).utcoffset() for h in range(0, 24 * 732, 3))


def uncovered_trading_days(zone, today=None):
    """Weekdays in the next 365 days on which the gateway's day (reqExecutions 'today') starts after UTC midnight at
    some moment between 09:30 and 16:30 New York time. Same rule as _gateway_day_start_utc in PR #37."""
    z, ny = ZoneInfo(zone), ZoneInfo("America/New_York")
    day, bad, n = today or datetime.now(timezone.utc).date(), 0, 0
    for i in range(365):
        d = day + timedelta(days=i)
        if d.weekday() > 4:
            continue
        n += 1
        for hhmm in ((h, m) for h in range(9, 17) for m in (0, 30)):
            if hhmm < (9, 30):
                continue
            now = datetime.combine(d, time(*hhmm), tzinfo=ny).astimezone(timezone.utc)
            local = now.astimezone(z)
            start = datetime(local.year, local.month, local.day, tzinfo=z).astimezone(timezone.utc)
            if start > now.replace(hour=0, minute=0, second=0, microsecond=0):
                bad += 1
                break
    return bad, n


class Inventory:
    def __init__(self, root="", run=None, out=print):
        self.root, self.out, self.att = root, out, []
        self.run = run or self._run
        self.evidence = []                       # (group, label, zone or None)

    # ── reading ────────────────────────────────────────────────────────────
    @staticmethod
    def _run(argv):
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=20, env=env)
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout if r.returncode == 0 else None

    def p(self, path):
        return self.root + path

    def text(self, path, limit=8_000_000):
        """File text; None if absent. Unreadable is an attention item (and None)."""
        try:
            with open(self.p(path), "rb") as f:
                size = os.fstat(f.fileno()).st_size
                if size > limit:
                    f.seek(size - limit)
                return f.read(limit).decode("utf-8", "replace")
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as e:
            self.attention("%s could not be read (%s)" % (self.show(path), type(e).__name__))
            return None

    # ── printing (allowlisted) ─────────────────────────────────────────────
    def attention(self, msg):
        if msg not in self.att:
            self.att.append(msg)
            self.out("  ATTENTION: " + msg)

    @staticmethod
    def show(path):
        parts = path.split("/")
        return "/".join([x if x in SHOWN_DIRS or SHOWN_FILE.match(x) else "<dir>" for x in parts[:-1]]
                        + [parts[-1] if parts[-1] in SHOWN_DIRS or SHOWN_FILE.match(parts[-1]) else "<file>"])

    def found(self, group, label, raw):
        """Record one explicit setting. Only a valid IANA name is ever printed."""
        name = raw.strip().strip("\"'").lstrip(":")
        if usable(name):
            self.evidence.append((group, label, name))
            self.out("  %-52s %s" % (label, name))
        else:
            self.evidence.append((group, label, None))
            self.out("  %-52s <unrecognised>" % label)
            self.attention("%s is set to something that is not an IANA time-zone name" % label)

    def java_zone(self, group, label, text):
        vals = D_ZONE.findall(text or "")
        for v in dict.fromkeys(vals):
            self.found(group, label + " -Duser.timezone", v)
        return bool(vals)

    # ── 1. host ────────────────────────────────────────────────────────────
    def host(self):
        self.out("== 1. host")
        td = self.run(["timedatectl", "show", "-p", "Timezone", "-p", "NTPSynchronized"])
        kv = dict(l.split("=", 1) for l in (td or "").splitlines() if "=" in l)
        if kv.get("Timezone"):
            self.found("host", "timedatectl", kv["Timezone"])
        else:
            self.attention("timedatectl gave no time zone")
        self.out("  clock synchronised: %s" % (kv.get("NTPSynchronized") if kv.get("NTPSynchronized") in ("yes", "no")
                                               else "unknown"))
        if kv.get("NTPSynchronized") != "yes":
            self.attention("the host clock is not confirmed as synchronised")
        try:
            target = os.readlink(self.p("/etc/localtime"))
            if "/zoneinfo/" in target:
                self.found("host", "/etc/localtime", target.split("/zoneinfo/", 1)[1])
            else:
                self.attention("/etc/localtime does not point into the zoneinfo directory")
        except OSError as e:
            self.attention("/etc/localtime is not a readable link (%s)" % type(e).__name__)
        etc = self.text("/etc/timezone")
        if etc is not None:
            self.found("host", "/etc/timezone", etc)
        mgr = self.run(["systemctl", "show", "-p", "Environment", "--value"])
        for v in self.env_values(mgr or "", ("TZ",)).get("TZ", []):
            self.found("config", "systemd manager environment TZ", v)

    @staticmethod
    def env_values(text, names):
        """{name: [values]} for the named variables only, from 'A=1 "B=x y"' text."""
        try:
            words = shlex.split(text)
        except ValueError:
            words = text.split()
        res = {}
        for w in words:
            k, eq, v = w.partition("=")
            if eq and k in names:
                res.setdefault(k, []).append(v)
        return res

    def env_settings(self, group, label, values):
        for v in values.get("TZ", []):
            self.found(group, label + " TZ", v)
        for k in JAVA_OPTION_VARS:
            for v in values.get(k, []):
                self.java_zone(group, "%s %s" % (label, k), v)

    # ── 2. unit, start script, IBC, vmoptions ──────────────────────────────
    def config(self):
        self.out("== 2. what the gateway would start with (unit, start script, IBC, vmoptions)")
        out = self.run(["systemctl", "show", UNIT, "-p", "LoadState", "-p", "ActiveState", "-p", "Environment",
                        "-p", "EnvironmentFiles", "-p", "ExecStart", "-p", "User"])
        kv = {}
        for l in (out or "").splitlines():
            k, eq, v = l.partition("=")
            if eq:
                kv.setdefault(k, []).append(v)
        one = {k: v[0] for k, v in kv.items()}
        if one.get("LoadState") != "loaded":
            self.attention("the gateway unit is not loaded or could not be read")
        state = one.get("ActiveState", "")
        self.out("  unit state: %s" % (state if state in ("active", "inactive", "failed", "activating", "deactivating")
                                       else "unknown"))
        self.env_settings("config", "unit Environment", self.env_values(one.get("Environment", ""),
                                                                        ("TZ",) + JAVA_OPTION_VARS))
        for v in kv.get("EnvironmentFiles", []):
            m = re.match(r"(/\S+)", v)
            if m:
                body = self.text(m.group(1))
                if body is None:
                    self.attention("an EnvironmentFile of the gateway unit is absent or unreadable")
                self.env_settings("config", "unit EnvironmentFile", self.assignments(body or ""))
        m = re.search(r"path=([^ ;]+)", one.get("ExecStart", ""))
        script = m.group(1) if m else DEFAULT_START_SCRIPT
        home = "/root" if one.get("User", "root") in ("", "root") else "/home/" + one["User"]

        # the start script and the IBC scripts it calls (one level of *.sh names is enough for IBC's layout)
        self.vars, bodies, todo, seen = {}, [], [script], set()
        while todo and len(seen) < 12:
            s = todo.pop(0)
            if s in seen:
                continue
            seen.add(s)
            body = self.text(s)
            if body is None:
                if s == script:
                    self.attention("the gateway start script is absent or unreadable")
                continue
            bodies.append(body)
            live = "\n".join(l for l in body.splitlines() if not l.lstrip().startswith("#"))
            vals = self.assignments(live)
            self.env_settings("config", self.show(s), vals)
            self.java_zone("config", self.show(s), re.sub(r"(?m)^.*_OPTIONS=.*$", "", live))
            for k in ("TWS_PATH", "TWS_SETTINGS_PATH", "IBC_PATH", "IBC_INI", "TWS_MAJOR_VRSN"):
                for v in vals.get(k, []):
                    if v and k not in self.vars:
                        self.vars[k] = v
            for flag, k in (("tws-path", "TWS_PATH"), ("tws-settings-path", "TWS_SETTINGS_PATH"),
                            ("ibc-path", "IBC_PATH"), ("ibc-ini", "IBC_INI")):
                for v in re.findall(r"--%s=[\"']?([^\s\"']+)" % flag, live):
                    if "$" not in v:
                        self.vars.setdefault(k, v)
            for ref in re.findall(r"[^\s\"';|&()]+\.sh\b", live):
                q = self.expand(ref, home)
                if q:
                    todo.append(q)

        dirs = []                                # settings directories, the one in use first
        for k in ("TWS_SETTINGS_PATH", "TWS_PATH"):
            if self.vars.get(k):
                d = self.expand(self.vars[k], home)
                if d:
                    dirs.append(d)
                else:
                    self.attention("%s in the start script could not be resolved" % k)
        ini = self.expand(self.vars.get("IBC_INI", ""), home)
        for f in dict.fromkeys(x for x in (ini, "/opt/ibc/config.ini") if x):
            body = self.text(f)
            if body is None:
                if f == ini:
                    self.attention("the IBC config named by the start script is absent or unreadable")
                continue
            for k, v in re.findall(r"(?m)^[ \t]*([A-Za-z]+)[ \t]*=[ \t]*(.*?)[ \t\r]*$", body):
                if re.search(r"time.?zone", k, re.I) and v:
                    self.found("config", "%s time-zone key" % self.show(f), v)
                if k == "IbDir" and v and f == (ini or f):
                    d = self.expand(v, home)
                    if d:
                        dirs.insert(0, d)
                        self.out("  %s sets IbDir (settings directory)" % self.show(f))
                    else:
                        self.attention("IbDir in the IBC config could not be resolved")
        for base in dict.fromkeys(dirs + [home + "/Jts", "/opt/ibgateway"]):
            for f in self.walk(base, (".vmoptions",), 3):
                live = "\n".join(l for l in (self.text(f) or "").splitlines() if not l.lstrip().startswith("#"))
                self.java_zone("config", self.show(f), live)
        self.settings_dirs, self.home = list(dict.fromkeys(dirs)), home
        if not any(g == "config" for g, _, _ in self.evidence):
            self.out("  no time-zone setting in the unit, scripts, IBC config or vmoptions")

    @staticmethod
    def assignments(text):
        res = {}
        for k, v in re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;#]*)",
                               text):
            res.setdefault(k, []).append(v.strip("\"'"))
        return res

    def expand(self, value, home):
        """Resolve ~, $HOME and variables set in the start script. '' if anything else is left."""
        v = value.strip().strip("\"'")
        for _ in range(4):
            v = re.sub(r"^~(?=/|$)", home, v)
            v = re.sub(r"\$\{?(\w+)\}?", lambda m: home if m.group(1) == "HOME"
                       else self.vars.get(m.group(1), m.group(0)), v)
        return v if v.startswith("/") and not re.search(r"[$`*?]", v) and "/../" not in v else ""

    def walk(self, base, suffixes, depth):
        """Files under base whose name ends in a suffix; links are not followed. Unreadable = attention."""
        res, todo = [], [(base, 0)]
        while todo:
            d, n = todo.pop(0)
            try:
                with os.scandir(self.p(d)) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError as e:
                self.attention("%s could not be listed (%s)" % (self.show(d + "/"), type(e).__name__))
                continue
            for e in entries:
                q = d.rstrip("/") + "/" + e.name
                if e.is_dir(follow_symlinks=False):
                    if n + 1 < depth:
                        todo.append((q, n + 1))
                elif e.name.endswith(suffixes):
                    res.append(q)
        return res

    # ── 3. running gateway ─────────────────────────────────────────────────
    def processes(self):
        self.out("== 3. the running gateway process (time-zone settings only)")
        self.running, self.proc_dirs = 0, []
        try:
            pids = sorted((d for d in os.listdir(self.p("/proc")) if d.isdigit()), key=int)
        except OSError as e:
            self.attention("the process list could not be read (%s)" % type(e).__name__)
            return
        for d in pids:
            base = "/proc/" + d
            try:
                with open(self.p(base + "/cmdline"), "rb") as f:
                    argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
                exe = os.path.basename(argv[0]) if argv else ""
                line = "\n".join(argv)
                if not (re.match(r"java|ibgateway|tws", exe) and re.search(r"ibgateway|ibcalpha|IBC\.jar|jtsConfigDir|/Jts\b",
                                                                          line, re.I)):
                    continue
                with open(self.p(base + "/environ"), "rb") as f:
                    env = {}
                    for item in f.read().split(b"\0"):
                        k, eq, v = item.decode("utf-8", "replace").partition("=")
                        if eq and k in ("TZ",) + JAVA_OPTION_VARS:
                            env.setdefault(k, []).append(v)
            except OSError as e:
                try:
                    os.stat(self.p(base))
                except (FileNotFoundError, ProcessLookupError):
                    continue                     # exited during the inspection
                except OSError:
                    pass
                self.attention("a process could not be inspected (%s), so a running gateway cannot be ruled out"
                               % type(e).__name__)
                continue
            self.running += 1
            tag = "gateway process #%d" % self.running
            before = len(self.evidence)
            for a in dict.fromkeys(a for a in argv if a.startswith("-Duser.timezone=")):
                self.found("process", tag + " -Duser.timezone", a.split("=", 1)[1])
            self.env_settings("process", tag, env)
            if len(self.evidence) == before:
                self.out("  %-52s %s" % (tag, "no explicit setting: the JVM uses the host zone"))
            dirs = [a.split("=", 1)[1] for a in argv if a.startswith("-DjtsConfigDir=")]
            self.proc_dirs += [x for x in dirs if x.startswith("/")]
        self.out("  gateway processes found: %d" % self.running)
        if self.running == 0:
            self.attention("no gateway process is running: only configuration evidence is available, "
                           "so the zone in actual use is NOT established")
        elif self.running > 1:
            self.attention("more than one gateway process is running")

    # ── 4. TWS settings ────────────────────────────────────────────────────
    def settings(self):
        self.out("== 4. gateway settings (jts.ini, the zone chosen in the gateway login)")
        used = list(dict.fromkeys(self.proc_dirs or self.settings_dirs[:1]))
        if self.proc_dirs and self.settings_dirs and self.proc_dirs[0].rstrip("/") != self.settings_dirs[0].rstrip("/"):
            self.attention("the running gateway uses another settings directory than the start script names")
        if not used:
            self.attention("the settings directory in use could not be determined")
        self.jts_used = 0
        for d in used:
            f = d.rstrip("/") + "/jts.ini"
            body = self.text(f)
            if body is None:
                self.attention("no readable jts.ini in the settings directory in use")
                continue
            vals = [v for v in re.findall(r"(?mi)^[ \t]*TimeZone[ \t]*=[ \t]*(.*?)[ \t\r]*$", body) if v]
            for v in dict.fromkeys(vals):
                self.found("jts", "in use: %s TimeZone" % self.show(f), v)
                self.jts_used += 1
            if not vals:
                self.attention("the jts.ini in use has no TimeZone: the gateway zone can only be inferred from the JVM")
            try:
                self.out("  in use: jts.ini last written %s UTC" % datetime.fromtimestamp(
                    os.stat(self.p(f)).st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M"))
            except OSError:
                pass
        others = []
        for base in dict.fromkeys(self.settings_dirs + self.proc_dirs + [self.home + "/Jts", "/opt/ibgateway", "/opt/ibc"]):
            others += self.walk(base, ("jts.ini",), 3)
        for f in dict.fromkeys(others):
            if os.path.dirname(f) in {d.rstrip("/") for d in used}:
                continue
            for v in dict.fromkeys(re.findall(r"(?mi)^[ \t]*TimeZone[ \t]*=[ \t]*(\S+)", self.text(f) or "")):
                self.found("other", "other copy: %s TimeZone" % self.show(f), v)
        log, names = self.text(GATEWAY_LOG), {}
        for v in re.findall(r"(?i)time.?zone\W{1,6}(?:is\W+)?([A-Za-z]+(?:/[A-Za-z0-9_+-]+)*)", log or ""):
            if usable(v) and "/" in v:
                names[v] = names.get(v, 0) + 1
        self.out("  gateway log: %s" % ("not present" if log is None else "zones named: " + (
            ", ".join("%s (%d)" % kv for kv in sorted(names.items())) or "none")))
        for v in names:
            self.evidence.append(("log", "gateway log", v))

    # ── result ─────────────────────────────────────────────────────────────
    def result(self):
        self.out("== 5. do the sources agree?")
        zones = {g: list(dict.fromkeys(z for gg, _, z in self.evidence if gg == g and z))
                 for g in ("host", "config", "process", "jts", "other", "log")}
        distinct = []
        for g in ("jts", "process", "config", "host", "other", "log"):
            for z in zones[g]:
                if not any(same_rules(z, d) for d in distinct):
                    distinct.append(z)
        for a in ("host", "config", "process", "jts"):
            if any(not same_rules(zones[a][0], z) for z in zones[a][1:]):
                self.attention("conflict inside one source (%s): %s" % (a, ", ".join(zones[a])))
        if len(distinct) > 1:
            self.attention("AMBIGUOUS: the sources name different zones: %s" % "; ".join(
                "%s = %s" % ({"jts": "gateway settings", "process": "running process", "config": "start configuration",
                              "host": "host", "other": "other jts.ini copy", "log": "gateway log"}[g], ", ".join(zones[g]))
                for g in ("jts", "process", "config", "host", "other", "log") if zones[g]))
        elif distinct:
            self.out("  every source found names %s (or a zone with the same rules)" % distinct[0])
        else:
            self.attention("no time-zone evidence was found")
        for z in distinct:
            bad, n = uncovered_trading_days(z)
            self.out("  if the gateway zone is %s: its day covers the UTC day in US trading hours on %d of %d weekdays"
                     % (z, n - bad, n))
            if bad:
                self.attention("if the gateway zone is %s, the paper P&L reader reports UNKNOWN and paper entries are "
                               "blocked on %d of %d weekdays" % (z, bad, n))
        self.out("  This is configuration evidence. The zone is confirmed only against the real gateway API (phase P2).")
        self.out("== RESULT")
        if not self.att:
            self.out("P0 TIME ZONE: consistent, %s. Nothing was changed. Send this output." % distinct[0])
            return 0
        self.out("P0 TIME ZONE: %d attention item(s). Nothing was changed. Send this output:" % len(self.att))
        for a in self.att:
            self.out("  - " + a)
        return 3

    def main(self):
        self.out("== IBKR PAPER P0 gateway time-zone evidence (read-only) at %s"
                 % datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.host()
        self.config()
        self.processes()
        self.settings()
        return self.result()


if __name__ == "__main__":
    if len(sys.argv) != 1:
        print("usage: paper_p0_timezone.py (no arguments)")
        sys.exit(1)
    if os.geteuid() != 0:
        print("run as root (read-only)")
        sys.exit(1)
    try:
        sys.exit(Inventory().main())
    except Exception as e:                       # never a traceback: it could quote file content
        print("P0 TIME ZONE: COULD NOT COMPLETE (%s). Nothing was changed." % type(e).__name__)
        sys.exit(1)

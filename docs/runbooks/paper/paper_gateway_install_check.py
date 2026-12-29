#!/usr/bin/env python3
"""IBKR PAPER phase P2, approval C0: is the gateway program where IBC will look for it? READ-ONLY.

The 29 December diagnostic looked for version 1037 only in ~/Jts/ibgateway/1037. IBC's own start script (ibcstart.sh 3.22)
accepts two places: <TWS path>/ibgateway/<version>, then <TWS path>/<version>. This check follows IBC's rules, step by step:
location, jars, options file, Java, IBC, settings, log folder, display. If neither place has the program it searches the
usual top folders for it. It reads names, sizes and a few settings; it runs nothing and starts nothing.
OUTPUT IS AN ALLOWLIST: known folder names (any other name is shown as <name>), numbers, dates, yes/no.
Exit 0 = everything a start needs is present; 3 = something is missing (listed); 2 = could not run or incomplete.
"""
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

UNIT = "ibgateway.service"
KNOWN = {"root", "home", "opt", "usr", "local", "srv", "var", "lib", "log", "bin", "Jts", "jts", "ibgateway", "tws", "ibc", "IBC", "jars", "java", "jre", "i4j_jres",
         "zulu", "scripts", ".install4j"}
SEARCH = ("/root", "/opt", "/home", "/usr/local", "/srv")
DEPTH = 6


def shown(path):
    return "/".join(p if not p or p in KNOWN or re.fullmatch(r"\d{3,5}", p, re.A) else "<name>" for p in path.split("/"))


def text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def setting(body, name):
    """The last plain assignment of a variable; None if there is none."""
    m = re.findall(r"^[ \t]*(?:export[ \t]+)?%s=(\"[^\"\n]*\"|'[^'\n]*'|[^\s;#]*)" % name, body or "", re.M)
    return m[-1].strip("\"'") if m else None


def expand(value, home, version):
    """~, $HOME and the version variable. Anything else unknown gives None."""
    v = re.sub(r"^~(?=/|$)", home, value)
    v = re.sub(r"\$\{HOME\}|\$HOME\b", home, v)
    v = re.sub(r"\$\{TWS_MAJOR_VRSN\}|\$TWS_MAJOR_VRSN\b", version or "", v)
    return None if re.search(r"[$`~*?]", v) or not v.startswith("/") else os.path.normpath(v)


def run(*argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=30, env=dict(os.environ, LC_ALL="C")).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def find_program(roots, version):
    out = []
    for top in roots:
        base = top.rstrip("/").count("/")
        for d, dirs, _ in os.walk(top):
            if d.count("/") - base >= DEPTH:
                dirs[:] = []
            dirs[:] = [x for x in dirs if x not in (".git", "node_modules", "site-packages", ".vscode-server", ".claude")]
            if os.path.basename(d) == version and os.path.isdir(os.path.join(d, "jars")):
                out.append(d)
                dirs[:] = []
    return out


def main(ibc="/opt/ibc", log="/var/log/ibgateway", root_home="/root", roots=SEARCH, which=None):
    from shutil import which as real_which
    which = which or real_which
    bad = []

    def need(ok, what, more=""):
        print("  %-8s %s%s" % ("ok" if ok else "MISSING", what, ": " + more if more else ""))
        if not ok:
            bad.append(what)
        return ok
    print("== P2 gateway installation (read-only)")
    if os.geteuid() != 0:
        print("run as root (read-only)")
        return 2

    print("== 1. what the start script asks for")
    start = text(ibc + "/start_ibgateway.sh")
    need(start is not None and os.access(ibc + "/start_ibgateway.sh", os.X_OK), "start script, executable")
    start = start or ""
    version = setting(start, "TWS_MAJOR_VRSN") or ""
    version = version if re.fullmatch(r"\d{3,5}", version, re.A) else ""
    need(version, "gateway version named", version)
    env = dict(l.split("=", 1) for l in run("systemctl", "show", UNIT, "-p", "User", "-p", "Environment").splitlines() if "=" in l)
    user = env.get("User", "")
    need(user in ("", "root"), "the service runs as root")
    home_set = re.search(r"(?:^|\s)\"?HOME=(\S+?)\"?(?:\s|$)", env.get("Environment", ""))
    home = home_set.group(1) if home_set and home_set.group(1).startswith("/") else root_home
    raw = setting(start, "TWS_PATH")
    uses_home = "$" in (raw or "") and "HOME" in (raw or "")
    print("  HOME given to the service: %s; the script's program path uses it: %s" % ("yes" if home_set or user else "not stated", "yes" if uses_home else "no"))
    tws = expand(raw, home, version) if raw else home + "/Jts"              # IBC's default when it is empty
    need(tws is not None, "program path understood", shown(tws) if tws else "it contains something this check does not resolve")
    called = re.search(r"\b(ibcstart|gatewaystart|displaybannerandlaunch)\.sh\b", start)
    need(called, "the script starts the gateway through IBC", called.group(0) if called else "")
    if uses_home and not (home_set or user) and not re.search(r"^[ \t]*(?:export[ \t]+)?HOME=", start, re.M):
        print("  note: if the service has no HOME, that path would begin at / instead; it worked on 3 September, so this is information only")

    print("== 2. the program, by IBC's own order")
    found = None
    if tws and version:
        for p, options in ((os.path.join(tws, "ibgateway", version), "ibgateway.vmoptions"), (os.path.join(tws, version), "tws.vmoptions")):
            there = os.path.isdir(p + "/jars")
            print("  %-34s %s" % (shown(p), "found" if there else "not there"))
            if there and found is None:
                found = (p, options)
    if not need(found is not None, "gateway program of that version"):
        others = find_program(roots, version) if version else []
        print("  elsewhere in the usual top folders: %s" % (", ".join(sorted(shown(p) for p in others)) or "none"))
    else:
        p, options = found
        jars = [os.path.join(p, "jars", f) for f in os.listdir(p + "/jars") if f.endswith(".jar")]
        empty = [j for j in jars if os.path.getsize(j) == 0]
        need(jars and not empty, "program files", "%d jar files, %d empty, %.0f MiB" % (len(jars), len(empty), sum(os.path.getsize(j) for j in jars) / 1048576))
        if jars:
            print("  newest program file: %s" % datetime.fromtimestamp(max(os.path.getmtime(j) for j in jars), timezone.utc).strftime("%Y-%m-%d"))
        need(os.path.isfile(os.path.join(p, options)), "options file that IBC reads in this place", options)
        need(os.path.isfile(p + "/.install4j/i4jruntime.jar"), "installer runtime")
        java = None
        given = setting(start, "JAVA_PATH")
        if given:
            g = expand(given, home, version)
            java = os.path.join(g, "java") if g else None
        else:
            for cfg in ("pref_jre.cfg", "inst_jre.cfg"):
                first = (text("%s/.install4j/%s" % (p, cfg)) or "").split("\n")[0].strip()
                if first and os.path.exists(first + "/bin/java"):
                    java = first + "/bin/java"
                    break
        # IBC's last fallback, a Java found on PATH, cannot work in 3.22: it appends /java to the program itself.
        need(java and os.access(java, os.X_OK), "Java that IBC will use", shown(java) if java else "")

    print("== 3. IBC, settings, log, display")
    need(os.path.isfile(ibc + "/IBC.jar"), "IBC program")
    need(os.path.isfile(ibc + "/scripts/ibcstart.sh"), "IBC start script")
    ini = setting(start, "IBC_INI")
    ini = expand(ini, home, version) if ini else home + "/ibc/config.ini"
    body = text(ini) if ini else None
    if need(body is not None, "settings file named by the start script"):
        need((setting(body, "TradingMode") or "").lower() == "paper", "settings file says paper")
        need((setting(body, "OverrideTwsApiPort") or "") in ("", "4002"), "API port 4002 or the paper default")
    sp = setting(start, "TWS_SETTINGS_PATH")
    sp = expand(sp, home, version) if sp else tws
    need(sp and os.path.isdir(sp), "gateway settings folder", shown(sp) if sp else "")
    need(os.path.isdir(log), "log folder")
    need(which("Xvfb"), "virtual display program")

    print("== RESULT")
    print("GATEWAY INSTALLATION: %s. Nothing was changed or started." % ("READY" if not bad else "NOT READY, %d item(s)" % len(bad)))
    for b in bad:
        print("  - " + b)
    return 3 if bad else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:                       # never a traceback: it can quote data
        print("GATEWAY INSTALLATION: INCOMPLETE (%s). Nothing was changed." % type(e).__name__)
        code = 2
    sys.exit(code)

#!/usr/bin/env python3
"""IBKR PAPER phase P2, approval C0: is the gateway program where IBC will look for it? READ-ONLY.

The 29 December diagnostic looked for version 1037 only in ~/Jts/ibgateway/1037. IBC's own start script (ibcstart.sh 3.22)
accepts two places: <TWS path>/ibgateway/<version>, then <TWS path>/<version>. This check follows IBC's rules, step by step:
location, jars, options file, Java, IBC, settings, log folder, display. If neither place has the program it searches the
usual top folders for it. It reads names, sizes and a few settings; it runs nothing and starts nothing.
OUTPUT IS AN ALLOWLIST: known folder names (any other name is shown as <name>), numbers, dates, yes/no.
What systemd says about the service is evidence too: if it cannot be read completely, or does not describe this gateway
running as root, the answer is INCOMPLETE or NOT READY, never READY.
Exit 0 = everything a start needs is present; 3 = something is missing (listed); 2 = could not run or incomplete.
"""
import os
import pwd
import re
import subprocess
import sys
from datetime import datetime, timezone

UNIT = "ibgateway.service"
KNOWN = {"root", "home", "opt", "usr", "local", "srv", "var", "lib", "log", "bin", "Jts", "jts", "ibgateway", "tws", "ibc", "IBC", "jars", "java", "jre", "i4j_jres",
         "zulu", "scripts", ".install4j"}
SEARCH = ("/root", "/opt", "/home", "/usr/local", "/srv")
DEPTH = 6
PROPERTIES = ("LoadState", "NeedDaemonReload", "User", "DynamicUser", "RootDirectory", "RootImage", "Environment", "EnvironmentFiles", "ExecStart")


class Unverified(Exception):
    """Something this check must know could not be read. The message is one of this file's own texts."""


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


def expand(value, home, version, tilde=None):
    """~, $HOME and the version variable, as bash does it. Anything else unknown gives None."""
    v = re.sub(r"^~(?=/|$)", lambda _: tilde if home is None else home, value)
    v = re.sub(r"\$\{HOME\}|\$HOME\b", lambda _: home or "", v)
    v = re.sub(r"\$\{TWS_MAJOR_VRSN\}|\$TWS_MAJOR_VRSN\b", version or "", v)
    return None if re.search(r"[$`~*?]", v) or not v.startswith("/") else os.path.normpath(v)


def unit_properties():
    """What systemd has loaded for the service. Every property must be answered exactly once; anything else is Unverified."""
    argv = ["systemctl", "show", UNIT] + ["--property=" + p for p in PROPERTIES]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=30, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.SubprocessError):
        raise Unverified("systemctl could not be run") from None
    if r.returncode != 0:
        raise Unverified("systemctl show failed")
    got = {}
    for line in r.stdout.splitlines():
        k, eq, v = line.partition("=")
        if not eq or k not in PROPERTIES or (k in got and k not in ("ExecStart", "EnvironmentFiles")):
            raise Unverified("systemctl gave an answer this check does not understand")
        got[k] = got[k] + "\n" + v if k in got else v
    # systemd leaves out a list that is empty; it never leaves out the others.
    missing = [p for p in PROPERTIES if p not in got and p not in ("ExecStart", "EnvironmentFiles")]
    if missing:
        raise Unverified("systemctl did not report: " + ", ".join(missing))
    return got


def service_home(props, start, root_home):
    """The HOME the start script really has: set by the script, by the unit, or by systemd when the unit names a user.
    None = systemd gives none (User= empty): then $HOME is empty in the script, while ~ still means root's folder."""
    own = setting(start, "HOME")
    if own is not None:
        return own if re.fullmatch(r"/[^$`~*?\s]*", own) else ""
    if props.get("EnvironmentFiles"):
        raise Unverified("the service reads an environment file, so its HOME is not certain")
    m = re.findall(r"(?:^|\s)\"?HOME=([^\s\"]*)", props["Environment"])
    if m:
        return m[-1] if m[-1].startswith("/") else ""
    return root_home if props["User"] else None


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


def main(ibc="/opt/ibc", log="/var/log/ibgateway", root_home=None, roots=SEARCH, which=None):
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

    root_home = root_home or pwd.getpwuid(0).pw_dir
    if not os.path.isdir(root_home):
        raise Unverified("root's home folder was not found")

    print("== 1. the service, as systemd has it loaded")
    props = unit_properties()
    if props["LoadState"] != "loaded":
        raise Unverified("systemd has not loaded the service")
    need(props["NeedDaemonReload"] == "no", "the loaded service is the one on disk")
    need(props["User"] in ("", "root", "0") and props["DynamicUser"] == "no", "the service runs as root")
    need(not props["RootDirectory"] and not props["RootImage"], "the service sees the normal file system")
    need(re.findall(r"path=(\S+) ;", props.get("ExecStart", "")) == [ibc + "/start_ibgateway.sh"], "the service runs the start script")

    print("== 2. what the start script asks for")
    start = text(ibc + "/start_ibgateway.sh")
    need(start is not None and os.access(ibc + "/start_ibgateway.sh", os.X_OK), "start script, executable")
    start = start or ""
    version = setting(start, "TWS_MAJOR_VRSN") or ""
    version = version if re.fullmatch(r"\d{3,5}", version, re.A) else ""
    need(version, "gateway version named", version)
    home = service_home(props, start, root_home)
    raw = setting(start, "TWS_PATH")
    print("  HOME of the service: %s" % ("none, so $HOME is empty there" if home is None else "unusable" if home == "" else "known"))
    # An empty path means IBC's own default, which it writes as ~/Jts.
    tws = expand(raw or "~/Jts", home, version, root_home)
    need(tws is not None, "program path understood", shown(tws) if tws else "it contains something this check does not resolve")
    called = re.search(r"\b(ibcstart|gatewaystart|displaybannerandlaunch)\.sh\b", start)
    need(called, "the script starts the gateway through IBC", called.group(0) if called else "")

    print("== 3. the program, by IBC's own order")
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
            g = expand(given, home, version, root_home)
            java = os.path.join(g, "java") if g else None
        else:
            for cfg in ("pref_jre.cfg", "inst_jre.cfg"):
                first = (text("%s/.install4j/%s" % (p, cfg)) or "").split("\n")[0].strip()
                if first and os.path.exists(first + "/bin/java"):
                    java = first + "/bin/java"
                    break
        # IBC's last fallback, a Java found on PATH, cannot work in 3.22: it appends /java to the program itself.
        need(java and os.access(java, os.X_OK), "Java that IBC will use", shown(java) if java else "")

    print("== 4. IBC, settings, log, display")
    need(os.path.isfile(ibc + "/IBC.jar"), "IBC program")
    need(os.path.isfile(ibc + "/scripts/ibcstart.sh"), "IBC start script")
    ini = setting(start, "IBC_INI")
    ini = expand(ini or "~/ibc/config.ini", home, version, root_home)
    body = text(ini) if ini else None
    if need(body is not None, "settings file named by the start script"):
        need((setting(body, "TradingMode") or "").lower() == "paper", "settings file says paper")
        need((setting(body, "OverrideTwsApiPort") or "") in ("", "4002"), "API port 4002 or the paper default")
    sp = setting(start, "TWS_SETTINGS_PATH")
    sp = expand(sp, home, version, root_home) if sp else tws
    need(sp and os.path.isdir(sp), "gateway settings folder", shown(sp) if sp else "")
    need(os.path.isdir(log), "log folder")
    need(which("Xvfb"), "virtual display program")

    print("== RESULT")
    print("GATEWAY INSTALLATION: %s. Nothing was changed or started." % ("READY" if not bad else "NOT READY, %d item(s)" % len(bad)))
    for b in bad:
        print("  - " + b)
    return 3 if bad else 0


def cli(*a):
    try:
        return main(*a)
    except Unverified as e:
        print("GATEWAY INSTALLATION: INCOMPLETE: %s. This is not a READY. Nothing was changed." % e)
    except Exception as e:                       # never a traceback: it can quote data
        print("GATEWAY INSTALLATION: INCOMPLETE (%s). This is not a READY. Nothing was changed." % type(e).__name__)
    return 2


if __name__ == "__main__":
    sys.exit(cli())

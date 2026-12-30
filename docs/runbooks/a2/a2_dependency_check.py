#!/usr/bin/env python3
"""Gate A-2 dependency evidence: READ-ONLY. Run as root with the bot's virtualenv Python (-I -B).

Answers four questions about the failing `pip check`:
  1. every conflict pip reports, not only its last line, cross-checked by an independent calculation;
  2. what installed pandas-ta, what it needs and what needs it;
  3. whether any application file, operational script, unit, cron entry or running process uses it;
  4. whether removing pandas-ta ALONE clears the conflicts, and whether an exact offline rollback is possible.
It installs, removes and changes nothing, imports no application code and makes no network call.
OUTPUT IS AN ALLOWLIST: package names, versions, requirement strings, counts, yes/no, and paths of files tracked in
the public repository. Other files are reported by location and count only. File contents are never printed.
Exit 0 = no conflict; 3 = conflicts or attention items (listed at the end); 2 = could not run or incomplete.
"""
import csv
import importlib.metadata as md
import mmap
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

TARGET = "pandas-ta"
PINNED = {"pandas": "2.2.3", "numpy": "1.26.4"}
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
VER = r"[A-Za-z0-9][A-Za-z0-9.!+_-]{0,59}"
REQ = r"[A-Za-z0-9<>=~!][A-Za-z0-9 ._,;:<>=!~()\[\]*+'\"-]{0,199}"
USE = re.compile(rb"pandas[_-]ta(?![A-Za-z0-9])")
# Tool and cache folders: editor servers and saved terminal output, which quotes this very finding.
SKIP = {".git", "__pycache__", "node_modules", ".claude", ".vscode-server", ".cursor-server", ".cache", ".npm",
        "algo-trader-runbooks"}                              # where the approved runbook copies are kept
TEXT = {".py", ".sh", ".ipynb", ".txt", ".toml", ".cfg", ".ini", ".service", ".timer", ".conf", ".yml", ".yaml", ".js", ""}
HERE = os.path.dirname(os.path.realpath(__file__))       # this script names the package; it is not a user of it


def canon(n):
    return re.sub(r"[-_.]+", "-", n or "").lower()


def safe(v, pattern):
    v = (v or "").strip()
    return v if re.fullmatch(pattern, v, re.A) else ("<empty>" if not v else "<other>")


def packaging():
    """The `packaging` library, or the copy that pip carries."""
    try:
        from packaging.requirements import Requirement
    except ImportError:
        from pip._vendor.packaging.requirements import Requirement
    return Requirement


def installed():
    """name -> distribution; the second value lists names found twice (a damaged environment)."""
    out, twice = {}, []
    for d in md.distributions():
        n = canon(d.metadata["Name"])
        if n in out:
            twice.append(n)
        else:
            out[n] = d
    return out, twice


def requirements(dist, Requirement):
    """(requirement, active) pairs; `active` is False for extras and other platforms."""
    out = []
    for raw in dist.requires or []:
        r = Requirement(raw)
        out.append((r, r.marker is None or r.marker.evaluate({"extra": ""})))
    return out


def conflicts(dists, Requirement, without=()):
    out = []
    for n, d in sorted(dists.items()):
        if n in without:
            continue
        for r, active in requirements(d, Requirement):
            if not active:
                continue
            k = canon(r.name)
            if k not in dists or k in without:
                out.append((n, str(r), "not installed"))
            elif not r.specifier.contains(dists[k].version, prereleases=True):
                out.append((n, str(r), dists[k].version))
    return out


def needed_by(dists, Requirement, target):
    """Every installed package whose metadata names `target`, active or only through an extra."""
    out = []
    for n, d in sorted(dists.items()):
        kinds = {active for r, active in requirements(d, Requirement) if canon(r.name) == target}
        if kinds:
            out.append((n, "required" if True in kinds else "optional extra only"))
    return out


def files_of(dist):
    """(paths, problem) from RECORD."""
    text = dist.read_text("RECORD")
    if not text:
        return [], "no RECORD file"
    return [Path(os.path.normpath(dist.locate_file(row[0]))) for row in csv.reader(text.splitlines()) if row], None


def rollback_readiness(dists, target, prefix):
    """Can the package be archived file by file and put back exactly?"""
    paths, problem = files_of(dists[target])
    if problem:
        return dict(ok=False, why=problem, files=0, bytes=0)
    prefix = Path(prefix)
    mine = set(paths)
    outside = [p for p in paths if prefix not in p.parents]
    missing = [p for p in paths if not p.is_file() and p.suffix != ".pyc"]
    shared = set()
    for n, d in dists.items():
        if n != target:
            shared |= mine & set(files_of(d)[0])
    size = sum(p.stat().st_size for p in paths if p.is_file())
    why = ", ".join("%d %s" % (len(v), t) for v, t in ((outside, "file(s) outside the virtualenv"), (missing, "missing file(s)"),
                                                       (shared, "file(s) shared with another package")) if v)
    return dict(ok=not why, why=why, files=len(paths), bytes=size)


def scan(root, tracked=frozenset(), skip_dirs=(), only=None):
    """Files under root that mention the package. Returns (tracked hits, other hits, files read, unreadable)."""
    hits, other, n, bad = [], [], 0, 0
    skip_dirs = {os.path.realpath(s) for s in skip_dirs} | {HERE}
    if os.path.isfile(root):
        walk = [(os.path.dirname(root), [], [os.path.basename(root)])]
    else:
        def failed(_):
            nonlocal bad
            bad += 1
        walk = os.walk(root, onerror=failed)
    for base, dirs, names in walk:
        dirs[:] = [d for d in dirs if d not in SKIP and os.path.realpath(os.path.join(base, d)) not in skip_dirs
                   and not os.path.isfile(os.path.join(base, d, "pyvenv.cfg"))]
        for f in names:
            p = os.path.join(base, f)
            ext = os.path.splitext(f)[1].lower()
            if ext not in (only or TEXT) or f.startswith(".env") or not os.path.isfile(p):
                continue
            if ext == ".txt" and p not in tracked and "requirements" not in f.lower():       # logs and saved output
                continue
            try:
                with open(p, "rb") as h:
                    if not ext and b"\0" in h.read(8192):          # a compiled program, not a script
                        continue
                    h.seek(0)
                    found = os.path.getsize(p) and USE.search(mmap.mmap(h.fileno(), 0, access=mmap.ACCESS_READ))
            except (OSError, ValueError):
                bad += 1
                continue
            n += 1
            if found:
                (hits if p in tracked else other).append(p)
    return hits, other, n, bad


def processes_using(proc="/proc", libs=("llvmlite", "pandas_ta")):
    """PIDs with a library that importing pandas-ta loads. pandas-ta itself is pure Python; it imports numba -> llvmlite."""
    out, bad = [], 0
    for d in os.listdir(proc):
        if not d.isdigit():
            continue
        try:
            with open(os.path.join(proc, d, "maps"), errors="replace") as f:
                if any(("/%s" % lib) in l for l in f for lib in libs):
                    out.append(int(d))
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            bad += 1
    return out, bad


def main(app="/opt/algo-trader", places=None):
    att = []

    def attention(m):
        att.append(m)
        print("  ATTENTION: " + m)
    app = os.path.realpath(app)
    Requirement = packaging()
    dists, twice = installed()
    print("== Gate A-2 dependency evidence (read-only)")
    print("  python %s; %d installed packages" % (sys.version.split()[0], len(dists)))
    if os.path.realpath(sys.prefix) != os.path.join(app, "venv"):
        attention("this is not the bot's virtualenv Python")
    if twice:
        attention("package installed twice: %s" % ", ".join(safe(t, NAME) for t in twice))

    print("== 1. pip check, complete")
    r = subprocess.run([sys.executable, "-I", "-B", "-m", "pip", "--disable-pip-version-check", "--no-cache-dir", "check"],
                       capture_output=True, text=True, errors="replace", timeout=180, cwd="/")
    known = re.compile(r"No broken requirements found\.|%s %s (?:has requirement %s, but you have %s %s\.|requires %s, which is not installed\.)"
                       % (NAME, VER, REQ, NAME, VER, NAME), re.A)
    ls = [l for l in r.stdout.splitlines() if l.strip()]
    for l in ls:
        print("  " + (l if known.fullmatch(l) else "<a line of another form, not shown>"))
    print("  pip check exit code: %d; lines: %d" % (r.returncode, len(ls)))
    if r.returncode not in (0, 1) or not ls:
        attention("pip check itself did not run correctly")

    print("== 2. independent calculation from package metadata")
    now = conflicts(dists, Requirement)
    for n, req, have in now:
        print("  %s %s needs %s; installed: %s" % (safe(n, NAME), safe(dists[n].version, VER), safe(req, REQ), safe(have, VER + "|not installed")))
        att.append("conflict: %s needs %s" % (safe(n, NAME), safe(req, REQ)))
    print("  conflicts: %d" % len(now))
    if bool(now) != (r.returncode == 1):
        attention("pip check and the independent calculation disagree")
    for n, v in PINNED.items():
        have = dists[n].version if n in dists else "not installed"
        print("  %s %s (tested version %s)" % (n, safe(have, VER + "|not installed"), v))
        if have != v:
            attention("%s is not the tested version" % n)
    if os.path.isfile(app + "/requirements.txt"):
        for raw in open(app + "/requirements.txt", encoding="utf-8", errors="replace"):
            raw = raw.split("#")[0].strip()
            if raw:
                q = Requirement(raw)
                k = canon(q.name)
                if k not in dists or not q.specifier.contains(dists[k].version, prereleases=True):
                    attention("requirements.txt asks for %s; installed: %s" % (safe(raw, REQ), safe(dists[k].version, VER) if k in dists else "nothing"))

    print("== 3. %s" % TARGET)
    if TARGET not in dists:
        print("  not installed")
        return finish(att)
    d = dists[TARGET]
    print("  version %s; Requires-Python %s" % (safe(d.version, VER), safe(d.metadata.get("Requires-Python"), REQ)))
    for q in d.requires or []:
        print("  needs %s" % safe(q, REQ))
    print("  installed by: %s; asked for by name: %s; from a URL or local path: %s" % (
        safe(d.read_text("INSTALLER"), NAME), "yes" if d.read_text("REQUESTED") is not None else "no",
        "yes" if d.read_text("direct_url.json") else "no"))
    users = needed_by(dists, Requirement, TARGET)
    print("  installed packages that need it: %s" % (", ".join("%s (%s)" % (safe(n, NAME), k) for n, k in users) or "none"))
    if any(k == "required" for _, k in users):
        attention("another installed package requires %s" % TARGET)
    deps = {canon(q.name) for q, active in requirements(d, Requirement) if active}
    for k in sorted(deps):
        o = [n for n, kind in needed_by(dists, Requirement, k) if n != TARGET and kind == "required"]
        print("  its dependency %s: also needed by %s" % (safe(k, NAME), ", ".join(safe(x, NAME) for x in o) or "nothing else (would stay installed; harmless)"))

    print("== 4. use")
    git = subprocess.run(["git", "-c", "safe.directory=" + app, "-C", app, "ls-files", "-z"], capture_output=True, timeout=60)
    if git.returncode != 0:
        attention("the list of tracked files could not be read")
    tracked = {os.path.join(app, os.fsdecode(p)) for p in git.stdout.split(b"\0") if p}
    venv = os.path.join(app, "venv")
    own = [str(p) for p in {x for x in files_of(d)[0]}]
    own_dirs = {os.path.dirname(p) for p in own if os.sep + "site-packages" + os.sep in p}
    site = os.path.realpath(d.locate_file(""))
    places = places or (("application folder", app, (venv,)), ("other installed packages", site, tuple(own_dirs - {site})),
                        ("other folders in /opt", "/opt", (app,)), ("root's home folder", "/root", ()), ("home folders", "/home", ()),
                        ("systemd units", "/etc/systemd", ()), ("cron", "/etc/cron.d", ()), ("daily cron", "/etc/cron.daily", ()),
                        ("cron table", "/etc/crontab", ()), ("user cron tables", "/var/spool/cron", ()), ("local commands", "/usr/local/bin", ()))
    used = 0
    for what, root, skip in places:
        if not os.path.exists(root):
            print("  %-26s absent" % what)
            continue
        only = {".py"} if root == site else None
        hits, other, n, bad = scan(root, tracked, skip, only)
        used += len(hits) + len(other)
        print("  %-26s files read %d, unreadable %d, mentions: tracked %d, other %d" % (what, n, bad, len(hits), len(other)))
        for p in sorted(hits):
            print("    " + safe(os.path.relpath(p, app), r"[A-Za-z0-9_./-]{1,200}"))
        if hits or other:
            attention("%s mentions the package in %d file(s)" % (what, len(hits) + len(other)))
        if bad:
            attention("%s: %d file(s) or folder(s) could not be checked" % (what, bad))
        if root == app and not n:
            attention("no application file was read")
    pids, bad = processes_using()
    print("  running processes that loaded its libraries: %d; processes that could not be checked: %d" % (len(pids), bad))
    if pids:
        attention("a running process has loaded pandas-ta's libraries")
    if bad:
        attention("%d process(es) could not be checked" % bad)

    print("== 5. effect of removing only %s (calculated, nothing removed)" % TARGET)
    after = conflicts(dists, Requirement, without=(TARGET,))
    print("  conflicts now: %d; after removal: %d" % (len(now), len(after)))
    for n, req, have in after:
        print("    remaining: %s needs %s; installed: %s" % (safe(n, NAME), safe(req, REQ), safe(have, VER + "|not installed")))
    rb = rollback_readiness(dists, TARGET, sys.prefix)
    print("  exact offline rollback possible: %s (%d files, %.1f MiB)%s" % ("yes" if rb["ok"] else "NO", rb["files"], rb["bytes"] / 1048576, "; " + rb["why"] if rb["why"] else ""))
    if not rb["ok"]:
        attention("an exact rollback is not assured")
    clean = not (used or pids or bad or any(k == "required" for _, k in users) or after or git.returncode) and rb["ok"]
    print("  REMOVAL SUPPORTED BY THIS EVIDENCE: %s" % ("yes" if clean else "NO"))
    return finish(att)


def finish(att):
    print("== RESULT")
    print("DEPENDENCY EVIDENCE COMPLETE: %d item(s). Nothing was changed." % len(att))
    for a in att:
        print("  - " + a)
    return 3 if att else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as e:                       # never a traceback: it can quote data
        print("DEPENDENCY EVIDENCE INCOMPLETE (%s). Nothing was changed." % type(e).__name__)
        code = 2
    sys.exit(code)

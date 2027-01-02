"""tools/operations/day_evidence.py — M21 C-4: what system is running, and did somebody touch it? One record after every monitor run.

Started by algo-paper-monitor.service as ExecStartPost, so a record made by the service also proves that a monitor run finished.
Each record holds
  setup       a digest over everything that decides how the system trades: the commit, a check of every tracked file against that
              commit, extra program files, Python and package versions, the systemd units as loaded, the risk settings, and a
              fingerprint of the settings files (.env, the gateway's *.ini and *.sh). None = not proven, with the reason;
  operation   traces of manual work: server restart, gateway and timer starts, the allow-files, the kill switches, the paper
              authorisation, and remote logins (their number and times only: no names, no addresses).
Nothing secret is stored: settings files appear only as a keyed fingerprint (HMAC), and the key never leaves the database.
The records form a hash chain, so a later change of an old record is visible. That does not protect against somebody who, as
root, rewrites the whole chain; only a chain end that was published earlier shows that.

  venv/bin/python3 -I -B tools/operations/day_evidence.py record     write one record to data/day_evidence.db
  venv/bin/python3 -I -B tools/operations/day_evidence.py show       print what would be recorded; writes nothing
No broker, no network. Exit 0 = the setup is proven, 1 = it is not (the reason is printed), 2 = the record failed.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parents[2]
STATE = Path("/var/lib/algo-trader")
GATEWAY = "ibgateway.service"
TIMERS = ("algo-paper-loop.timer", "algo-paper-monitor.timer", "algo-paper-daily.timer")
UNITS = tuple(t.replace(".timer", ".service") for t in TIMERS) + TIMERS + (GATEWAY,)
ALLOW = ("ALLOW_PAPER_LOOP", "ALLOW_PAPER_MONITOR")
GATEWAY_DIR = Path("/opt/ibc")
PROGRAM = (".py", ".pth", ".so", ".sh", ".pyc")
NOT_OURS = {".git", "venv", ".venv", "node_modules", "__pycache__"}
Run = Callable[[Sequence[str]], str]


def canonical(o: Any) -> str:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(o: Any) -> str:
    return hashlib.sha256(canonical(o).encode()).hexdigest()


def run(argv: Sequence[str]) -> str:
    """Output of a read-only system command. Any failure raises: nothing is guessed from half an answer."""
    env = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "TZ": "UTC", "GIT_OPTIONAL_LOCKS": "0", "SYSTEMD_PAGER": "", "HOME": "/root"}
    return subprocess.run(list(argv), check=True, capture_output=True, timeout=30, env=env, stdin=subprocess.DEVNULL).stdout.decode()


class NotProven(Exception):
    pass


class Altered(NotProven):
    """Not only unproven: the program files are known to be different. That counts as a change of the system."""


# --- which system is running -----------------------------------------------------------------------------------------

def checkout(repo: Path, run: Run) -> str:
    """The commit, after comparing every tracked file with it. Git's own index is not asked: it can be told to look away."""
    git = ["git", "-C", str(repo)]
    commit = run(git + ["rev-parse", "HEAD"]).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise NotProven("the commit cannot be read")
    tracked, wrong = set(), []
    for line in run(git + ["ls-tree", "-r", "-z", "--full-tree", commit]).split("\0"):
        if not line:
            continue
        head, name = line.split("\t", 1)
        mode, kind, want = head.split()
        tracked.add(name)
        p = repo / name
        try:
            if kind != "blob":
                raise NotProven("the repository contains a submodule")
            st = os.lstat(p)
            if mode == "120000":
                body = os.readlink(p).encode() if stat.S_ISLNK(st.st_mode) else None
            else:
                body = p.read_bytes() if stat.S_ISREG(st.st_mode) and bool(st.st_mode & 0o100) == (mode == "100755") else None
        except OSError:
            body = None
        if body is None or hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest() != want:
            wrong.append(name)
    for top, dirs, files in os.walk(repo):
        rel = Path(top).relative_to(repo)
        for d in dirs:
            if d not in NOT_OURS and (Path(top) / d).is_symlink() and str(rel / d) not in tracked:
                wrong.append(str(rel / d))
        dirs[:] = [d for d in dirs if d not in NOT_OURS]
        wrong += [str(rel / f) for f in files if f.endswith(PROGRAM) and str(rel / f) not in tracked]
    if wrong:
        raise Altered("%d file(s) are not those of the commit: %s" % (len(wrong), ", ".join(sorted(wrong)[:5])))
    return commit


def packages() -> str:
    """Every installed package by its own list of files and their hashes (its name and version are part of the paths)."""
    lists = [d.read_text("RECORD") or d.read_text("METADATA") for d in metadata.distributions()]
    if not lists or None in lists:
        raise NotProven("the installed packages cannot be listed")
    return digest(sorted(hashlib.sha256(x.encode()).hexdigest() for x in lists if x))


def fingerprint(key: bytes, p: Path) -> str:
    try:
        return hmac.new(key, p.read_bytes(), hashlib.sha256).hexdigest()
    except FileNotFoundError:
        return "absent"


def show_units(run: Run) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    want = "Id,LoadState,FragmentPath,DropInPaths,NeedDaemonReload,UnitFileState,InvocationID,NRestarts,ActiveEnterTimestampMonotonic"
    for block in run(["systemctl", "show", "-p", want, *UNITS]).strip().split("\n\n"):
        d = dict(x.split("=", 1) for x in block.splitlines() if "=" in x)
        out[d.get("Id", "")] = d
    if set(out) != set(UNITS):
        raise NotProven("the systemd units cannot be read")
    return out


def units_setup(units: Mapping[str, Mapping[str, str]], key: bytes) -> Dict[str, Any]:
    res = {}
    for n in UNITS:
        u = units[n]
        if u.get("LoadState") != "loaded" or not u.get("FragmentPath"):
            raise NotProven("%s is not installed" % n)
        if u.get("NeedDaemonReload") != "no":
            raise NotProven("%s was changed on disk but not loaded" % n)
        files = [u["FragmentPath"], *u.get("DropInPaths", "").split()]
        res[n] = [[f, fingerprint(key, Path(f))] for f in files]
        if any(h == "absent" for _, h in res[n]):
            raise NotProven("a file of %s is missing" % n)
    return res


def policy(data: Path) -> Dict[str, Any]:
    c = sqlite3.connect("file:%s?mode=ro" % str(data / "signals.db").replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=10)
    try:
        row = c.execute("SELECT value FROM portfolio_risk_state WHERE key='broker_allocation_policy'").fetchone()
    finally:
        c.close()
    p = json.loads(row[0]) if row else {}
    if not isinstance(p, dict):
        raise ValueError("policy")
    return p


def split_policy(p: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The risk settings (part of the system) and the daily authorisation and kill switches (operation)."""
    keep, moving = json.loads(json.dumps(p)), {}
    for lane in ("global", "ibkr_paper"):
        for k in ("auto_trading_enabled", "auto_trading_enabled_until_utc"):
            if isinstance(keep.get(lane), dict) and k in keep[lane]:
                moving["%s.%s" % (lane, k)] = keep[lane].pop(k)
    for lane, block in keep.items():
        if isinstance(block, dict) and "kill_switch" in block:
            moving["%s.kill_switch" % lane] = block.pop("kill_switch")
    return keep, moving


def setup(repo: Path, data: Path, key: bytes, run: Run, gateway: Path) -> Dict[str, Any]:
    from tools.operations.market_calendar import load
    return dict(commit=checkout(repo, run), python=sys.version.split()[0], packages=packages(), units=digest(units_setup(show_units(run), key)),
                risk_settings=digest(split_policy(policy(data))[0]), calendar=load()[1],
                settings=dict({".env": fingerprint(key, repo / ".env")}, **{p.name: fingerprint(key, p) for p in sorted(gateway.glob("*")) if p.suffix in (".ini", ".sh")}))


# --- did somebody touch it ------------------------------------------------------------------------------------------

def remote_logins(run: Run, since: datetime, until: datetime) -> List[str]:
    """The times of accepted SSH logins. Name and address stay in the system's own log."""
    out = []
    for line in run(["journalctl", "-q", "--no-pager", "-o", "json", "--since", "@%d" % since.timestamp(), "--until", "@%d" % (until.timestamp() + 1), "-t", "sshd", "-t", "sshd-session"]).splitlines():
        m = json.loads(line)
        text = m.get("MESSAGE")
        if isinstance(text, list):                           # journald gives bytes for text that is not clean
            text = bytes(text).decode(errors="replace")
        if str(text).startswith("Accepted "):
            out.append(datetime.fromtimestamp(int(m["__REALTIME_TIMESTAMP"]) / 1e6, timezone.utc).isoformat())
    return sorted(out)


def operation(data: Path, state: Path, since: datetime, now: datetime, run: Run, boot: Path = Path("/proc/sys/kernel/random/boot_id")) -> Dict[str, Any]:
    """Every part is read on its own; what cannot be read is None and later counts as "not proven"."""
    def part(f: Callable[[], Any]) -> Any:
        try:
            return f()
        except (OSError, ValueError, KeyError, TypeError, NotProven, sqlite3.Error, subprocess.SubprocessError):
            return None

    def allow() -> Dict[str, Any]:
        return {n: (state / n).stat().st_ctime_ns if (state / n).exists() else 0 for n in ALLOW}

    def gateway() -> Dict[str, Any]:
        u = show_units(run)[GATEWAY]
        return dict(start=u["InvocationID"], automatic=int(u["NRestarts"]))

    def logins() -> List[str]:
        if not run(["journalctl", "-q", "--no-pager", "-o", "cat", "-n", "1", "--since", "@%d" % since.timestamp()]).strip():
            raise NotProven("the system log is empty")       # silence is no proof that nobody came
        return remote_logins(run, since, now)

    def people() -> int:
        n = 0
        for line in run(["loginctl", "list-sessions", "--no-legend", "--no-pager"]).splitlines():
            if line.split():
                d = dict(x.split("=", 1) for x in run(["loginctl", "show-session", line.split()[0], "-p", "Service", "-p", "State"]).splitlines() if "=" in x)
                n += d["State"] != "closing" and d["Service"] not in ("cron", "crond", "systemd-user")
        return n

    def kill() -> Any:
        return hashlib.sha256((data / "kill_switch.json").read_bytes()).hexdigest()

    return dict(boot=part(lambda: boot.read_text().strip() or None), gateway=part(gateway), allow=part(allow), kill_file=part(kill),
                timers=part(lambda: {t: show_units(run)[t]["ActiveEnterTimestampMonotonic"] for t in TIMERS}),
                loss_limit=part(lambda: float(policy(data)["ibkr"]["max_daily_loss"])),       # the limit in force, which may be lower than the signed one
                policy=part(lambda: split_policy(policy(data))[1]), logins=part(logins), sessions=part(people))


# --- the database -----------------------------------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence_key (id INTEGER PRIMARY KEY CHECK (id=1), key BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS day_evidence (seq INTEGER PRIMARY KEY, body TEXT NOT NULL, chain TEXT NOT NULL);
"""


def link(prev: str, body: str) -> str:
    return hashlib.sha256((prev + "\n" + body).encode()).hexdigest()


def read(db: Path) -> Optional[Tuple[List[Dict[str, Any]], str]]:
    """All records in order and the end of the chain. None = missing, damaged or changed afterwards."""
    if not db.is_file():
        return None
    try:
        c = sqlite3.connect("file:%s?mode=ro" % str(db).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=10)
        try:
            rows = c.execute("SELECT seq, body, chain FROM day_evidence ORDER BY seq").fetchall()
        finally:
            c.close()
        out, end, last = [], "", None
        for k, (seq, body, chain) in enumerate(rows, 1):
            r = json.loads(body)
            at = datetime.fromisoformat(r["at"])
            end = link(end, body)
            if seq != k or chain != end or at.tzinfo is None or (last is not None and at < last):
                return None
            out.append(dict(r, at=at))
            last = at
        return out, end
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        return None


def take(repo: Path, data: Path, state: Path, now: datetime, key: bytes, since: datetime, by_service: bool, run: Run = run, gateway: Path = GATEWAY_DIR) -> Dict[str, Any]:
    r: Dict[str, Any] = dict(at=now.isoformat(), by_service=by_service, setup=None, altered=False, why="", parts={})
    try:
        r["parts"] = setup(repo, data, key, run, gateway)
        r["setup"] = digest(r["parts"])
    except NotProven as e:
        r["why"], r["altered"] = str(e), isinstance(e, Altered)
    except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as e:
        r["why"] = "the setup cannot be read (%s)" % type(e).__name__
    r["operation"] = operation(data, state, since, now, run)
    return r


def record(repo: Path, data: Path, state: Path, now: datetime, by_service: bool, run: Run = run, gateway: Path = GATEWAY_DIR) -> Dict[str, Any]:
    db = data / "day_evidence.db"
    if not db.exists():
        os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    c = sqlite3.connect(db, timeout=30, isolation_level=None)
    try:
        c.executescript(SCHEMA)
        c.execute("INSERT OR IGNORE INTO evidence_key VALUES (1, ?)", (os.urandom(32),))
        key = bytes(c.execute("SELECT key FROM evidence_key").fetchone()[0])
        last = c.execute("SELECT body FROM day_evidence ORDER BY seq DESC LIMIT 1").fetchone()
        since = datetime.fromisoformat(json.loads(last[0])["at"]) if last else now - timedelta(minutes=15)
        if since > now:
            raise ValueError("the clock went back")
        r = take(repo, data, state, now, key, since, by_service, run, gateway)
        body = canonical(r)
        c.execute("BEGIN IMMEDIATE")
        prev = c.execute("SELECT seq, chain FROM day_evidence ORDER BY seq DESC LIMIT 1").fetchone() or (0, "")
        c.execute("INSERT INTO day_evidence VALUES (?,?,?)", (prev[0] + 1, body, link(prev[1], body)))
        c.execute("COMMIT")
        return r
    finally:
        c.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="evidence of the running system")
    ap.add_argument("action", choices=("record", "show"))
    ap.add_argument("--data", default=str(REPO / "data"))
    a = ap.parse_args(argv)
    now, data = datetime.now(timezone.utc), Path(a.data)
    try:
        if a.action == "record":
            r = record(REPO, data, STATE, now, by_service=bool(os.environ.get("INVOCATION_ID")))
        else:
            r = take(REPO, data, STATE, now, os.urandom(32), now - timedelta(minutes=15), False)      # a key of its own: the fingerprints differ from the records
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as e:
        print("evidence NOT recorded (%s)" % type(e).__name__)
        return 2
    lost = sorted(k for k, v in r["operation"].items() if v is None)
    if a.action == "show":
        print(json.dumps(r, indent=1, sort_keys=True))
    print("evidence %s; not readable: %s" % ("setup %s" % r["setup"][:12] if r["setup"] else "SETUP NOT PROVEN: " + r["why"], ", ".join(lost) or "nothing"))
    return 0 if r["setup"] else 1


if __name__ == "__main__":
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    sys.exit(main())

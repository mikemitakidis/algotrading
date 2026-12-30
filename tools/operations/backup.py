"""tools/operations/backup.py — M21 A14: backups of the bot's databases that are proven to restore.

  create         copy every database in data/ (and its small state files) into a new folder, check the copy, then apply
                 the retention rule. Safe while the bot runs: SQLite's own backup API gives one consistent copy.
  verify         re-check the newest backup (or --name): checksums, SQLite integrity, row counts.
  drill          restore the newest backup into a temporary folder, check it, and read the loop journal from it exactly as
                 the monitor does. Changes nothing else.
  restore --to   write a backup into a NEW folder, which appears only when it is complete (files 0600). It never writes into data/: putting files back there is an operator
                 step with the services stopped.

A database that an earlier backup held and that is gone from data/ is a FAILURE every time, until the operator confirms it with
create --accept-missing <name>. The other files are still backed up, and no old backup is removed while one is missing.

``.env`` and other credentials are NOT backed up. historical.db is left out (large, can be rebuilt) and named in the record.
Backups lie on the same server: they protect against a damaged or deleted database, not against losing the server.
Exit 0 = done and verified; 1 = failed (an earlier backup is never removed by a failed run); 2 = wrong use.
"""
from __future__ import annotations

import argparse
import fcntl
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

DATA = REPO / "data"
STORE = Path("/var/lib/algo-trader/backups")
EXCLUDED = ("historical.db",)
NAME = re.compile(r"\d{8}T\d{6}Z")
STATE_FILE = re.compile(r"[A-Za-z0-9_.-]+\.json")
MAX_STATE_FILE = 5 * 1024 * 1024
KEEP_DAILY, KEEP_WEEKLY = 14, 8
RESERVE = 2 * 1024 ** 3          # free space that must remain after the backup
TIME_LIMIT = 300.0               # seconds for one database
STEPWISE = 20.0                  # seconds for the gentle way before the uninterrupted one


class BackupError(RuntimeError):
    pass


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect("file:%s?mode=ro" % str(p).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=30)


def check_db(p: Path) -> Dict[str, int]:
    """Rows per table of a sound database; raises BackupError for a damaged one."""
    try:
        c = _ro(p)
        try:
            if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("%s is damaged" % p.name)
            names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            return {n: c.execute('SELECT COUNT(*) FROM "%s"' % n.replace('"', '""')).fetchone()[0] for n in names}
        finally:
            c.close()
    except sqlite3.Error as e:
        raise BackupError("%s cannot be read (%s)" % (p.name, type(e).__name__))


def _copy_db(src: Path, dst: Path) -> None:
    """One consistent copy while the bot may be writing. SQLite starts a stepwise copy again whenever ANOTHER process changes
    the source, so with a busy writer it would never end:
      * write-ahead log: a read transaction fixes the state first. The copy sees only that state; writers are not held up.
      * otherwise: small steps with gaps for the bot; if that has not finished after STEPWISE seconds, one uninterrupted
        step. A writer then waits for that moment (a fraction of a second at our sizes), as for any other reader."""
    start = time.monotonic()
    limit = [TIME_LIMIT]

    def progress(*_):
        if time.monotonic() - start > limit[0]:
            raise TimeoutError
    try:
        a = _ro(src)
        try:
            a.isolation_level = None
            wal = a.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
            if wal:
                a.execute("BEGIN")
                a.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            for pages in (2048,) if wal else (2048, -1):
                limit[0] = STEPWISE if pages > 0 and not wal else TIME_LIMIT
                dst.unlink(missing_ok=True)
                b = sqlite3.connect(dst)
                try:
                    a.backup(b, pages=pages, progress=progress, sleep=0.01)
                    b.execute("PRAGMA journal_mode=DELETE")
                    return
                except TimeoutError:
                    if limit[0] == TIME_LIMIT:
                        raise BackupError("%s took too long to copy" % src.name)
                finally:
                    b.close()
        finally:
            a.close()
    except sqlite3.Error as e:
        raise BackupError("%s cannot be copied (%s)" % (src.name, type(e).__name__))


def _gzip(src: Path, dst: Path) -> None:
    with open(src, "rb") as i, open(dst, "wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=6, mtime=0) as o:
            shutil.copyfileobj(i, o, 1 << 20)
        raw.flush()
        os.fsync(raw.fileno())


def complete(store: Path) -> List[Path]:
    """Finished backups, oldest first."""
    return sorted(p for p in store.iterdir() if NAME.fullmatch(p.name) and (p / "manifest.json").is_file()) if store.is_dir() else []


def expired(names: Sequence[str]) -> List[str]:
    """Names to remove: all but the newest 14 and the newest of each of the last 8 weeks that have one."""
    names = sorted(names)
    weeks: Dict[Any, str] = {}
    for n in names:
        weeks[datetime.strptime(n, "%Y%m%dT%H%M%SZ").isocalendar()[:2]] = n
    keep = set(names[-KEEP_DAILY:]) | {weeks[w] for w in sorted(weeks)[-KEEP_WEEKLY:]}
    return [n for n in names if n not in keep]


def verify(folder: Path) -> Dict[str, Any]:
    """Everything the manifest promises, checked against the files. Returns the manifest."""
    try:
        m = json.loads((folder / "manifest.json").read_text())
        files = m["files"]
        listed = sorted([f["file"] for f in files] + ["manifest.json"])
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupError("the backup's record is unreadable")
    if listed != sorted(p.name for p in folder.iterdir()):
        raise BackupError("the backup's files are not those in its record")
    with tempfile.TemporaryDirectory(prefix="algo-backup-") as t:
        for f in files:
            if _sha(folder / f["file"]) != f["sha256"]:
                raise BackupError("%s was altered" % f["name"])
            if f["kind"] == "db":
                p = Path(t) / f["name"]
                _gunzip(folder / f["file"], p)
                if check_db(p) != f["rows"]:
                    raise BackupError("%s does not have the recorded rows" % f["name"])
                p.unlink()
    return m


def _gunzip(src: Path, dst: Path) -> None:
    try:
        with gzip.open(src, "rb") as i, open(dst, "xb") as o:
            shutil.copyfileobj(i, o, 1 << 20)
    except (OSError, EOFError) as e:
        raise BackupError("%s cannot be unpacked (%s)" % (src.name, type(e).__name__))


def _names(folder: Path) -> set:
    """Databases that a backup holds or that it recorded as missing."""
    try:
        m = json.loads((folder / "manifest.json").read_text())
        return {f["name"] for f in m["files"] if f["kind"] == "db"} | set(m.get("missing", []))
    except (OSError, ValueError, KeyError, TypeError):
        raise BackupError("the record of the last backup is unreadable")


def create(data: Path, store: Path, now: datetime, accept: Sequence[str] = ()) -> Dict[str, Any]:
    if not data.is_dir():
        raise BackupError("the data folder was not found")
    dbs = sorted(p for p in data.glob("*.db") if p.is_file() and p.name not in EXCLUDED)
    if not dbs:
        raise BackupError("no database was found")
    states = sorted(p for p in data.glob("*.json") if p.is_file() and STATE_FILE.fullmatch(p.name) and p.stat().st_size <= MAX_STATE_FILE)
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(store, 0o700)
    with open(store / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BackupError("another backup is running")
        need = 2 * sum(p.stat().st_size for p in dbs) + RESERVE       # the plain copy and its compressed form
        if shutil.disk_usage(store).free < need:
            raise BackupError("not enough free disk space")
        for p in store.glob("*.partial"):                             # left by an interrupted run
            shutil.rmtree(p)
        earlier = complete(store)
        missing = sorted((_names(earlier[-1]) if earlier else set()) - {p.name for p in dbs} - set(accept))
        name = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        final, part = store / name, store / (name + ".partial")
        if final.exists():
            raise BackupError("a backup with this time exists")
        part.mkdir(mode=0o700)
        try:
            files = []
            for p in dbs:
                plain = part / p.name
                _copy_db(p, plain)
                rows = check_db(plain)
                _gzip(plain, part / (p.name + ".gz"))
                plain.unlink()
                files.append(dict(name=p.name, file=p.name + ".gz", kind="db", rows=rows, sha256=_sha(part / (p.name + ".gz"))))
            for p in states:
                shutil.copyfile(p, part / p.name)
                files.append(dict(name=p.name, file=p.name, kind="state", sha256=_sha(part / p.name)))
            m = dict(created_at_utc=now.astimezone(timezone.utc).isoformat(), files=files, missing=missing,
                     left_out=sorted(n for n in EXCLUDED if (data / n).exists()) + [".env (never backed up)"])
            (part / "manifest.json").write_text(json.dumps(m, indent=1, sort_keys=True))
            for p in part.iterdir():
                os.chmod(p, 0o600)
            verify(part)                                              # read back from disk before it counts
            os.replace(part, final)
        except BaseException:
            shutil.rmtree(part, ignore_errors=True)
            raise
        for old in [] if missing else expired([p.name for p in complete(store)]):      # only after the new one is proven
            shutil.rmtree(store / old)
    return dict(m, name=name)


def restore(folder: Path, to: Path) -> Dict[str, Any]:
    """Write a verified backup into a new folder. The folder appears under its name only when it is complete and checked;
    a restore that fails or is interrupted leaves at most <name>.partial, which nothing uses."""
    m = verify(folder)
    part = to.with_name(to.name + ".partial")
    if to.exists() or to.is_symlink():
        raise BackupError("the target folder already exists")
    if part.exists() or part.is_symlink():
        raise BackupError("an interrupted restore lies next to the target (%s); look at it and remove it first" % part.name)
    to.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part.mkdir(mode=0o700)
    try:
        for f in m["files"]:
            if f["kind"] == "db":
                _gunzip(folder / f["file"], part / f["name"])
                if check_db(part / f["name"]) != f["rows"]:
                    raise BackupError("%s was not restored correctly" % f["name"])
            else:
                shutil.copyfile(folder / f["file"], part / f["name"])
                if _sha(part / f["name"]) != f["sha256"]:
                    raise BackupError("%s was not restored correctly" % f["name"])
            os.chmod(part / f["name"], 0o600)
        os.rename(part, to)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return m


def drill(folder: Path) -> Dict[str, Any]:
    from bot.monitoring.probe import read_journal
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="algo-drill-") as t:
        m = restore(folder, Path(t) / "data")
        journal = Path(t) / "data" / "paper_lifecycles.db"
        orders = len(read_journal(str(journal))["orders"]) if journal.exists() else None
    return dict(name=folder.name, databases=sum(f["kind"] == "db" for f in m["files"]), rows=sum(sum(f["rows"].values()) for f in m["files"] if f["kind"] == "db"),
                journal_orders=orders, seconds=round(time.monotonic() - start, 1))


def main(argv: Optional[Sequence[str]] = None, *, now: Optional[datetime] = None) -> int:
    ap = argparse.ArgumentParser(description="database backups")
    ap.add_argument("action", choices=("create", "verify", "drill", "restore"))
    ap.add_argument("--data", default=str(DATA))
    ap.add_argument("--store", default=str(STORE))
    ap.add_argument("--name")
    ap.add_argument("--to")
    ap.add_argument("--accept-missing", action="append", default=[], metavar="NAME", help="this database was removed on purpose")
    a = ap.parse_args(argv)
    store = Path(a.store)
    try:
        if a.action == "create":
            r = create(Path(a.data), store, now or datetime.now(timezone.utc), a.accept_missing)
            if r["missing"]:
                print("BACKUP INCOMPLETE: %s was in an earlier backup and is gone from the data folder. %s holds the rest; no old backup was removed." % (", ".join(r["missing"]), r["name"]))
                return 1
            print("BACKUP OK: %s, %d databases, verified" % (r["name"], sum(f["kind"] == "db" for f in r["files"])))
            return 0
        if a.name and not NAME.fullmatch(a.name):
            raise BackupError("not a backup name")
        have = [p for p in complete(store) if not a.name or p.name == a.name]
        if not have:
            raise BackupError("no such finished backup")
        if a.action == "verify":
            verify(have[-1])
            print("BACKUP VERIFIED: %s" % have[-1].name)
        elif a.action == "drill":
            print("RESTORE DRILL OK: %(name)s, %(databases)d databases, %(rows)d rows, journal orders %(journal_orders)s, %(seconds).1f s" % drill(have[-1]))
        else:
            if not a.to:
                print("restore needs --to <a new folder>")
                return 2
            to = Path(a.to).resolve()
            if to == Path(a.data).resolve() or Path(a.data).resolve() in to.parents:
                raise BackupError("restore never writes into the live data folder")
            restore(have[-1], to)
            print("RESTORED: %s into the new folder. The live data was not touched." % have[-1].name)
        return 0
    except (BackupError, OSError, sqlite3.Error) as e:
        print("BACKUP FAILED: %s" % (e if isinstance(e, BackupError) else type(e).__name__))
        return 1


if __name__ == "__main__":
    sys.exit(main())

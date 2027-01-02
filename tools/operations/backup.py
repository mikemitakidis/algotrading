"""tools/operations/backup.py — M21 A14: backups of the bot's databases that are proven to restore.

  create         copy every database in data/ (and its small state files) into a new folder, check the copy, then apply
                 the retention rule. Safe while the bot runs: SQLite's own backup API gives one consistent copy.
  verify         re-check the newest backup (or --name): checksums, SQLite integrity, row counts.
  drill          restore the newest backup into a temporary folder, check it, and read the loop journal from it exactly as
                 the monitor does. Changes nothing else.
  restore --to   write a backup into a NEW folder, which appears only when it is complete (files 0600). It never writes into data/: putting files back there is an operator
                 step with the services stopped. THE RESTORED DATABASES DO NOT TRADE: in the loop's journal (and in M14's tables) a permanent
                 stop "restored_from_backup" is written, because a backup cannot know what happened after it. Only the operator's signature ends
                 it, after he has compared it with the broker (permanent_stop.py). The loop also finds an older copy that came another way
                 (bot/paper_loop_d2/stop_witness.py).

SOUND AND COMPLETE ARE TWO THINGS. Every finished backup is sound: each file was read back. It is a COMPLETE recovery set only if
nothing that the earlier backups held is lost: a database that is gone or empty, a table that is gone, or fewer records in the trade
journal, which only ever grows. (The paper loop makes a new, empty journal by itself, so "the file is there" proves nothing.)
An incomplete backup is kept for the investigation, but it is a FAILURE every time, for this tool, the daily run and the monitor, until
the data is back or the operator confirms the loss with create --accept-missing <name>. No old backup is removed meanwhile.

``.env`` and other credentials are NOT backed up. historical.db is left out (large, can be rebuilt) and named in the record.
Backups lie on the same server: they protect against a damaged or deleted database, not against losing the server.
Exit 0 = done and verified; 1 = failed (an earlier backup is never removed by a failed run); 2 = wrong use; 3 = verify, drill, restore:
sound, but not a complete recovery set.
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
JOURNAL = "paper_lifecycles.db"
PRUNED = ("loop_data_states",)   # the only journal table from which the loop removes old rows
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


def finished(store: Path) -> List[Path]:
    """Every finished (sound) backup, complete or not, oldest first."""
    return sorted(p for p in store.iterdir() if NAME.fullmatch(p.name) and (p / "manifest.json").is_file()) if store.is_dir() else []


def record(folder: Path) -> Optional[Dict[str, Any]]:
    """The record of a finished backup, or None if it cannot be read, is not in the expected form, or a file is not there."""
    try:
        m = json.loads((folder / "manifest.json").read_text())
        ok = (isinstance(m["missing"], dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in m["missing"].items())
              and isinstance(m["expected"], dict) and all(isinstance(t, dict) for t in m["expected"].values()) and isinstance(m["created_at_utc"], str)
              and sorted([f["file"] for f in m["files"]] + ["manifest.json"]) == sorted(p.name for p in folder.iterdir()))
        return m if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_complete(folder: Path) -> bool:
    m = record(folder)
    return m is not None and not m["missing"]


def status(store: Path) -> Dict[str, Any]:
    """What the monitor and the daily summary judge. ``missing`` belongs to the NEWEST backup and is None if its record or files
    cannot be read; ``complete_utc`` is the time of the newest COMPLETE one. An older complete backup never hides a newer loss."""
    have = finished(store)
    if not have:
        return dict(found=False, missing=None, complete_utc=None)
    newest = record(have[-1])
    full = next((m for m in map(record, reversed(have)) if m is not None and not m["missing"]), None)
    return dict(found=True, missing=newest["missing"] if newest else None, complete_utc=full["created_at_utc"] if full else None)


def losses(expected: Dict[str, Dict[str, int]], rows: Dict[str, Dict[str, int]]) -> Dict[str, str]:
    """Database -> what is lost, compared with everything the earlier backups held."""
    out = {}
    for db, before in sorted(expected.items()):
        now = rows.get(db)
        if now is None:
            out[db] = "the database is gone"
            continue
        gone = sorted(set(before) - set(now))
        fewer = [t for t in sorted(set(before) & set(now)) if db == JOURNAL and t not in PRUNED and now[t] < before[t]]
        if gone:
            out[db] = "table(s) gone: " + ", ".join(gone)
        elif fewer:
            out[db] = "fewer records in " + ", ".join("%s (%d, before %d)" % (t, now[t], before[t]) for t in fewer)
        elif sum(before.values()) and not sum(now.values()):
            out[db] = "every table is empty"
    return out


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
        earlier = finished(store)
        last = record(earlier[-1]) if earlier else None
        if earlier and last is None:
            raise BackupError("the record or a file of the last backup (%s) cannot be read; look at it before a new one is made" % earlier[-1].name)
        expected = {k: v for k, v in last["expected"].items() if k not in accept} if last else {}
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
                counts = check_db(plain)
                _gzip(plain, part / (p.name + ".gz"))
                plain.unlink()
                files.append(dict(name=p.name, file=p.name + ".gz", kind="db", rows=counts, sha256=_sha(part / (p.name + ".gz"))))
            for p in states:
                shutil.copyfile(p, part / p.name)
                files.append(dict(name=p.name, file=p.name, kind="state", sha256=_sha(part / p.name)))
            rows = {f["name"]: f["rows"] for f in files if f["kind"] == "db"}
            missing = losses(expected, rows)
            # What is lost stays expected, so that tomorrow's comparison does not forget it.
            m = dict(created_at_utc=now.astimezone(timezone.utc).isoformat(), files=files, missing=missing, accepted=sorted(set(accept)),
                     expected=dict(rows, **{db: expected[db] for db in missing}),
                     left_out=sorted(n for n in EXCLUDED if (data / n).exists()) + [".env (never backed up)"])
            (part / "manifest.json").write_text(json.dumps(m, indent=1, sort_keys=True))
            for p in part.iterdir():
                os.chmod(p, 0o600)
            verify(part)                                              # read back from disk before it counts
            os.replace(part, final)
        except BaseException:
            shutil.rmtree(part, ignore_errors=True)
            raise
        kinds: Dict[bool, List[str]] = {True: [], False: []}
        for p in finished(store):
            kinds[is_complete(p)].append(p.name)
        # Only after the new one is proven, and counted separately: incomplete backups never push out complete ones.
        for old in [] if missing else expired(kinds[True]) + expired(kinds[False]):
            shutil.rmtree(store / old)
    return dict(m, name=name)


def stop_trading(folder: Path, name: str) -> int:
    """Every restored record of permanent stops begins with one. Returns how many accounts were stopped."""
    from bot.paper_loop_d2 import risk_halt as R
    n = 0
    for p in sorted(folder.glob("*.db")):
        c = sqlite3.connect(p, isolation_level=None)
        try:
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            c.execute("BEGIN IMMEDIATE")
            for store in (R.LOOP, R.M14):
                if {store.events, store.readings} <= have:
                    n += R.mark_restored(c, at_utc=datetime.now(timezone.utc).isoformat(), name=name, limit=R.MAX_DRAWDOWN, store=store)
            c.execute("COMMIT")
        finally:
            c.close()
    return n


def restore(folder: Path, to: Path, *, drill_only: bool = False) -> Dict[str, Any]:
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
        if not drill_only:
            m = dict(m, stopped=stop_trading(part, folder.name))
        os.rename(part, to)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)
        raise
    return m


def drill(folder: Path) -> Dict[str, Any]:
    from bot.monitoring.probe import read_journal
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="algo-drill-") as t:
        m = restore(folder, Path(t) / "data", drill_only=True)
        journal = Path(t) / "data" / JOURNAL
        try:
            orders: Any = len(read_journal(str(journal))["orders"]) if journal.exists() else None
        except sqlite3.Error:
            if not m["missing"]:
                raise BackupError("the monitor cannot read the restored journal")
            orders = "unreadable"
    return dict(name=folder.name, databases=sum(f["kind"] == "db" for f in m["files"]), rows=sum(sum(f["rows"].values()) for f in m["files"] if f["kind"] == "db"),
                journal_orders=orders, seconds=round(time.monotonic() - start, 1))


def told(missing: Dict[str, str]) -> str:
    return "; ".join("%s: %s" % x for x in sorted(missing.items()))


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
                print("BACKUP INCOMPLETE: %s. %s holds the rest; no old backup was removed." % (told(r["missing"]), r["name"]))
                return 1
            print("BACKUP OK: %s, %d databases, verified" % (r["name"], sum(f["kind"] == "db" for f in r["files"])))
            return 0
        if a.name and not NAME.fullmatch(a.name):
            raise BackupError("not a backup name")
        have = [p for p in finished(store) if not a.name or p.name == a.name]
        if not have:
            raise BackupError("no such finished backup")
        chosen = have[-1]
        rec = record(chosen)
        if rec is None:
            raise BackupError("the record or a file of %s cannot be read" % chosen.name)
        lost = rec["missing"]
        note = "%s is sound but NOT A COMPLETE RECOVERY SET: %s" % (chosen.name, told(lost))
        if a.action == "verify":
            verify(chosen)
            print("BACKUP VERIFIED: %s" % chosen.name if not lost else note)
        elif a.action == "drill":
            r = drill(chosen)
            print("%s: %s, %d databases, %d rows, journal orders %s, %.1f s" % ("RESTORE DRILL OK" if not lost else "RESTORE WORKED", r["name"], r["databases"], r["rows"], r["journal_orders"], r["seconds"]))
            if lost:
                print(note)
        else:
            if not a.to:
                print("restore needs --to <a new folder>")
                return 2
            to = Path(a.to).resolve()
            if to == Path(a.data).resolve() or Path(a.data).resolve() in to.parents:
                raise BackupError("restore never writes into the live data folder")
            if lost and not a.name:
                full = [p.name for p in have if is_complete(p)]
                raise BackupError("%s. Choose with --name; the last complete backup is %s" % (note, full[-1] if full else "none"))
            r = restore(chosen, to)
            print("RESTORED: %s into the new folder. The live data was not touched." % chosen.name)
            print("TRADING STAYS STOPPED with these files until the operator has signed (%d record(s) marked): tools/paper_loop/permanent_stop.py" % r["stopped"] if r["stopped"] else
                  "These files hold no reading of a real account: trading needs the operator's first starting point.")
            if lost:
                print(note)
        if lost:
            return 3
        return 0
    except (BackupError, OSError, sqlite3.Error) as e:
        print("BACKUP FAILED: %s" % (e if isinstance(e, BackupError) else type(e).__name__))
        return 1


if __name__ == "__main__":
    sys.exit(main())

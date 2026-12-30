"""test_m21_paper_g_operations.py: M21 A14, backups with a restore drill, disk and backup checks, log rotation, daily summary.

OFFLINE: temporary folders and real SQLite; the real logrotate where it is installed. No broker, no network, no VPS.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import random
import resource
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.monitoring import host as H  # noqa: E402
from bot.monitoring.alarms import Monitor  # noqa: E402
from bot.monitoring.checks import ALARM, CRITICAL, OK, UNKNOWN, WARN, CheckResult  # noqa: E402
from bot.paper_loop_d2.journal import LoopJournal  # noqa: E402
from tools.monitoring import run_checks as RC  # noqa: E402
from tools.operations import backup as B  # noqa: E402
from tools.operations import daily as D  # noqa: E402

REPO = Path(__file__).resolve().parent
NOW = datetime(2027, 1, 20, 22, 20, tzinfo=timezone.utc)
DAY = date(2027, 1, 20)


def out(fn, *a, **kw):
    o = io.StringIO()
    with redirect_stdout(o):
        rc = fn(*a, **kw)
    return rc, o.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        self.data, self.store = self.t / "data", self.t / "backups"
        self.data.mkdir()
        self.journal = self.data / "paper_lifecycles.db"
        LoopJournal(str(self.journal))
        with sqlite3.connect(self.data / "signals.db") as c:
            c.execute("CREATE TABLE s (x)")
            c.executemany("INSERT INTO s VALUES (?)", [(i,) for i in range(500)])
        (self.data / "kill_switch.json").write_text('{"active": true}')

    def sql(self, db, *stmts):
        with sqlite3.connect(db) as c:
            for s, *a in stmts:
                c.execute(s, a)
        c.close()

    def create(self, now=NOW):
        return B.create(self.data, self.store, now)

    def files(self):
        return {str(p.relative_to(self.store)): p.read_bytes() for p in self.store.rglob("*") if p.is_file() and p.name != ".lock"} if self.store.exists() else {}


class Backups(Base):
    def test_create_verify_drill_restore(self):
        (self.data / "historical.db").write_bytes(b"large")
        (self.t / ".env").write_text("SECRET=hunter2")
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        r = self.create()
        self.assertEqual(r["name"], "20270120T222000Z")
        self.assertEqual({f["name"] for f in r["files"]}, {"paper_lifecycles.db", "signals.db", "kill_switch.json"})
        self.assertEqual(r["left_out"], ["historical.db", ".env (never backed up)"])
        folder = self.store / r["name"]
        self.assertEqual({p.stat().st_mode & 0o777 for p in folder.iterdir()} | {folder.stat().st_mode & 0o777, self.store.stat().st_mode & 0o777}, {0o600, 0o700})
        for a in ("verify", "drill"):
            rc, o = out(B.main, [a, "--store", str(self.store)])
            self.assertEqual(rc, 0, o)
        self.assertIn("2 databases, 501 rows, journal orders 0", o)
        rc, o = out(B.main, ["restore", "--store", str(self.store), "--data", str(self.data), "--to", str(self.t / "new")])
        self.assertEqual(rc, 0, o)
        with sqlite3.connect(self.t / "new/signals.db") as c:
            self.assertEqual(c.execute("SELECT COUNT(*), SUM(x) FROM s").fetchone(), (500, 124750))
        self.assertEqual((self.t / "new/kill_switch.json").read_text(), '{"active": true}')
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.data.iterdir()})             # the live data is untouched

    def test_a_consistent_copy_while_the_bot_writes(self):
        db = self.data / "signals.db"
        self.sql(db, ("CREATE TABLE a (x)",), ("CREATE TABLE b (x)",))
        stop = threading.Event()

        def writer():
            c = sqlite3.connect(db, timeout=30)
            i = 0
            while not stop.is_set() and i < 3000:
                with c:                                             # the two tables always change together
                    c.execute("INSERT INTO a VALUES (?)", (i,))
                    c.execute("INSERT INTO b VALUES (?)", (i,))
                i += 1
            c.close()
        t = threading.Thread(target=writer)
        t.start()
        try:
            rows = [next(f["rows"] for f in self.create(NOW + timedelta(seconds=k))["files"] if f["name"] == "signals.db") for k in range(3)]
        finally:
            stop.set()
            t.join()
        for r in rows:
            self.assertEqual(r["a"], r["b"])

    def test_write_ahead_log_content_is_included(self):
        c = sqlite3.connect(self.data / "signals.db")
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("INSERT INTO s VALUES (1)")
        c.commit()                                                  # still only in the -wal file
        try:
            self.assertEqual(next(f["rows"] for f in self.create()["files"] if f["name"] == "signals.db"), {"s": 501})
        finally:
            c.close()

    def test_a_failed_run_keeps_what_was_there(self):
        self.create()
        good = self.files()
        (self.data / "zz.db").write_bytes(b"this is not a database" * 100)
        with self.assertRaisesRegex(B.BackupError, "zz.db"):
            self.create(NOW + timedelta(days=30))
        self.assertEqual(self.files(), good)
        self.assertEqual([p.name for p in B.finished(self.store)], ["20270120T222000Z"])
        (self.data / "zz.db").unlink()
        with mock.patch.object(B.shutil, "disk_usage", lambda p: mock.Mock(free=B.RESERVE)):
            with self.assertRaisesRegex(B.BackupError, "disk space"):
                self.create(NOW + timedelta(days=30))
        with mock.patch.object(B, "verify", side_effect=B.BackupError("bad")):
            with self.assertRaises(B.BackupError):
                self.create(NOW + timedelta(days=30))
        self.assertEqual(self.files(), good)

    def test_an_interrupted_run_is_not_a_backup_and_is_cleared(self):
        p = self.store / "20270119T222000Z.partial"
        p.mkdir(parents=True)
        (p / "manifest.json").write_text("{}")
        self.assertEqual(B.finished(self.store), [])
        self.create()
        self.assertFalse(p.exists())

    def test_one_at_a_time_and_no_overwriting(self):
        self.create()
        with self.assertRaisesRegex(B.BackupError, "exists"):
            self.create()
        import fcntl
        with open(self.store / ".lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.assertRaisesRegex(B.BackupError, "another backup"):
                self.create(NOW + timedelta(days=1))

    def test_nothing_to_back_up_is_a_failure(self):
        for p in self.data.glob("*.db"):
            p.unlink()
        self.assertEqual(out(B.main, ["create", "--data", str(self.data), "--store", str(self.store)])[0], 1)
        self.assertEqual(out(B.main, ["create", "--data", str(self.t / "no"), "--store", str(self.store)])[0], 1)

    def test_every_alteration_is_found(self):
        name = self.create()["name"]
        f = self.store / name
        m = json.loads((f / "manifest.json").read_text())

        def rows(n):
            x = json.loads(json.dumps(m))
            next(k for k in x["files"] if k["name"] == "signals.db")["rows"]["s"] = n
            return json.dumps(x)
        for change in (lambda: (f / "signals.db.gz").write_bytes(b"x"), lambda: (f / "extra").write_text(""), lambda: (f / "kill_switch.json").unlink(),
                       lambda: (f / "kill_switch.json").write_text('{"active": false}'), lambda: (f / "manifest.json").write_text(rows(499)), lambda: (f / "manifest.json").write_text("[]")):
            saved = {p.name: p.read_bytes() for p in f.iterdir()}
            change()
            for a in (["verify"], ["drill"], ["restore", "--to", str(self.t / "r")]):
                rc, o = out(B.main, a + ["--store", str(self.store)])
                self.assertEqual((rc, "BACKUP FAILED" in o), (1, True))
            self.assertFalse((self.t / "r").exists())
            for p in f.iterdir():
                p.unlink()
            for n, b in saved.items():
                (f / n).write_bytes(b)
        B.verify(f)

    def test_a_damaged_database_inside_a_correct_archive_is_found(self):
        f = self.store / self.create()["name"]
        raw = bytearray(gzip.decompress((f / "signals.db.gz").read_bytes()))
        raw[4096:4300] = b"\xff" * 204
        (f / "signals.db.gz").write_bytes(gzip.compress(bytes(raw)))
        m = json.loads((f / "manifest.json").read_text())
        next(k for k in m["files"] if k["name"] == "signals.db")["sha256"] = B._sha(f / "signals.db.gz")
        (f / "manifest.json").write_text(json.dumps(m))
        with self.assertRaises(B.BackupError):
            B.verify(f)

    def test_damage_that_a_row_count_cannot_see(self):
        self.sql(self.data / "signals.db", ("CREATE TABLE n (x)",), ("INSERT INTO n VALUES (NULL)",), ("PRAGMA writable_schema=ON",),
                 ("UPDATE sqlite_master SET sql='CREATE TABLE n (x NOT NULL)' WHERE name='n'",))
        with self.assertRaisesRegex(B.BackupError, "signals.db is damaged"):
            self.create()

    def test_restore_never_writes_into_live_or_existing_folders(self):
        self.create()
        (self.t / "there").mkdir()
        for to, why in ((self.data, "live data folder"), (self.data / "sub", "live data folder"), (self.t / "there", "already exists")):
            rc, o = out(B.main, ["restore", "--store", str(self.store), "--data", str(self.data), "--to", str(to)])
            self.assertEqual(rc, 1, o)
            self.assertIn(why, o)
        self.assertFalse((self.data / "sub").exists())
        self.assertEqual(out(B.main, ["restore", "--store", str(self.store)])[0], 2)
        for n, why in (("../x", "not a backup name"), ("20270120T222001Z", "no such finished backup")):
            rc, o = out(B.main, ["verify", "--store", str(self.store), "--name", n])
            self.assertEqual(rc, 1)
            self.assertIn(why, o)

    def test_a_restore_that_fails_halfway_never_looks_finished(self):
        self.create()
        to, real, n = self.t / "new", B.check_db, []

        def second_fails(p):
            n.append(1)
            if len(n) == 4:                                         # two in the verification, then the second restored one
                raise B.BackupError("x")
            return real(p)
        for k in ("check_db", "chmod", "copy"):
            with self.subTest(k=k):
                n.clear()
                patch = {"check_db": mock.patch.object(B, "check_db", second_fails), "chmod": mock.patch.object(B.os, "chmod", side_effect=KeyboardInterrupt),
                         "copy": mock.patch.object(B.shutil, "copyfile", lambda a, b: Path(b).write_text("{}"))}[k]
                with patch, self.assertRaises((B.BackupError, KeyboardInterrupt)):
                    B.restore(self.store / "20270120T222000Z", to)
                self.assertEqual([p.name for p in self.t.iterdir() if p.name.startswith("new")], [])
        (self.t / "new.partial").mkdir()
        rc, o = out(B.main, ["restore", "--store", str(self.store), "--data", str(self.data), "--to", str(to)])
        self.assertEqual((rc, "interrupted restore" in o, to.exists()), (1, True, False), o)
        (self.t / "new.partial").rmdir()
        B.restore(self.store / "20270120T222000Z", to)
        self.assertEqual({p.stat().st_mode & 0o777 for p in to.iterdir()} | {to.stat().st_mode & 0o777}, {0o600, 0o700})

    def test_a_database_that_disappears_is_a_failure_until_it_is_accepted(self):
        args = ["create", "--data", str(self.data), "--store", str(self.store)]
        for k in range(20):
            self.assertEqual(out(B.main, args, now=NOW + timedelta(days=k))[0], 0)
        kept = [p.name for p in B.finished(self.store)]
        self.journal.unlink()
        for k in (20, 21):                                          # every day, not only the first
            rc, o = out(B.main, args, now=NOW + timedelta(days=k))
            self.assertEqual((rc, "BACKUP INCOMPLETE: paper_lifecycles.db" in o), (1, True), o)
        self.assertEqual([p.name for p in B.finished(self.store)][:len(kept)], kept)      # the last good copies stay
        self.assertEqual(out(B.main, ["verify", "--store", str(self.store)])[0], 3)
        self.assertEqual(out(B.main, args + ["--accept-missing", "other.db"], now=NOW + timedelta(days=22))[0], 1)
        rc, o = out(B.main, args + ["--accept-missing", "paper_lifecycles.db"], now=NOW + timedelta(days=23))
        self.assertEqual(rc, 0, o)
        self.assertEqual(out(B.main, args, now=NOW + timedelta(days=24))[0], 0)
        self.assertIn("journal orders None", out(B.main, ["drill", "--store", str(self.store)])[1])
        (B.finished(self.store)[-1] / "manifest.json").write_text("{")
        self.assertEqual(out(B.main, args, now=NOW + timedelta(days=25))[0], 1)            # an unreadable record hides nothing

    def program(self, *a, **kw):
        return subprocess.Popen([sys.executable, "-I", "-B", str(Path(B.__file__)), *a, "--data", str(self.data), "--store", str(self.store)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kw)

    # It ends by itself when the test that started it is gone, or after two minutes: it must never go on alone.
    WRITER = """import os, sqlite3, sys, time
parent, end = os.getppid(), time.monotonic() + 120
c = sqlite3.connect(sys.argv[1], timeout=30); c.execute("PRAGMA journal_mode=" + sys.argv[2]); c.execute("PRAGMA synchronous=OFF"); n = 0
c.execute("CREATE TABLE a (x)"); c.execute("CREATE TABLE b (x, y)"); c.commit(); print("ready", flush=True); i = 0
while os.getppid() == parent and time.monotonic() < end:
    with c: c.execute("INSERT INTO a VALUES (?)", (i,)); c.execute("INSERT INTO b VALUES (?, ?)", (i, "z" * 2000))
    if i > 3000:
        with c: c.execute("DELETE FROM a WHERE x < ?", (i - 2000,)); c.execute("DELETE FROM b WHERE x < ?", (i - 2000,))
    i += 1
"""

    def writing(self, mode, big=2500):
        """A bot in its own process that writes without pause to a database of about `big` * 8 kB."""
        self.sql(self.data / "live.db", ("CREATE TABLE t (x)",),
                 ("INSERT INTO t SELECT hex(randomblob(4000)) FROM (WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < %d) SELECT i FROM n)" % big,))
        w = subprocess.Popen([sys.executable, "-I", "-c", self.WRITER, str(self.data / "live.db"), mode], stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (w.kill(), w.wait(), w.stdout.close()))
        self.assertEqual(w.stdout.readline().strip(), "ready")
        return w

    def test_a_writer_that_never_pauses_cannot_prevent_the_backup(self):
        for mode in ("WAL", "DELETE"):
            with self.subTest(mode=mode), mock.patch.object(B, "STEPWISE", 1.5):
                self.setUp()
                w = self.writing(mode, 5000)
                start = time.monotonic()
                rows = next(f["rows"] for f in self.create()["files"] if f["name"] == "live.db")
                self.assertLess(time.monotonic() - start, 60)
                self.assertEqual((rows["a"], rows["t"]), (rows["b"], 5000))
                self.assertIsNone(w.poll())                         # the bot got no "database is locked"
                w.kill()

    def test_the_writer_of_these_tests_never_outlives_them(self):
        code = "import subprocess, sys, time; p = subprocess.Popen([sys.executable, '-I', '-c', sys.argv[1], sys.argv[2], 'DELETE'], stdout=subprocess.PIPE, text=True); p.stdout.readline(); print(p.pid, flush=True); time.sleep(60)"
        t = subprocess.Popen([sys.executable, "-I", "-c", code, self.WRITER, str(self.data / "live.db")], stdout=subprocess.PIPE, text=True)
        pid = int(t.stdout.readline())
        t.kill()
        t.wait()
        t.stdout.close()

        def alive():
            try:
                return Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()[0] != "Z"
            except OSError:
                return False
        for _ in range(100):
            if not alive():
                break
            time.sleep(0.1)
        self.assertFalse(alive())

    def test_a_copy_that_takes_too_long_is_a_failure(self):
        for mode in ("DELETE", "WAL"):
            c = sqlite3.connect(self.data / "signals.db")
            c.execute("PRAGMA journal_mode=" + mode)
            c.close()
            with mock.patch.object(B, "TIME_LIMIT", -1.0), mock.patch.object(B, "STEPWISE", -2.0), self.assertRaisesRegex(B.BackupError, "took too long"):
                self.create()
            self.assertEqual(self.files(), {})

    def test_a_database_left_in_the_middle_of_a_write_is_reported_and_not_touched(self):
        """The bot was killed while writing: only the bot's next start may repair the file. The backup says that it failed."""
        self.sql(self.data / "signals.db", ("INSERT INTO s SELECT randomblob(900) FROM s, (SELECT 1 UNION SELECT 2 UNION SELECT 3)",))
        code = """import sqlite3, sys, os
c = sqlite3.connect(sys.argv[1], isolation_level=None); c.execute("PRAGMA cache_size=1"); c.execute("BEGIN"); c.execute("UPDATE s SET x=randomblob(900)"); os.kill(os.getpid(), 9)
"""
        subprocess.run([sys.executable, "-I", "-c", code, str(self.data / "signals.db")])
        before = {p.name: p.read_bytes() for p in self.data.iterdir()}
        self.assertIn("signals.db-journal", before)
        rc, o = out(B.main, ["create", "--data", str(self.data), "--store", str(self.store)], now=NOW)
        self.assertEqual((rc, "BACKUP FAILED: signals.db" in o), (1, True), o)
        self.assertEqual({p.name: p.read_bytes() for p in self.data.iterdir()}, before)
        self.sql(self.data / "signals.db", ("SELECT COUNT(*) FROM s",))        # the bot starts again and repairs it
        self.assertEqual(out(B.main, ["create", "--data", str(self.data), "--store", str(self.store)], now=NOW)[0], 0)

    def test_killed_at_any_moment_while_another_process_writes(self):
        """Real processes: a bot that writes without pause into a write-ahead log, and backups killed at random moments."""
        w = self.writing("WAL")
        rnd, killed = random.Random(7), 0
        for k in range(10):
            p = self.program("create")
            try:
                p.communicate(timeout=0.15 + rnd.random() * 0.9)
            except subprocess.TimeoutExpired:
                p.send_signal(rnd.choice((signal.SIGKILL, signal.SIGTERM)))
                p.communicate()
                killed += 1
            for f in B.finished(self.store):                        # whatever counts as finished is sound
                B.verify(f)
            time.sleep(1.05 if p.returncode == 0 else 0)            # names have a resolution of one second
        self.assertGreater(killed, 0)
        time.sleep(1.05)
        p = self.program("create")
        o = p.communicate(timeout=120)[0]
        self.assertEqual(p.returncode, 0, o)
        self.assertEqual(list(self.store.glob("*.partial")), [])
        rows = json.loads((B.finished(self.store)[-1] / "manifest.json").read_text())["files"]
        live = next(f["rows"] for f in rows if f["name"] == "live.db")
        self.assertEqual((live["a"], live["a"] > 0), (live["b"], True))
        self.assertIsNone(w.poll())                                 # the bot was never disturbed
        self.assertEqual(out(B.main, ["drill", "--store", str(self.store)])[0], 0)

    def test_a_disk_that_fills_up_at_any_point(self):
        """The operating system refuses to write beyond a size, at many sizes: SQLite, gzip and the record each hit it."""
        self.sql(self.data / "signals.db", ("INSERT INTO s SELECT randomblob(900) FROM s",))
        self.create()
        good, live = self.files(), {p.name: p.read_bytes() for p in self.data.iterdir()}
        failed = 0
        for limit in (0, 40, 200, 1000, 5000, 20000, 60000, 200000, 400000):
            p = self.program("create", preexec_fn=lambda n=limit: resource.setrlimit(resource.RLIMIT_FSIZE, (n, n)))
            o = p.communicate(timeout=60)[0]
            if p.returncode:
                failed += 1
                self.assertEqual(p.returncode, 1, o)
                self.assertIn("BACKUP FAILED", o)
                self.assertEqual(self.files(), good)
        self.assertGreaterEqual(failed, 7)
        self.assertEqual({p.name: p.read_bytes() for p in self.data.iterdir()}, live)

    def test_a_file_that_may_not_be_read_or_a_store_that_may_not_be_written(self):
        """As an ordinary user, because root may read everything."""
        self.create()
        good = self.files()
        os.chmod(self.data / "signals.db", 0)
        nobody = {}
        if os.geteuid() == 0:
            nobody = dict(preexec_fn=lambda: (os.setgroups([]), os.setgid(65534), os.setuid(65534)))
            for p in [self.t, *self.t.rglob("*")]:
                os.chown(p, 65534, 65534)
        p = self.program("create", **nobody)
        o = p.communicate(timeout=60)[0]
        if "can't open file" in o or "Permission denied" in o and "BACKUP" not in o:
            self.skipTest("another user cannot run this checkout")
        self.assertEqual((p.returncode, "BACKUP FAILED: signals.db cannot be copied" in o), (1, True), o)
        self.assertEqual(self.files(), good)
        os.chmod(self.data / "signals.db", 0o600)
        self.store.rename(self.t / "kept")
        self.store.write_text("a file where the folder should be")
        p = self.program("create", **nobody)
        o = p.communicate(timeout=60)[0]
        self.assertEqual((p.returncode, "BACKUP FAILED" in o), (1, True), o)

    def test_a_store_that_was_opened_to_others_is_closed_again(self):
        self.store.mkdir(mode=0o777)
        os.chmod(self.store, 0o777)
        self.create()
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o700)

    def test_a_drill_whose_journal_the_monitor_cannot_read_is_not_ok(self):
        self.journal.unlink()
        self.sql(self.journal, ("CREATE TABLE other (x)",))
        self.create()
        rc, o = out(B.main, ["drill", "--store", str(self.store)])
        self.assertEqual((rc, "cannot read the restored journal" in o), (1, True), o)

    def test_retention(self):
        names = [(NOW + timedelta(days=k)).strftime("%Y%m%dT%H%M%SZ") for k in range(100)]
        gone = B.expired(names)
        kept = [n for n in names if n not in gone]
        self.assertEqual(kept[-14:], names[-14:])
        older = kept[:-14]
        self.assertTrue(all(datetime.strptime(n[:8], "%Y%m%d").weekday() == 6 for n in older), older)       # the last of its week
        self.assertEqual(len({datetime.strptime(n[:8], "%Y%m%d").isocalendar()[:2] for n in kept}), 8)
        self.assertEqual(B.expired(names[:14]), [])
        for k in range(3):
            self.create(NOW + timedelta(days=k))
        (self.store / "notes").mkdir()
        (self.store / "20200101T000000Z").mkdir()                   # no record: not ours to delete
        with mock.patch.multiple(B, KEEP_DAILY=2, KEEP_WEEKLY=1):
            self.create(NOW + timedelta(days=3))
        self.assertEqual(sorted(p.name for p in self.store.iterdir() if p.is_dir()), ["20200101T000000Z", "20270122T222000Z", "20270123T222000Z", "notes"])


class HostChecks(Base):
    G = H.GIB

    def test_disk(self):
        for free, st, sev in ((20 * self.G, OK, WARN), (5 * self.G, OK, WARN), (5 * self.G - 1, ALARM, WARN), (2 * self.G, ALARM, WARN), (2 * self.G - 1, ALARM, CRITICAL), (0, ALARM, CRITICAL),
                              (None, UNKNOWN, CRITICAL), (-1, UNKNOWN, CRITICAL), (True, UNKNOWN, CRITICAL), ("9", UNKNOWN, CRITICAL)):
            r = H.check_disk(free)
            self.assertEqual((r.status, r.severity), (st, sev), free)

    def state(self, utc=NOW.isoformat(), missing=(), found=True):
        return dict(found=found, missing=missing if missing is None else dict(missing), complete_utc=utc)

    def test_backup_age(self):
        for age, st, sev in ((0, OK, WARN), (26, OK, WARN), (26.1, ALARM, WARN), (50, ALARM, WARN), (50.1, ALARM, CRITICAL), (-1, UNKNOWN, WARN)):
            whole, r = H.check_backups(self.state((NOW - timedelta(hours=age)).isoformat()), NOW)
            self.assertEqual((whole.status, r.check, r.status, r.severity), (OK, "backup_age", st, sev), age)
        for bad in (None, "", "x", "2027-01-20T10:00:00", 5):
            self.assertEqual(H.check_backups(self.state(bad), NOW)[1].status, UNKNOWN)

    def test_completeness_is_judged_apart_from_the_age(self):
        whole, age = H.check_backups(self.state(missing={"b.db": "gone", "a.db": "x"}), NOW)       # a complete one is fresh, the newest is not complete
        self.assertEqual((whole.check, whole.status, whole.severity, whole.detail, age.status), ("backup_complete", ALARM, CRITICAL, "INCOMPLETE: a.db: x; b.db: gone", OK))
        for st in (None, {}, self.state(missing=None), self.state(found=False), self.state(found=1), dict(self.state(), missing=["a.db"]), dict(self.state(), missing=0)):
            self.assertEqual((H.check_backups(st, NOW)[0].status, H.check_backups(st, NOW)[0].severity), (UNKNOWN, CRITICAL), st)

    def test_in_the_monitor(self):
        kw = dict(journal_db=str(self.journal), now=NOW, interval=timedelta(minutes=15), market_open=False, gateway_health=None, observations={})
        self.assertNotIn("disk_space", {r.check for r in RC.collect(**kw)})
        got = {r.check: r.status for r in RC.collect(**kw, host={"free_bytes": 9 * self.G, "backups": self.state()})}
        self.assertEqual((got["disk_space"], got["backup_complete"], got["backup_age"]), (OK, OK, OK))
        got = {r.check: r.status for r in RC.collect(**kw, host={})}
        self.assertEqual((got["disk_space"], got["backup_complete"], got["backup_age"]), (UNKNOWN,) * 3)
        self.assertEqual(RC.read_host(str(self.store))["backups"], dict(found=False, missing=None, complete_utc=None))
        self.create()
        h = RC.read_host(str(self.store))
        self.assertEqual((h["backups"], h["free_bytes"] > 0), (self.state(), True))
        m = self.store / "20270120T222000Z/manifest.json"
        good = json.loads(m.read_text())
        for bad in ("x", "[]", *(json.dumps({k: v for k, v in good.items() if k != gone}) for gone in ("missing", "expected", "created_at_utc", "files")),
                    *(json.dumps(dict(good, **kv)) for kv in (dict(missing=[]), dict(missing=None), dict(missing={"a": 1}), dict(expected=[]), dict(expected={"a": 1}), dict(files=[]), dict(created_at_utc=5)))):
            m.write_text(bad)
            self.assertEqual(RC.read_host(str(self.store))["backups"], dict(found=True, missing=None, complete_utc=None), bad[:80])

    def test_the_program_with_the_flag(self):
        o = io.StringIO()
        with redirect_stdout(o):
            RC.main(["--journal", str(self.journal), "--alarms-db", str(self.t / "a.db"), "--log", str(self.t / "m.log"), "--host-checks", "--backups-dir", str(self.store)],
                    now=NOW, health=lambda: None, market_state=lambda *a: None)
        names = [c[0] for c in json.loads(o.getvalue())["checks"]]
        self.assertEqual(names[-3:], ["disk_space", "backup_complete", "backup_age"])


class Summary(Base):
    def setUp(self):
        super().setUp()
        self.sql(self.data / "signals.db", ("CREATE TABLE portfolio_risk_state (key TEXT, value TEXT)",),
                 ("INSERT INTO portfolio_risk_state VALUES ('broker_allocation_policy', ?)", json.dumps({"ibkr_paper": {"auto_trading_enabled_until_utc": "2027-01-20T23:00:00+00:00"}})))
        self.alarm_db = str(self.data / "monitor_alarms.db")
        Monitor(self.alarm_db, clock=lambda: NOW).evaluate([CheckResult("gateway", OK, CRITICAL, "fine")])
        self.create()

    def cycle(self, key, at="2027-01-20T15:00:00+00:00", state="DONE", reason=None):
        self.sql(self.journal, ("INSERT INTO loop_cycles (cycle_key, started_at_utc, state, reason) VALUES (?,?,?,?)", key, at, state, reason))

    def order(self, ref, state, at="2027-01-20T15:00:00+00:00"):
        self.sql(self.journal, ("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, submitted_at_utc, updated_at_utc) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                ref, "k", ref, "long", 1, state, "ibkr_paper", at, at, at))

    def trade(self, i, pnl, final=1, at="2027-01-20T19:00:00+00:00", kind="edge_paper_trade"):
        self.sql(self.journal, ("INSERT INTO paper_trade_outcomes (trade_id, realized_pnl, fees_final, exit_filled_at_utc, record_kind) VALUES (?,?,?,?,?)", i, pnl, final, at, kind))

    def get(self, day=DAY, now=NOW, free=20 * H.GIB):
        r = D.summary(day, now, data=self.data, store=self.store, free_bytes=free)
        return r, {l.split(":", 1)[0]: l.split(":", 1)[1].strip() for l in r["text"].splitlines()[1:]}

    def test_a_full_day(self):
        self.cycle("a")
        self.cycle("b", reason="risk:pnl_unknown")
        self.cycle("c", reason="risk:other")
        self.cycle("d", at="2027-01-21T04:59:00+00:00")                      # still 20 January in New York
        self.cycle("e", at="2027-01-21T05:01:00+00:00")
        self.order("X", "OPEN")
        self.order("Y", "CLOSED", at="2027-01-19T15:00:00+00:00")
        self.trade("1", 12.5)
        self.trade("2", -20.25)
        self.trade("3", 500.0, final=0)                                      # a figure without its final fees is not a result
        self.trade("4", 100.0, at="2027-01-15T19:00:00+00:00")
        self.trade("5", 9999.0, kind="simulated")
        r, l = self.get()
        self.assertEqual(l, {"Scans": "4 run, 0 interrupted", "No entry because": "risk (2)", "Entries sent": "1", "Open or unresolved": "1 open, 0 waiting, 0 need review",
                             "Trades closed": "3", "Net result": "-$7.75 from 2 trade(s), 1 not final yet; since the start: $92.25 from 3 trade(s), 1 not final yet",
                             "Alarms": "0 new (0 critical), 0 open now", "Paper authorisation": "valid until 20 Jan 23:00 UTC", "Backup": "newest complete backup 0.0 h old", "Disk": "20.0 GiB free", "Clean day": "yes"})
        self.assertTrue(r["clean"])
        self.assertTrue(r["text"].startswith("Paper trading, Wednesday 20 January 2027"))

    def test_each_problem_makes_the_day_not_clean(self):
        self.assertEqual(self.get()[1]["Clean day"], "NO: no scan ran")
        self.cycle("a")
        self.assertTrue(self.get()[0]["clean"])
        for change, why in ((lambda: self.cycle("b", state="INTERRUPTED"), "interrupted scans"), (lambda: self.order("Z", "NEEDS_REVIEW"), "trades that need review"),
                            (lambda: Monitor(self.alarm_db, clock=lambda: NOW).evaluate([CheckResult("gateway", ALARM, CRITICAL, "down")]), "a critical alarm")):
            change()
            self.assertIn(why, self.get()[1]["Clean day"])
        self.assertIn("1 new (1 critical), 1 open now: gateway", self.get()[1]["Alarms"])
        self.sql(Path(self.alarm_db), ("UPDATE monitor_alarms SET state='CLOSED', raised_at_utc='2027-01-10T15:00:00+00:00'",))
        self.assertEqual(self.get()[1]["Alarms"], "0 new (0 critical), 0 open now")
        self.assertIn("disk", self.get(free=H.GIB)[1]["Clean day"])
        self.assertIn("backup", self.get(now=NOW + timedelta(days=3))[1]["Clean day"])

    def test_a_warning_alone_does_not_spoil_the_day(self):
        self.cycle("a")
        Monitor(self.alarm_db, clock=lambda: NOW).evaluate([CheckResult("data_freshness", ALARM, WARN, "stale")])
        self.assertTrue(self.get()[0]["clean"])

    def test_unreadable_is_unknown_never_zero(self):
        self.cycle("a")
        for db, names in ((self.journal, ["Scans", "Entries sent", "Open or unresolved", "Trades closed", "Net result"]), (Path(self.alarm_db), ["Alarms"]), (self.data / "signals.db", ["Paper authorisation"])):
            old = db.read_bytes()
            for bad in (b"garbage" * 1000, None):
                db.write_bytes(bad) if bad else db.unlink()
                r, l = self.get()
                self.assertEqual({k for k, v in l.items() if v == "UNKNOWN"}, set(names))
                self.assertFalse(r["clean"])
                self.assertIn("NOT PROVEN: unknown", l["Clean day"])
            db.write_bytes(old)
        self.assertEqual(self.get(free=None)[1]["Disk"], "UNKNOWN")
        shutil.rmtree(self.store)
        self.assertEqual(self.get()[1]["Backup"], "UNKNOWN")

    def test_authorisation(self):
        self.assertEqual(self.get(now=NOW + timedelta(hours=1))[1]["Paper authorisation"], "none now")
        for v in ({}, {"ibkr_paper": {"auto_trading_enabled_until_utc": None}}):
            self.sql(self.data / "signals.db", ("UPDATE portfolio_risk_state SET value=?", json.dumps(v)))
            self.assertEqual(self.get()[1]["Paper authorisation"], "none now")

    def test_the_day(self):
        z = timezone.utc
        for now, d in ((datetime(2027, 1, 20, 22, 20, tzinfo=z), date(2027, 1, 20)), (datetime(2027, 1, 20, 20, 59, tzinfo=z), date(2027, 1, 19)), (datetime(2027, 1, 20, 21, 0, tzinfo=z), date(2027, 1, 20)),
                       (datetime(2027, 1, 23, 22, 20, tzinfo=z), date(2027, 1, 22)), (datetime(2027, 1, 25, 12, 0, tzinfo=z), date(2027, 1, 22)), (datetime(2027, 7, 14, 20, 0, tzinfo=z), date(2027, 7, 14))):
            self.assertEqual(D.default_day(now), d, now)

    def run_daily(self, *a, now=NOW + timedelta(hours=1)):
        return out(D.main, ["--data", str(self.data), "--store", str(self.store), "--out", str(self.t / "daily"), *a], now=now)

    def test_the_daily_run(self):
        self.cycle("a")
        rc, o = self.run_daily()
        self.assertEqual(rc, 0, o)
        self.assertIn("BACKUP OK", o)
        self.assertIn("Clean day:             yes", (self.t / "daily/2027-01-20.txt").read_text())
        self.assertEqual(len(B.finished(self.store)), 2)
        self.assertEqual(self.run_daily("--summary-only")[0], 0)
        self.assertEqual(len(B.finished(self.store)), 2)
        self.assertEqual(self.run_daily("--summary-only", "--day", "nonsense")[0], 1)

    def test_a_failed_backup_still_gives_the_summary_and_exit_1(self):
        (self.data / "zz.db").write_bytes(b"not a database" * 100)
        rc, o = self.run_daily()
        self.assertEqual((rc, "BACKUP FAILED" in o, "Paper trading, " in o), (1, True, True))


class ALostDatabaseNeverLooksHealthy(Base):
    """Only through the real programs, as systemd starts them: the daily run, the monitor and the backup tool."""
    def setUp(self):
        super().setUp()
        with LoopJournal(str(self.journal))._tx() as c:
            c.execute("INSERT INTO loop_cycles (cycle_key, started_at_utc, state) VALUES ('a', '2027-01-20T15:00:00+00:00', 'DONE')")
            c.execute("INSERT INTO loop_cycles (cycle_key, started_at_utc, state) VALUES ('b', '2027-01-21T15:00:00+00:00', 'DONE')")
        self.sql(self.data / "signals.db", ("CREATE TABLE portfolio_risk_state (key TEXT, value TEXT)",), ("INSERT INTO portfolio_risk_state VALUES ('broker_allocation_policy', '{}')",))
        Monitor(str(self.data / "monitor_alarms.db"), clock=lambda: NOW).evaluate([CheckResult("gateway", OK, CRITICAL, "fine")])
        rc, o = self.daily(NOW)
        self.assertEqual((rc, "Clean day:             yes" in o), (0, True), o)
        self.assertTrue(self.healthy(NOW))
        self.good = {k: v for k, v in self.files().items()}
        self.next = NOW + timedelta(days=1)

    def daily(self, now, *a):
        return out(D.main, ["--data", str(self.data), "--store", str(self.store), "--out", str(self.t / "daily"), *a], now=now)

    def healthy(self, now):
        """What the operator sees: does the monitor say OK for everything about the backups?"""
        m = self.monitor(now)
        self.assertIn("backup_age", m)
        return set(m.values()) == {"OK"}

    def monitor(self, now):
        o = io.StringIO()
        with redirect_stdout(o):
            RC.main(["--journal", str(self.journal), "--alarms-db", str(self.t / "a.db"), "--log", str(self.t / "m.log"), "--host-checks", "--backups-dir", str(self.store)],
                    now=now, health=lambda: None, market_state=lambda *a: None)
        return {c[0]: c[1] for c in json.loads(o.getvalue())["checks"] if c[0].startswith(("backup", "disk"))}

    def tool(self, *a, now=None):
        return out(B.main, [*a, "--data", str(self.data), "--store", str(self.store)], now=now)

    def lost(self, now):
        """Nothing that reads the backups may call this healthy, and the earlier copies stay."""
        rc, o = self.daily(now)
        for later in (timedelta(0), timedelta(minutes=30), timedelta(hours=20)):
            self.assertFalse(self.healthy(now + later), "the monitor calls the backups healthy")
            self.assertEqual(self.monitor(now + later)["backup_complete"], "ALARM")
        self.assertEqual(rc, 1, o)
        self.assertIn("BACKUP INCOMPLETE: paper_lifecycles.db", o)
        self.assertRegex(o, r"Backup: +INCOMPLETE: paper_lifecycles\.db")
        self.assertRegex(o, r"Clean day: +NO: .*backup")
        self.assertRegex(self.daily(now, "--summary-only")[1], r"Clean day: +NO: .*backup")       # also without a new backup run
        self.assertIn("backup_complete", (self.t / "m.log").read_text())
        for verb in ("verify", "drill"):
            rc, o = self.tool(verb)
            self.assertEqual(rc, 3, o)
            self.assertIn("NOT A COMPLETE RECOVERY SET: paper_lifecycles.db", o)
        files = self.files()
        self.assertEqual({k: files.get(k) for k in self.good}, self.good)

    def test_the_journal_is_deleted(self):
        self.journal.unlink()
        self.daily(self.next)
        for hours, st in ((25, "OK"), (44, "ALARM")):                # the age belongs to the last COMPLETE backup
            self.assertEqual(self.monitor(NOW + timedelta(hours=hours))["backup_age"], st)
        for k in range(1, 4):
            self.lost(self.next + timedelta(days=k))

    def test_the_journal_is_deleted_and_the_loop_makes_a_new_empty_one(self):
        self.journal.unlink()
        LoopJournal(str(self.journal))
        for k in range(3):
            self.lost(self.next + timedelta(days=k))

    def test_the_journal_is_replaced_by_an_empty_file(self):
        self.journal.write_bytes(b"")                               # a valid SQLite database without tables
        self.lost(self.next)

    def test_records_disappear_from_the_journal(self):
        self.sql(self.journal, ("DELETE FROM loop_cycles WHERE cycle_key='a'",))
        self.lost(self.next)
        self.sql(self.journal, ("INSERT INTO loop_cycles (cycle_key, started_at_utc, state) VALUES ('c', '2027-01-21T16:00:00+00:00', 'DONE')",))
        self.assertEqual(self.daily(self.next + timedelta(days=1))[0], 0)      # as many as before: this check counts, it does not compare contents

    def test_a_table_disappears_from_another_database(self):
        self.sql(self.data / "signals.db", ("DROP TABLE s",))
        rc, o = self.daily(self.next)
        self.assertFalse(self.healthy(self.next), "the monitor calls the backups healthy")
        self.assertEqual((rc, "BACKUP INCOMPLETE: signals.db" in o), (1, True), o)

    def test_every_table_of_another_database_is_empty(self):
        self.sql(self.data / "signals.db", ("DELETE FROM s",))
        self.assertEqual(self.daily(self.next)[0], 0)                # one emptied table can be normal
        self.sql(self.data / "signals.db", ("DELETE FROM portfolio_risk_state",))
        rc, o = self.daily(self.next + timedelta(days=1))
        self.assertFalse(self.healthy(self.next + timedelta(days=1)), "the monitor calls the backups healthy")
        self.assertIn("signals.db: every table is empty", o)

    def test_a_backup_that_failed_today_is_not_covered_by_yesterdays(self):
        (self.data / "zz.db").write_bytes(b"not a database" * 100)
        rc, o = self.daily(self.next)
        self.assertEqual(rc, 1)
        self.assertRegex(o, r"Clean day: +NO: .*backup")

    def test_files_of_the_newest_backup_that_vanished(self):
        next(self.store.glob("2*/paper_lifecycles.db.gz")).unlink()
        self.assertFalse(self.healthy(NOW), "the monitor calls the backups healthy")
        self.assertRegex(self.daily(NOW, "--summary-only")[1], r"Clean day: +NOT PROVEN")

    def test_normal_changes_are_not_a_loss(self):
        self.sql(self.data / "signals.db", ("DELETE FROM s WHERE x > 10",), ("CREATE TABLE extra (x)",))         # old rows removed, a new table
        self.sql(self.data / "new.db", ("CREATE TABLE t (x)",))
        states = "INSERT INTO loop_data_states (decided_at_utc, saved_at_utc) VALUES ('x', 'x')"
        self.sql(self.journal, (states,), (states,))
        self.assertEqual(self.daily(NOW + timedelta(hours=1))[0], 0)
        self.sql(self.journal, ("DELETE FROM loop_data_states WHERE id=1",))                                     # the loop keeps only the newest 2,000 of these
        rc, o = self.daily(self.next)
        self.assertEqual((rc, "Clean day:             yes" in o), (0, True), o)
        self.assertTrue(self.healthy(self.next))

    def test_restored_or_accepted_is_healthy_again(self):
        saved = self.journal.read_bytes()
        self.journal.unlink()
        self.lost(self.next)
        self.journal.write_bytes(saved)
        self.assertEqual(self.daily(self.next + timedelta(days=1))[0], 0)
        self.assertTrue(self.healthy(self.next + timedelta(days=1)))
        self.journal.unlink()
        self.lost(self.next + timedelta(days=2))
        rc, o = self.tool("create", "--accept-missing", "paper_lifecycles.db", now=self.next + timedelta(days=3))
        self.assertEqual(rc, 0, o)
        self.assertTrue(self.healthy(self.next + timedelta(days=3)))
        self.assertEqual(json.loads((sorted(self.store.glob("2*"))[-1] / "manifest.json").read_text())["accepted"], ["paper_lifecycles.db"])

    def test_restore_does_not_choose_for_the_operator(self):
        self.journal.unlink()
        self.lost(self.next)
        rc, o = self.tool("restore", "--to", str(self.t / "new"))
        self.assertEqual((rc, (self.t / "new").exists()), (1, False), o)
        self.assertIn("20270120T222000Z", o)                        # it names the last complete one
        self.assertEqual(self.tool("restore", "--to", str(self.t / "new"), "--name", "20270120T222000Z")[0], 0)
        self.assertTrue((self.t / "new/paper_lifecycles.db").exists())
        self.assertEqual(self.tool("restore", "--to", str(self.t / "part"), "--name", "20270121T222000Z")[0], 3)
        self.assertFalse((self.t / "part/paper_lifecycles.db").exists())

    def test_incomplete_backups_never_push_out_complete_ones(self):
        for k in range(1, 20):
            self.assertEqual(self.daily(NOW + timedelta(days=k))[0], 0)
        saved, kept = self.journal.read_bytes(), {p.name for p in self.store.glob("2*")}
        self.journal.unlink()
        for k in range(20, 40):
            self.assertEqual(self.daily(NOW + timedelta(days=k))[0], 1)
        self.assertEqual(len({p.name for p in self.store.glob("2*")} - kept), 20)        # nothing at all is removed while a loss is open
        self.journal.write_bytes(saved)
        self.assertEqual(self.daily(NOW + timedelta(days=40))[0], 0)
        left = {p.name for p in self.store.glob("2*")}
        self.assertGreaterEqual(len(left & kept), 13)               # 14 complete ones, one of them new


class LogRotation(Base):
    CONF = REPO / "infra/logrotate/algo-paper"

    def test_every_log_of_the_units_is_rotated(self):
        conf = self.CONF.read_text()
        logs = set()
        for u in ("algo-paper-loop", "algo-paper-monitor", "algo-paper-daily"):
            for l in (REPO / "infra/systemd" / (u + ".service")).read_text().splitlines():
                if l.startswith(("StandardOutput=append:", "StandardError=append:")):
                    logs.add(l.split("append:")[1])
        self.assertEqual(len(logs), 6)
        self.assertEqual({l for l in conf.splitlines() if l.startswith("/")}, logs | {"/opt/algo-trader/logs/monitoring.log"})
        self.assertNotIn("copytruncate", conf)

    @unittest.skipUnless(shutil.which("logrotate"), "logrotate is not installed here")
    def test_with_the_real_logrotate(self):
        logs = self.t / "logs"
        logs.mkdir(mode=0o755)
        me = subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
        grp = subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip()
        conf = self.t / "conf"
        conf.write_text(self.CONF.read_text().replace("/opt/algo-trader/logs", str(logs)).replace("root root", "%s %s" % (me, grp)))
        conf.chmod(0o644)
        (logs / "monitoring.log").write_text("line\n")
        for _ in range(2):
            r = subprocess.run([shutil.which("logrotate"), "-f", "-s", str(self.t / "state"), str(conf)], capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stderr), (0, ""))
            (logs / "monitoring.log").write_text("again\n")
        self.assertEqual(sorted(p.name for p in logs.iterdir()), ["monitoring.log", "monitoring.log.1", "monitoring.log.2.gz"])
        self.assertEqual(gzip.decompress((logs / "monitoring.log.2.gz").read_bytes()), b"line\n")


class Boundaries(unittest.TestCase):
    def test_no_broker_no_network_no_message(self):
        for f in ("tools/operations/backup.py", "tools/operations/daily.py", "bot/monitoring/host.py"):
            t = (REPO / f).read_text()
            for w in ("ib_insync", "requests", "urllib", "socket", "telegram", "smtplib", "placeOrder", "environ"):
                self.assertNotIn(w, t.lower() if w.islower() else t, f)

    def test_the_programs_start(self):
        for f in ("backup", "daily"):
            r = subprocess.run([sys.executable, "-I", "-B", str(REPO / "tools/operations" / (f + ".py")), "--help"], cwd="/", capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()

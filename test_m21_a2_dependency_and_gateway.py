"""test_m21_a2_dependency_and_gateway.py: the pandas-ta diagnostic and correction, the gateway evidence script, the
guarded gateway start and the output capture, run for real against temporary folders and fake system commands.

EVIDENCE CLASS: OFFLINE SIMULATION. No VPS, gateway, broker or network. The correction runs real pip in a throw-away
virtualenv holding hand-made packages with the names, versions and requirements that matter.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

RUN = Path(__file__).resolve().parent / "docs" / "runbooks"
CHECK = RUN / "a2" / "a2_dependency_check.py"
REMOVE = (RUN / "a2" / "a2_remove_pandas_ta.sh").read_text()
CAPTURE = (RUN / "a2" / "capture.sh").read_text()
EVIDENCE = RUN / "paper" / "paper_gateway_evidence.py"
P2 = (RUN / "paper" / "paper_p2_gateway.sh").read_text()
REF = "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-1"
SECRETS = ("hunter2", "s3cr3t", "myibuser", "DU1234567", "203.0.113.9", "vps-secret-host")


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def exe(p, body):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("#!/bin/bash\n" + body + "\n")
    p.chmod(0o755)


# ─── the dependency diagnostic and correction ───────────────────────────────
PACKAGES = {  # name: (version, requirements, module body)
    "numpy": ("1.26.4", [], "__version__ = '1.26.4'"), "pandas": ("2.2.3", ["numpy>=1.26.0"], "__version__ = '2.2.3'"),
    "numba": ("0.61.2", ["numpy<2.3,>=1.24"], ""), "tqdm": ("4.67.1", [], ""),
    "pandas-ta": ("0.4.71b0", ["numba==0.61.2", "numpy>=2.2.6", "pandas>=2.3.2", "tqdm>=4.67.1"], "import numba"),
    "flask": ("3.1.0", [], ""), "sklearn": ("1.8.0", [], ""), "xgboost": ("2.0", [], ""), "pyarrow": ("24.0", [], ""),
    "ib_insync": ("0.9.86", [], ""), "yfinance": ("0.2.55", ["pandas>=1.3"], ""), "alpaca": ("0.8", [], "")}


def make_package(site, name, version, requires, body):
    mod = name.replace("-", "_")
    di = "%s-%s.dist-info" % (mod, version)
    files = {mod + "/__init__.py": body + "\n", mod + "/data.py": "X = %r\n" % name,
             di + "/METADATA": "Metadata-Version: 2.1\nName: %s\nVersion: %s\n%s" % (name, version, "".join("Requires-Dist: %s\n" % r for r in requires)),
             di + "/INSTALLER": "pip\n", di + "/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    if name == "pandas-ta":
        files[di + "/REQUESTED"] = ""
    rec = ""
    for f, t in files.items():
        (site / f).parent.mkdir(parents=True, exist_ok=True)
        (site / f).write_text(t)
        rec += "%s,sha256=%s,%d\n" % (f, base64.urlsafe_b64encode(hashlib.sha256(t.encode()).digest()).decode().rstrip("="), len(t))
    (site / di / "RECORD").write_text(rec + di + "/RECORD,,\n")


class Correction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name).resolve() / "base"
        app = cls.base / "app"
        r = subprocess.run([sys.executable, "-m", "venv", str(app / "venv")], capture_output=True)
        if r.returncode:
            cls.tmp.cleanup()
            raise unittest.SkipTest("this Python cannot create a virtualenv with pip")
        site = next((app / "venv/lib").glob("python3*/site-packages"))
        for n, (v, req, body) in PACKAGES.items():
            make_package(site, n, v, req, body)
        cls.site = site.relative_to(cls.base)
        (app / "bot").mkdir()
        (app / "bot/a.py").write_text("import pandas\n")
        (app / "requirements.txt").write_text("pandas==2.2.3\nnumpy==1.26.4\n")
        (app / "data").mkdir()
        (app / "data/kill_switch.json").write_text('{"active": true}')
        for a in (["init", "-q"], ["add", "bot", "requirements.txt"]):
            subprocess.run(["git", "-C", str(app)] + a, check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        # A fresh copy at the same depth: the scripts take the app path as a constant, replaced here.
        self.d = Path(tempfile.mkdtemp(dir=self.tmp.name))
        self.addCleanup(shutil.rmtree, self.d, True)
        shutil.copytree(self.base / "app", self.d / "app", symlinks=True)
        # The archive lies inside the scanned home folder, as on the VPS.
        self.app, self.store, self.bin = self.d / "app", self.d / "root/algo-trader-deps", self.d / "bin"
        (self.d / "root").mkdir()
        self.site = self.d / type(self).site
        run = self.d / "run"
        run.mkdir()
        # Places outside the app become folders of this test; the process table is not this test's subject.
        c = CHECK.read_text().replace('app="/opt/algo-trader"', "app=%r" % str(self.app))
        for a, b in (('"/opt", (app,)', "%r, (app,)" % str(self.d / "opt")), ('"/root", ()', "%r, ()" % str(self.d / "root")),
                     ('"/home", ()', "%r, ()" % str(self.d / "home")), ("proc=\"/proc\"", "proc=%r" % str(self.d / "proc")),
                     # The machine that runs the test has its own units and cron folders, and a user without rights cannot read all of them.
                     *(('"%s", ()' % x, "%r, ()" % str(self.d / x[1:])) for x in ("/etc/systemd", "/etc/cron.d", "/etc/cron.daily", "/etc/crontab", "/var/spool/cron", "/usr/local/bin"))):
            self.assertIn(a, c)
            c = c.replace(a, b)
        (self.d / "proc").mkdir()
        (run / "a2_dependency_check.py").write_text(c)
        s = REMOVE.replace("APP=/opt/algo-trader", "APP=%s" % self.app).replace("STORE=/root/algo-trader-deps", "STORE=%s" % self.store)
        (run / "remove.sh").write_text(s)
        self.run_dir = run
        exe(self.bin / "id", "echo 0")
        exe(self.bin / "runuser", 'shift 3; exec "$@"')
        exe(self.bin / "systemctl", 'case "$1" in is-enabled) echo ${UNIT_ENABLED:-disabled};; is-active) echo inactive;; show) echo MainPID=${PID:-7};; esac')

    def check(self):
        r = subprocess.run([str(self.app / "venv/bin/python3"), "-I", "-B", str(self.run_dir / "a2_dependency_check.py")], capture_output=True, text=True)
        self.assertEqual(r.stderr, "")
        return r.returncode, r.stdout

    def remove(self, *a, **env):
        e = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ["PATH"]), **dict(dict(A2_APPROVAL_REF=REF), **env))
        # Under nohup SIGHUP is ignored and a shell cannot trap it: give the script the default signals, as over SSH.
        r = subprocess.run(["bash", str(self.run_dir / "remove.sh"), *a], capture_output=True, text=True, env=e,
                           preexec_fn=lambda: [signal.signal(x, signal.SIG_DFL) for x in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)])
        return r.returncode, r.stdout

    def compile_package(self):
        """Bytecode listed in RECORD, as pip installs it (371 files on the VPS)."""
        subprocess.run([str(self.app / "venv/bin/python3"), "-I", "-m", "compileall", "-q", str(self.site / "pandas_ta")], check=True)
        rec = next(self.site.glob("pandas_ta-*.dist-info")) / "RECORD"
        rec.write_text(rec.read_text() + "".join("%s,,\n" % p.relative_to(self.site) for p in sorted((self.site / "pandas_ta").rglob("*.pyc"))))

    def test_libraries_that_already_fail_stop_it_before_any_change(self):
        (self.site / "xgboost/__init__.py").write_text("raise ImportError\n")
        self.refused("already fail to import")
        self.assertFalse(self.store.exists())

    def test_a_trial_restore_that_differs_stops_it_before_any_change(self):
        exe(self.bin / "tar", 'case "$*" in *-xpf*) /usr/bin/tar "$@"; echo x >> "$2/lib/%s/site-packages/pandas_ta/data.py";; *) exec /usr/bin/tar "$@";; esac'
            % self.site.parent.name)
        self.refused("trial restore did not reproduce")

    def tar_that(self, when, action):
        """The real tar, then `action` with $T = the folder it extracted into (when it matches)."""
        exe(self.bin / "tar", '/usr/bin/tar "$@"; rc=$?; T=$2/lib/%s/site-packages; case "$*" in %s) %s;; esac; exit $rc' % (self.site.parent.name, when, action))

    def test_a_trial_restore_with_another_mode_or_a_missing_folder_mode_stops_it(self):
        for action in ('chmod 600 "$T/pandas_ta/data.py"', 'chmod 700 "$T/pandas_ta"', 'touch -d 2001-01-01 "$T/pandas_ta/data.py"',
                       'touch -d 2001-01-01 "$T/pandas_ta"'):
            self.tar_that("*-xpf*", action)
            self.refused("trial restore did not reproduce")
            shutil.rmtree(self.store)

    def test_a_rollback_that_differs_is_reported(self):
        self.assertEqual(self.remove("apply")[0], 0)
        folder = next(self.store.iterdir())
        for action in ('echo x >> "$T/pandas_ta/data.py"', 'chmod 700 "$T/pandas_ta"', 'touch -d 2001-01-01 "$T/pandas_ta"'):
            self.tar_that("*-xpf*", action)
            rc, out = self.remove("rollback", str(folder))
            self.assertEqual(rc, 3, out)
            self.assertIn("the package's files differ from those before removal", out)
        (self.bin / "tar").unlink()
        self.assertEqual(self.remove("rollback", str(folder))[0], 0)

    def test_a_changed_folder_of_another_package_is_detected(self):
        s = self.run_dir / "remove.sh"
        s.write_text(s.read_text().replace('packages > "$DIR/packages.after"', 'chmod 700 %s; packages > "$DIR/packages.after"' % (self.site / "numpy")))
        rc, out = self.remove("apply")
        self.assertEqual(rc, 3, out)
        self.assertIn("a file of another package changed", out)

    def test_an_interruption_after_the_change_is_never_silent(self):
        s = self.run_dir / "remove.sh"
        for sig in ("INT", "TERM", "HUP"):
            self.setUp()
            s = self.run_dir / "remove.sh"
            s.write_text(s.read_text().replace('packages > "$DIR/packages.after"', 'kill -%s $$; packages > "$DIR/packages.after"' % sig))
            rc, out = self.remove("apply")
            self.assertEqual(rc, 3, out)
            self.assertIn("STOP: interrupted", out)
            self.assertIn("Undo with:", out)

    def test_every_record_of_the_archive_is_protected(self):
        self.assertEqual(self.remove("apply")[0], 0)
        folder = next(self.store.iterdir())
        for f in ("files.txt", "own.before", "packages.before", "inventory.all.before"):
            old = (folder / f).read_bytes()
            (folder / f).write_bytes(old + b"x\n")
            rc, out = self.remove("rollback", str(folder))
            self.assertEqual((rc, self.installed(), "damaged" in out), (2, False, True), f)
            (folder / f).write_bytes(old)

    def installed(self):
        return (self.site / "pandas_ta/__init__.py").exists()

    def refused(self, needle, *a, **env):
        rc, out = self.remove(*(a or ("apply",)), **env)
        self.assertEqual(rc, 2, out)
        self.assertIn(needle, out)
        self.assertIn("Nothing was changed", out)
        self.assertTrue(self.installed())
        return out

    def test_the_vps_state_is_reported_completely(self):
        rc, out = self.check()
        self.assertEqual(rc, 3, out)
        for l in ("  pandas-ta 0.4.71b0 has requirement numpy>=2.2.6, but you have numpy 1.26.4.",
                  "  pandas-ta 0.4.71b0 has requirement pandas>=2.3.2, but you have pandas 2.2.3.",
                  "  installed packages that need it: none", "  conflicts now: 2; after removal: 0",
                  "  REMOVAL SUPPORTED BY THIS EVIDENCE: yes", "  installed by: pip; asked for by name: yes; from a URL or local path: no",
                  "  its dependency numba: also needed by nothing else (would stay installed; harmless)"):
            self.assertIn(l + "\n", out)
        self.assertIn("exact offline rollback possible: yes", out)
        self.assertEqual(len(re.findall("^  - ", out, re.M)), 2, out)

    def test_the_machine_that_runs_the_test_does_not_matter(self):
        """GitHub's machine has a cron folder that a user without rights cannot read. The report must not depend on it."""
        text = (self.run_dir / "a2_dependency_check.py").read_text()
        self.assertEqual(re.findall(r'\("[^"]+", "(/[^"]*)", \(', text), [])
        (self.d / "var/spool/cron").mkdir(parents=True)
        (self.d / "var/spool/cron/root").write_text("0 1 * * * /usr/bin/python3 -c 'import pandas_ta'\n")
        out = self.check()[1]
        self.assertIn("  user cron tables           files read 1, unreadable 0, mentions: tracked 0, other 1", out)
        self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: NO", out)

    def test_every_kind_of_use_blocks_the_removal(self):
        (self.d / "opt/tool").mkdir(parents=True)
        for p, text in ((self.app / "bot/a.py", "import pandas_ta as ta\n"), (self.app / "local.py", "from pandas_ta import ema\n"),
                        (self.d / "opt/tool/job.sh", "pip install pandas-ta\n"), (self.d / "root/nightlyjob", "#!/usr/bin/python3\nimport pandas_ta\n"),
                        (self.d / "root/requirements-dev.txt", "pandas-ta\n"), (self.site / "yfinance/data.py", "import pandas_ta\n")):
            with self.subTest(p=p.name):
                old = p.read_text() if p.exists() else None
                p.write_text(text)
                rc, out = self.check()
                self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: NO", out)
                self.assertIn("mentions the package in 1 file(s)", out)
                if p.name == "a.py":
                    self.assertIn("    bot/a.py\n", out)
                else:
                    self.assertNotIn(p.name, out)                 # untracked names are not printed
                self.refused("does not support")
                p.write_text(old) if old is not None else p.unlink()

    def test_saved_terminal_output_and_programs_are_not_users(self):
        for p, t in (("root/.claude/out.txt", b"pandas-ta 0.4.71b0"), ("root/.claude/run.sh", b"grep pandas-ta"),
                     ("root/algo-trader-runbooks/abc/a2_remove_pandas_ta.sh", b"PKG=pandas-ta"), ("root/notes.txt", b"pandas-ta"), ("root/prog", b"\0ELF pandas-ta"),
                     ("root/longpandas_tape.py", b"import pandas_tape\n")):
            (self.d / p).parent.mkdir(parents=True, exist_ok=True)
            (self.d / p).write_bytes(t)
        self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: yes", self.check()[1])

    def test_a_package_that_needs_it_blocks_the_removal(self):
        make_package(self.site, "helper", "1.0", ["pandas-ta"], "")
        out = self.check()[1]
        self.assertIn("installed packages that need it: helper (required)", out)
        self.assertIn("after removal: 1", out)
        self.refused("does not support")

    def test_an_optional_extra_is_shown_but_does_not_block(self):
        make_package(self.site, "helper", "1.0", ['pandas-ta; extra == "ta"'], "")
        out = self.check()[1]
        self.assertIn("helper (optional extra only)", out)
        self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: yes", out)

    def test_a_running_user_blocks_the_removal(self):
        (self.d / "proc/42").mkdir()
        (self.d / "proc/42/maps").write_text("7f r-xp 0 0 0 /x/site-packages/llvmlite/binding/libllvmlite.so\n")
        out = self.check()[1]
        self.assertIn("running processes that loaded its libraries: 1", out)
        self.refused("does not support")

    def test_another_conflict_is_reported_and_blocks(self):
        make_package(self.site, "other", "1.0", ["tqdm>=99", "nothere"], "")
        out = self.check()[1]
        self.assertIn("other 1.0 requires nothere, which is not installed.", out)
        self.assertIn("conflicts now: 4; after removal: 2", out)
        self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: NO", out)

    def test_an_inexact_rollback_blocks(self):
        (self.site / "pandas_ta/data.py").unlink()
        out = self.check()[1]
        self.assertIn("exact offline rollback possible: NO", out)
        self.refused("does not support")

    def test_apply_removes_only_that_package_and_rollback_restores_it_exactly(self):
        def tree():
            return {str(p.relative_to(self.app)): (p.read_bytes() if p.is_file() else b"", oct(p.stat().st_mode), int(p.stat().st_mtime) if p.is_file() else 0)
                    for p in sorted((self.app / "venv").rglob("*")) if not p.is_symlink() and (p.suffix != ".pyc" or "pandas_ta" in str(p))
                    and (p.name != "__pycache__" or "pandas_ta" in str(p))}
        (self.site / "pandas_ta/data.py").chmod(0o640)
        self.compile_package()
        (self.site / "pandas_ta").chmod(0o751)
        before = tree()
        rc, out = self.remove("apply")
        self.assertEqual(rc, 0, out)
        self.assertIn("REMOVED pandas-ta 0.4.71b0. pip check: No broken requirements found.", out)
        gone = set(before) - set(tree())
        self.assertTrue(gone and all("pandas_ta" in g for g in gone), gone)
        self.assertEqual({k: v for k, v in before.items() if k not in gone}, tree())
        self.assertEqual(self.check()[0], 0)
        folder = next(self.store.iterdir())
        self.assertEqual((folder.stat().st_mode & 0o777, (folder / "package.tar").stat().st_mode & 0o777), (0o700, 0o600))
        self.assertEqual(self.remove("apply")[0], 2)                         # a second apply refuses
        rc, out = self.remove("rollback", str(folder))
        self.assertEqual(rc, 0, out)
        self.assertEqual(before, tree())                                     # files, bytecode, folders, modes, times
        self.assertEqual(self.check()[0], 3)
        self.assertIn("REMOVAL SUPPORTED BY THIS EVIDENCE: yes", self.check()[1])
        time.sleep(1.1)                                                      # the archive folder is named by the second
        self.assertEqual(self.remove("apply")[0], 0)                         # and it can be removed again

    def test_refusals_before_any_change(self):
        self.refused("containment", UNIT_ENABLED="enabled")
        (self.app / "data/kill_switch.json").write_text('{"active": "true"}')
        self.refused("containment")
        (self.app / "data/kill_switch.json").write_text('{"active": true}')
        self.refused("usage", "remove")
        self.refused("archive folder", "rollback", "/tmp/elsewhere")
        rc, out = self.remove("apply", A2_APPROVAL_REF="")
        self.assertEqual((rc, self.installed()), (2, True), out)
        exe(self.bin / "id", "echo 1000")
        self.refused("root")

    def test_an_unexpected_side_effect_is_reported_with_the_undo_command(self):
        # The dashboard process changes while pip runs.
        exe(self.bin / "systemctl", 'case "$1" in is-enabled) echo disabled;; is-active) echo inactive;; show) [ -e %s ] && echo MainPID=7 || echo MainPID=8;; esac'
            % (self.site / "pandas_ta/__init__.py"))
        rc, out = self.remove("apply")
        self.assertEqual(rc, 3, out)
        self.assertIn("the dashboard process changed", out)
        self.assertIn("Undo with: A2_APPROVAL_REF='%s' bash %s/a2_remove_pandas_ta.sh rollback %s/" % (REF, self.run_dir, self.store), out)

    def test_a_changed_file_of_another_package_is_detected(self):
        exe(self.bin / "runuser", "exit 0")
        s = self.run_dir / "remove.sh"
        s.write_text(s.read_text().replace('packages > "$DIR/packages.after"', 'echo "#" >> %s; packages > "$DIR/packages.after"' % (self.site / "numpy/data.py")))
        rc, out = self.remove("apply")
        self.assertEqual(rc, 3, out)
        self.assertIn("a file of another package changed", out)

    def test_a_damaged_archive_is_not_restored(self):
        self.assertEqual(self.remove("apply")[0], 0)
        folder = next(self.store.iterdir())
        shutil.copytree(folder, self.d / "elsewhere")                        # an archive from any other place is refused
        rc, out = self.remove("rollback", str(self.d / "elsewhere"))
        self.assertEqual((rc, self.installed()), (2, False), out)
        with open(folder / "package.tar", "ab") as f:
            f.write(b"x")
        rc, out = self.remove("rollback", str(folder))
        self.assertEqual((rc, self.installed()), (2, False), out)
        self.assertIn("damaged", out)

    def test_no_download_no_service_action(self):
        code = "\n".join(l for l in REMOVE.splitlines() if not l.lstrip().startswith("#"))
        self.assertEqual(re.findall(r"pip [^|\n]*?\b(install|download|wheel)\b", code), [])
        self.assertEqual(set(re.findall(r"systemctl (\S+)", code)), {"is-enabled", "is-active", "show"})
        self.assertNotRegex(code, r"curl|wget|git ")


# ─── gateway evidence ───────────────────────────────────────────────────────
HOST = "+0000 vps-secret-host "
SEP3 = ["06:43:01" + HOST + "systemd[1]: Starting apt-daily-upgrade.service - Daily apt upgrade and clean activities...",
        "06:44:53" + HOST + "systemd[1]: Stopping ibgateway.service - Interactive Brokers Gateway hunter2...",
        "06:44:54" + HOST + "systemd[1]: ibgateway.service: Main process exited, code=exited, status=1/FAILURE",
        "06:44:54" + HOST + "systemd[1]: ibgateway.service: Failed with result 'exit-code'.",
        "06:44:54" + HOST + "systemd[1]: Started ibgateway.service - Interactive Brokers Gateway (IBC headless).",
        "06:46:27" + HOST + "systemd[1]: Stopping ibgateway.service - Interactive Brokers Gateway hunter2...",
        "06:46:28" + HOST + "systemd[1]: ibgateway.service: Start request repeated too quickly.",
        "06:46:30" + HOST + "sudo[9]: myibuser : TTY=pts/0 ; PWD=/ ; USER=root ; COMMAND=/usr/bin/systemctl stop ibgateway",
        "06:46:31" + HOST + "sshd[1]: Accepted publickey for myibuser from 203.0.113.9 port 22 ssh2: s3cr3t",
        "06:46:32" + HOST + "app[1]: password hunter2 ibgateway restart"]


class GatewayEvidence(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.m = load(EVIDENCE)
        self.unit = dict(ActiveState="failed", SubState="failed", Result="exit-code", ExecMainStatus="1", NRestarts="0", UnitFileState="enabled",
                         Restart="always", RestartUSec="30s", StartLimitIntervalUSec="10min", StartLimitBurst="3", NeedDaemonReload="no")
        self.sep3, self.sep1 = SEP3, ["06:48:58" + HOST + "systemd[1]: ibgateway.service: Failed with result 'exit-code'."]
        for p in ("etc/needrestart/conf.d", "log/apt", "log/ibgateway", "ibc", "home/Jts/ibgateway/1030/jars", "proc/5", "tmp"):
            (self.d / p).mkdir(parents=True)
        (self.d / "log/apt/history.log").write_text(
            "\nStart-Date: 2026-09-03  06:43:10\nCommandline: /usr/bin/unattended-upgrade hunter2\nUpgrade: libssl3t64:amd64 (3.0, 3.1), openssl:amd64 (3.0, 3.1)\nEnd-Date: 2026-09-03  06:46:20\n")
        self.log("2026-08-30 23:46:00:000 IBC: Login has completed\n" + "x" * 70000 + "\n")
        (self.d / "ibc/start_ibgateway.sh").write_text("#!/bin/bash\nTWS_MAJOR_VRSN=1030\nTWSPASSWORD=hunter2\n")
        (self.d / "ibc/start_ibgateway.sh").chmod(0o755)
        (self.d / "ibc/IBC.jar").write_text("")
        (self.d / "proc/stat").write_text("cpu 1\nbtime 1767225600\n")
        (self.d / "proc/meminfo").write_text("MemTotal: 4000000 kB\nMemAvailable: 3000000 kB\nSwapFree: 0 kB\n")
        (self.d / "proc/5/cmdline").write_bytes(b"/usr/bin/Xvfb\0:99\0-auth\0hunter2\0")

    def log(self, t):
        (self.d / "log/ibgateway/ibgateway.log").write_text(t)

    def fake(self, *a):
        if a[0] == "systemctl":
            return 0, "".join("%s=%s\n" % x for x in self.unit.items())
        day = a[2][:10]
        return 0, "".join("%sT%s\n" % (day, l) for l in (self.sep3 if day == "2026-09-03" else self.sep1))

    def go(self, needrestart=True):
        o, real = io.StringIO(), os.path.exists
        with mock.patch.object(self.m, "run", self.fake), mock.patch.object(self.m.os, "geteuid", lambda: 0), \
             mock.patch.object(self.m.os.path, "exists", lambda p: needrestart if p == "/usr/sbin/needrestart" else real(p)), redirect_stdout(o):
            rc = self.m.main(*(str(self.d / x) for x in ("etc", "log", "ibc", "home", "proc", "tmp")))
        for s in SECRETS:
            self.assertNotIn(s, o.getvalue())
        return rc, o.getvalue()

    def test_the_september_stop(self):
        rc, out = self.go()
        self.assertEqual(rc, 3)
        for l in ("    2026-09-03 06:44:53  gateway: stop requested", "    2026-09-03 06:46:28  gateway: start refused, too many starts",
                  "    2026-09-03 06:46:30  systemctl run on the gateway through sudo", "    2026-09-03 06:46:31  login over SSH",
                  "    2026-09-03 package runs: 06:43:10 (2 packages)", "  3 September: 10 journal line(s), 9 recognised"):
            self.assertIn(l + "\n", out)
        self.assertIn("automatic updates yes; start refused yes; a sudo command yes", out)
        self.assertIn("automatic updates may restart the gateway again", out)

    def test_nothing_found_is_said_plainly(self):
        self.sep3 = SEP3[1:5]
        (self.d / "log/apt/history.log").write_text("")
        out = self.go()[1]
        self.assertIn("automatic updates no; start refused no; a sudo command no", out)
        self.sep3 = []
        self.assertIn("journal for 3 September is empty or unreadable", self.go()[1])

    def test_exclusion_from_updates(self):
        p = self.d / "etc/needrestart/conf.d/90.conf"
        p.write_text("# ibgateway\n$nrconf{restart} = 'a';\n")
        out = self.go()[1]
        self.assertIn("mode: restarts services automatically", out)
        self.assertIn("excluded from automatic restarts: no", out)
        p.write_text("$nrconf{override_rc}{qr(^ibgateway)} = 0;\n")
        self.assertNotIn("may restart the gateway again", self.go()[1])

    def test_repeated_login_limit(self):
        for interval, burst, wait, endless in (("10min", "3", "30s", False), ("10s", "3", "30s", True), ("1min 30s", "3", "30s", True), ("1min 31s", "3", "30s", False),
                                               ("0", "3", "30s", True), ("infinity", "3", "30s", False), ("10min", "0", "30s", True)):
            self.unit.update(StartLimitIntervalUSec=interval, StartLimitBurst=burst, RestartUSec=wait)
            with self.subTest(interval=interval, burst=burst):
                self.assertEqual("retried without end" in self.go()[1], endless)
        self.unit["StartLimitIntervalUSec"] = "hunter2"
        self.assertIn("could not be worked out", self.go()[1])

    def test_old_rejection_in_the_health_checks_window(self):
        bad = "2026-07-01 10:00:00:000 IBC: Unrecognized Username or Password myibuser\n"
        ok = "2026-07-02 10:00:00:000 IBC: Login has completed\n"
        out = self.go()[1]
        self.assertIn("reads: no", out)
        self.log(bad + ok)
        out = self.go()[1]
        self.assertIn("set the log aside first", out)
        self.assertNotIn("newest login result is a rejection", out)
        self.log(ok + bad)
        self.assertIn("newest login result is a rejection", self.go()[1])
        self.log(bad + ok + "x" * 70000 + "\n")
        self.assertNotIn("set the log aside first", self.go()[1])

    def test_missing_parts(self):
        shutil.rmtree(self.d / "home/Jts")
        (self.d / "proc/5/cmdline").write_bytes(b"/usr/bin/Xvfb\0:1\0")
        (self.d / "proc/meminfo").write_text("MemAvailable: 500000 kB\n")
        out = self.go()[1]
        for n in ("version named by the start script was not found", "virtual display is not running", "less than 1 GiB"):
            self.assertIn(n, out)

    def test_clean_state_exits_zero(self):
        self.assertEqual(self.go(needrestart=False)[0], 0, self.go(needrestart=False)[1])


# ─── the guarded start ──────────────────────────────────────────────────────
class GatewayStart(unittest.TestCase):
    """A fake systemctl keeps the unit's state in files; `on_start` is the gateway's behaviour."""
    PROCESSES = {"100": "/system.slice/ibgateway.service", "101": "/system.slice/ibgateway.service/child", "200": "/system.slice/other.service",
                 "201": "/system.slice/ibgateway.service-x", "202": "/user.slice/system.slice/ibgateway.service", "203": "/"}

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        d = self.d
        for p in ("app/data", "ibc", "log", "s", "bin", "var", "proc"):
            (d / p).mkdir(parents=True)
        (d / "app/data/kill_switch.json").write_text('{"active": true}')
        (d / "app/.env").write_text("BROKER=ibkr_paper\nIBKR_LIVE_CONFIRMED=\n")
        (d / "ibc/config.paper.ini").write_text("IbPassword=hunter2\nTradingMode=paper\nOverrideTwsApiPort=4002\n")
        exe(d / "ibc/start.sh", "TRADING_MODE=paper\nIBC_INI=%s/ibc/config.paper.ini" % d)
        (d / "log/gw.log").write_text("Unrecognized Username or Password hunter2\n")
        self.on_start("echo active > $S/state; echo 4002 > $S/ports; echo 'Login has completed' >> $L")
        for pid, group in self.PROCESSES.items():
            (d / "proc" / pid).mkdir()
            (d / "proc" / pid / "cgroup").write_text("9:name=systemd:/x\n0::%s\n" % group)
        s = P2
        for a, b in (("PROC=/proc\n", "PROC=%s/proc\n" % d), ("APP=/opt/algo-trader", "APP=%s/app" % d), ("START=/opt/ibc/start_ibgateway.sh", "START=%s/ibc/start.sh" % d),
                     ("LOG=/var/log/ibgateway/ibgateway.log", "LOG=%s/log/gw.log" % d), ("WAIT=300; STEP=5; STEADY=30", "WAIT=4; STEP=0.2; STEADY=1"),
                     ("/var/lib/algo-trader/ALLOW_PAPER_LOOP", "%s/var/ALLOW_PAPER_LOOP" % d)):
            self.assertIn(a, s)
            s = s.replace(a, b)
        (d / "p2.sh").write_text(s)
        (d / "paper_gateway_install_check.py").write_text("import os, sys; sys.exit(3 if os.path.exists(%r) else 0)\n" % str(d / "s/not_installed"))
        exe(d / "gateway_update_exclusion.sh", '[ "$1" = check ] && [ ! -e %s/s/not_excluded ]' % d)
        (d / "s/state").write_text("failed\n")
        exe(d / "bin/id", "echo 0")
        exe(d / "bin/pgrep", "exit 0")
        # An entry in `ports` is <port> (held by the gateway, process 100) or <port>:<pid>+<pid> or <port>: (no owner shown).
        exe(d / "bin/ss", """S=%s/s; [ -e $S/ss_broken ] && exit 1; [ -e $S/ports ] || exit 0
for e in $(cat $S/ports); do p=${e%%%%:*}; o=100; [ "$e" = "$p" ] || o=${e#*:}; u=; for x in ${o//+/ }; do u="$u,(\\"java\\",pid=$x,fd=9)"; done
echo "LISTEN 0 50 127.0.0.1:$p 0.0.0.0:* ${u:+users:(${u#,})}"; done; echo 'LISTEN 0 5 [::]:14002 [::]:* users:(("x",pid=200,fd=1))'""" % d)
        exe(d / "bin/systemctl", """S=%s/s; L=%s/log/gw.log; echo "$*" >> $S/calls
case "$*" in
  "is-enabled algo-trader.service") cat $S/bot 2>/dev/null || echo disabled;;
  "is-active algo-trader.service") echo inactive;;
  "show algo-paper-loop.timer"*) cat $S/timer 2>/dev/null || echo inactive;;
  "show ibgateway.service -p ControlGroup"*) cat $S/group 2>/dev/null || echo /system.slice/ibgateway.service;;
  "show ibgateway.service -p InvocationID"*) cat $S/run 2>/dev/null || echo aaa;;
  "show ibgateway.service -p ActiveState"*) cat $S/state;;
  "show ibgateway.service -p NRestarts"*) cat $S/n 2>/dev/null || echo 0;;
  "start ibgateway.service") . $S/on_start;;
  "stop ibgateway.service") [ -e $S/stuck ] || { echo inactive > $S/state; rm -f $S/ports; };;
esac""" % (d, d))

    def on_start(self, body):
        (self.d / "s/on_start").write_text(body + "\n")

    def go(self, mode="start", **env):
        e = dict(os.environ, PATH="%s/bin:%s" % (self.d, os.environ["PATH"]), P2_APPROVAL_REF=REF, PAPER_LOGIN_TESTED="yes")
        e.update(env)
        r = subprocess.run(["bash", str(self.d / "p2.sh"), mode], capture_output=True, text=True, env=e, timeout=60)
        self.assertNotIn("hunter2", r.stdout + r.stderr)
        return r.returncode, r.stdout

    def calls(self, verb):
        p = self.d / "s/calls"
        return [l for l in p.read_text().splitlines() if l.startswith(verb + " ")] if p.exists() else []

    def test_a_good_start(self):
        self.assertEqual(self.go("check")[0], 0)
        self.assertEqual(self.calls("start") + self.calls("stop") + self.calls("reset-failed"), [])
        rc, out = self.go()
        self.assertEqual(rc, 0, out)
        self.assertIn("RUNNING", out)
        self.assertEqual((len(self.calls("start")), self.calls("stop")), (1, []))
        old = list((self.d / "log").glob("gw.log.before-*"))
        self.assertEqual([p.read_text() for p in old], ["Unrecognized Username or Password hunter2\n"])
        self.assertEqual(self.go("stop")[0], 0)

    def test_every_bad_start_is_stopped_after_one_try(self):
        up = "echo active > $S/state; "
        for body, why in ((up + "echo 'IBC: Unrecognized Username or Password' >> $L; echo 4002 > $S/ports", "rejected the login"),
                          (up + "echo '4001 4002' > $S/ports", "a LIVE port opened"), (up + "echo 7496 > $S/ports", "a LIVE port opened"),
                          (up + "echo 1 > $S/n", "ended or restarted"), (up + "echo 7497 > $S/ports", "unexpected IBKR port"),
                          (up + "echo '4002 7497' > $S/ports", "unexpected IBKR port"),
                          (up + "echo 4002 > $S/ports; (sleep 0.6; echo bbb > $S/run) > /dev/null 2>&1 &", "ended or restarted"), ("echo failed > $S/state", "ended or restarted"),
                          (up, "not steadily open"), ("exit 1", "could not start")):
            with self.subTest(why=why, body=body):
                [p.unlink() for p in (self.d / "log").glob("*.before-*")]          # same second, same name
                for f in ("calls", "n", "ports", "run"):
                    (self.d / "s" / f).unlink(missing_ok=True)
                (self.d / "s/state").write_text("failed\n")
                self.on_start(body)
                rc, out = self.go()
                self.assertEqual(rc, 3, out)
                self.assertIn("STOPPED: ", out)
                self.assertIn(why, out)
                self.assertEqual((len(self.calls("start")), len(self.calls("stop"))), (1, 1))

    def test_the_port_must_belong_to_the_service(self):
        """BLOCKER #44-3. A listener is accepted only if every process that holds it is in the unit's control group."""
        up = "echo active > $S/state; "
        for ports, ok in (("4002", 1), ("4002:101", 1), ("4002:100+101", 1), ("4002:200", 0), ("4002:201", 0), ("4002:202", 0), ("4002:203", 0), ("4002:", 0),
                          ("4002:999", 0), ("4002:100+200", 0), ("4002 4002:200", 0), ("4002:200 4002", 0)):
            with self.subTest(ports=ports):
                self.setUp()
                self.on_start(up + "echo '%s' > $S/ports" % ports)
                rc, out = self.go()
                self.assertEqual(rc, 0 if ok else 3, out)
                self.assertIn("belongs to the gateway service" if ok else "STOPPED: port 4002 is not proven to belong", out)
                self.assertEqual(len(self.calls("stop")), 0 if ok else 1)
        for group in ("", "/", "ibgateway.service"):
            self.setUp()
            (self.d / "s/group").write_text(group + "\n")
            self.assertEqual(self.go()[0], 3, group)

    def test_a_listener_without_a_shown_owner_is_always_seen(self):
        """`ss` shows no process when the owner is hidden (another namespace, the kernel). The port must count all the same: before
        the start and during the watch, alone and among others, on every address form."""
        for port, what in (("4001", "no LIVE port"), ("7496", "no LIVE port"), ("4002", "no paper port"), ("7497", "no paper port")):
            for ports in (port + ":", port + ":200", "22: %s: 8080:200" % port):
                self.setUp()
                (self.d / "s/ports").write_text(ports + "\n")
                with self.subTest(before=ports):
                    self.assertRegex(self.go("check")[1], "NOT MET %s" % what)
                    rc, out = self.go()
                    self.assertEqual((rc, self.calls("start")), (2, []), out)
        for ports, why in (("4001:", "a LIVE port opened"), ("7496:", "a LIVE port opened"), ("4002 4001:", "a LIVE port opened"), ("4002 7496:", "a LIVE port opened"),
                           ("7497:", "unexpected IBKR port"), ("4002:", "not proven to belong"), ("4002 4002:", "not proven to belong")):
            self.setUp()
            self.on_start("echo active > $S/state; echo '%s' > $S/ports" % ports)
            with self.subTest(after=ports):
                rc, out = self.go()
                self.assertEqual(rc, 3, out)
                self.assertIn(why, out)
        for line in ("LISTEN 0 50 *:4001 *:*", "LISTEN 0 50 [::]:4001 [::]:*", "LISTEN 0 50 [::ffff:127.0.0.1]:4001 *:*", "LISTEN 0 50 127.0.0.1%lo:4001 0.0.0.0:*", "LISTEN 0      4096         0.0.0.0:4001      0.0.0.0:*          "):
            self.setUp()
            exe(self.d / "bin/ss", "echo '%s'" % line)
            self.assertRegex(self.go("check")[1], "NOT MET no LIVE port", line)
        for line in ("LISTEN 0 50 *:40010 *:*", "LISTEN 0 50 *:14001 *:*", "LISTEN 0 50 *:22 10.0.0.1:4001", "LISTEN 4001 7496 *:22 *:*"):
            self.setUp()
            exe(self.d / "bin/ss", "echo '%s'" % line)
            self.assertEqual(self.go("check")[0], 0, line)

    def test_a_foreign_listener_that_stays_is_state_unknown(self):
        self.on_start("echo active > $S/state; echo 4002:200 > $S/ports; touch $S/stays")
        f = self.d / "bin/systemctl"
        f.write_text(f.read_text().replace("rm -f $S/ports; }", "[ -e $S/stays ] || rm -f $S/ports; }"))
        rc, out = self.go()
        self.assertEqual(rc, 4, out)
        self.assertIn("another program holds it", out)
        self.assertEqual(self.go("stop")[0], 4)

    def test_ports_that_cannot_be_read_are_never_closed_ports(self):
        self.on_start("echo active > $S/state; echo 4002 > $S/ports; (sleep 0.6; touch $S/ss_broken) > /dev/null 2>&1 &")
        rc, out = self.go()
        self.assertEqual(rc, 4, out)
        self.assertIn("STATE UNKNOWN: the open ports could not be read", out)
        self.assertEqual(self.go("stop")[0], 4)

    def test_a_start_that_systemd_does_not_identify_is_stopped(self):
        (self.d / "s/run").write_text("\n")
        rc, out = self.go()
        self.assertEqual((rc, "did not identify this start" in out), (3, True), out)

    def test_a_running_verdict_never_claims_the_account(self):
        self.assertIn("does not prove which account is signed in", self.go()[1])

    def test_a_rejection_after_the_port_opened_is_still_caught(self):
        self.on_start("echo active > $S/state; echo 4002 > $S/ports; (sleep 0.6; echo 'Login failed' >> $L) > /dev/null 2>&1 &")
        rc, out = self.go()
        self.assertEqual(rc, 3, out)
        self.assertIn("rejected the login", out)

    def test_a_gateway_that_does_not_stop_is_state_unknown(self):
        (self.d / "s/stuck").write_text("")
        self.on_start("echo active > $S/state; echo 4001 > $S/ports")
        rc, out = self.go()
        self.assertEqual(rc, 4, out)
        self.assertIn("STATE UNKNOWN", out)
        self.assertEqual(self.go("stop")[0], 4)
        self.on_start("echo active > $S/state; echo 1 > $S/n; rm -f $S/ports")          # no port is open, but it still runs
        (self.d / "s/state").write_text("failed\n")
        (self.d / "s/ports").unlink()
        rc, out = self.go()
        self.assertEqual(rc, 4, out)
        self.assertIn("did not confirm that it stopped", out)

    def test_refusals_change_nothing(self):
        cases = ("bot is disabled", "kill switch", "paper loop", "not set to live", "TradingMode=paper", "TradingMode=paper", "TradingMode=paper",
                 "API port", "LIVE setting", "LIVE setting", "LIVE setting", "LIVE setting", "no LIVE port", "virtual display", "no LIVE port",
                 "is installed (C0)", "will not restart the gateway (C1)", "is installed (C0)", "will not restart the gateway (C1)",
                 "no paper port", "no paper port", "no paper port", "no paper port", "paper loop", "paper loop")
        for i, why in enumerate(cases):
            self.setUp()
            self.apply_case(i)
            with self.subTest(i=i, why=why):
                rc, out = self.go("check")
                self.assertEqual(rc, 2, out)
                self.assertRegex(out, "NOT MET [^\n]*" + re.escape(why))
                rc, out = self.go()
                self.assertEqual(rc, 2, out)
                self.assertEqual(self.calls("start") + self.calls("stop") + self.calls("reset-failed"), [])
                self.assertEqual(list((self.d / "log").glob("*.before-*")), [])

    def apply_case(self, i):
        d, ini = self.d, self.d / "ibc/config.paper.ini"
        [lambda: (d / "s/bot").write_text("enabled\n"), lambda: (d / "app/data/kill_switch.json").write_text('{"active": 1}'),
         lambda: (d / "var/ALLOW_PAPER_LOOP").write_text(""), lambda: (d / "ibc/start.sh").write_text("TRADING_MODE=live\nIBC_INI=%s\n" % ini),
         lambda: ini.write_text("TradingMode=live\n"), lambda: ini.write_text("TradingMode=paper\nTradingMode=live\n"), lambda: ini.unlink(),
         lambda: ini.write_text("TradingMode=paper\nOverrideTwsApiPort=4001\n"), lambda: (d / "app/.env").write_text("BROKER=ibkr_live\n"),
         lambda: (d / "app/.env").write_text("export IBKR_LIVE_CONFIRMED='yes'\n"), lambda: (d / "app/.env").write_text("IBKR_LIVE_ACCOUNT=U1\n"),
         lambda: (d / "app/.env").unlink(), lambda: (d / "s/ports").write_text("4001\n"), lambda: exe(d / "bin/pgrep", "exit 1"),
         lambda: exe(d / "bin/ss", "exit 1"), lambda: (d / "s/not_installed").write_text(""), lambda: (d / "s/not_excluded").write_text(""),
         lambda: (d / "paper_gateway_install_check.py").unlink(), lambda: (d / "gateway_update_exclusion.sh").unlink(),
         lambda: (d / "s/ports").write_text("4002:200\n"), lambda: (d / "s/ports").write_text("4002\n"), lambda: (d / "s/ports").write_text("7497:\n"),
         lambda: (d / "s/ss_broken").write_text(""), lambda: (d / "s/timer").write_text("\n"), lambda: (d / "s/timer").write_text("active\n")][i]()

    def test_approval_login_and_state_are_required(self):
        for env, why in ((dict(P2_APPROVAL_REF=""), "approval"), (dict(PAPER_LOGIN_TESTED=""), "PAPER user first")):
            rc, out = self.go(**env)
            self.assertEqual(rc, 2, out)
            self.assertIn(why, out)
        (self.d / "s/state").write_text("active\n")
        self.assertIn("not stopped", self.go()[1])
        self.assertEqual(self.calls("start"), [])


# ─── C0: installation, by IBC's rules ───────────────────────────────────────
class PortReach(unittest.TestCase):
    """Is the gateway's port closed for the internet? The firewall's answers below were taken from the real ufw 0.36.2."""
    HEAD = "Status: active\nLogging: on (low)\nDefault: deny (incoming), allow (outgoing), disabled (routed)\nNew profiles: skip\n\nTo                         Action      From\n--                         ------      ----\n"
    SSH = "22/tcp                     ALLOW IN    Anywhere                  \n"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = self.d = Path(t.name)
        exe(d / "start.sh", "IBC_INI=%s/config.ini" % d)
        (d / "config.ini").write_text("IbLoginId=myibuser\nIbPassword=hunter2\nAcceptIncomingConnectionAction=reject\n")
        (d / "ufw.default").write_text("# x\nIPV6=yes\n")
        s = (RUN / "paper" / "paper_port_reach.sh").read_text()
        for a, b in (("START=/opt/ibc/start_ibgateway.sh", "START=%s/start.sh" % d), ("UFW=/usr/sbin/ufw", "UFW=%s/ufw" % d), ("DEFAULTS=/etc/default/ufw", "DEFAULTS=%s/ufw.default" % d)):
            self.assertIn(a, s)
            s = s.replace(a, b)
        (d / "reach.sh").write_text(s)
        exe(d / "bin/id", "echo 0")
        self.ports()

    def ports(self, *addresses):
        exe(self.d / "bin/ss", "\n".join("echo 'LISTEN 0 50 %s 0.0.0.0:*'" % a for a in ("0.0.0.0:22", "127.0.0.1:14002") + addresses))

    def go(self, status=None):
        if status is not None:
            (self.d / "answer").write_text(status)
            exe(self.d / "ufw", '[ "$*" = "status verbose" ] && cat %s/answer' % self.d)
        r = subprocess.run(["bash", str(self.d / "reach.sh")], capture_output=True, text=True, env=dict(os.environ, PATH="%s/bin:%s" % (self.d, os.environ["PATH"])), timeout=30)
        for secret in SECRETS:
            self.assertNotIn(secret, r.stdout + r.stderr)
        return r.returncode, r.stdout

    def test_closed(self):
        for rules in ("", self.SSH, self.SSH + "80,443/tcp (Caddy)         ALLOW IN    Anywhere\n22/tcp (v6)                ALLOW IN    Anywhere (v6)\n", "OpenSSH                    LIMIT IN    Anywhere\n",
                      "4002/tcp                   DENY IN     Anywhere\n", "4003:5000/tcp              ALLOW IN    Anywhere\n", "4002                       ALLOW OUT   Anywhere\n"):
            rc, out = self.go(self.HEAD + rules)
            self.assertEqual((rc, "CLOSED" in out), (0, True), rules + out)
        self.assertIn("IBC, connection from an address that is not trusted: reject", out)
        self.assertIn("port 4002 listens now on: nothing, the gateway is off", out)

    def test_a_rule_that_could_let_strangers_in(self):
        for rule in ("4002                       ALLOW IN    Anywhere", "4002/tcp                   LIMIT IN    203.0.113.9", "4000:4100/tcp              ALLOW IN    Anywhere", "22,4002/tcp                ALLOW IN    Anywhere",
                     "22,4000:4100/tcp           ALLOW IN    Anywhere", "4002/tcp (v6)              ALLOW IN    Anywhere (v6)", "Anywhere                   ALLOW IN    203.0.113.9", "Anywhere (v6)              ALLOW IN    Anywhere (v6)",
                     "Anywhere on eth0           ALLOW IN    Anywhere", "MyOwnName                  ALLOW IN    Anywhere", "203.0.113.9 4002/tcp       ALLOW IN    Anywhere"):
            rc, out = self.go(self.HEAD + self.SSH + rule + "\n")
            self.assertEqual((rc, "NOT PROVEN: 1 of them" in out, "CLOSED" in out), (3, True, False), rule + out)

    def test_a_firewall_that_is_missing_off_open_or_unreadable(self):
        self.assertEqual(self.go()[0], 3)
        for status in ("", "Status: inactive\n", self.HEAD.replace("deny (incoming)", "allow (incoming)"), self.HEAD.replace("Status: active", "Status: active?"), self.HEAD.replace("deny (incoming), allow (outgoing)", "allow (outgoing), deny (routed)")):
            rc, out = self.go(status)
            self.assertEqual((rc, "NOT PROVEN" in out), (3, True), status + out)
        exe(self.d / "ufw", "cat %s/answer; exit 1" % self.d)
        (self.d / "answer").write_text(self.HEAD)
        self.assertEqual(self.go()[0], 3)
        for ipv6 in ("IPV6=no\n", "#IPV6=yes\n", ""):
            (self.d / "ufw.default").write_text(ipv6)
            self.assertEqual(self.go(self.HEAD)[0], 3, ipv6)

    def test_where_it_listens_and_what_ibc_answers(self):
        for addresses, want in ((("0.0.0.0:4002",), "every or an outside address"), (("[::]:4002",), "every or an outside address"), (("*:4002",), "every or an outside address"), (("203.0.113.9:4002",), "every or an outside address"),
                                (("127.0.0.1:4002",), "loopback"), (("[::1]:4002", "[::ffff:127.0.0.1]:4002"), "loopback"), (("127.0.0.1:4002", "*:4002"), "every or an outside address,loopback")):
            self.ports(*addresses)
            self.assertIn("port 4002 listens now on: %s\n" % want, self.go(self.HEAD)[1])
        for line, want in (("AcceptIncomingConnectionAction=accept", "accept"), ("AcceptIncomingConnectionAction=Manual", "manual"), ("AcceptIncomingConnectionAction=", "not set"), ("AcceptIncomingConnectionAction=hunter2", "another word"), ("", "not set")):
            (self.d / "config.ini").write_text(line + "\n")
            self.assertIn("not trusted: %s\n" % want, self.go(self.HEAD)[1])
        (self.d / "config.ini").unlink()
        self.assertIn("not trusted: unknown\n", self.go(self.HEAD)[1])

    def test_it_only_reads(self):
        text = (RUN / "paper" / "paper_port_reach.sh").read_text()
        self.assertEqual(re.findall(r'"\$UFW" (.*?) 2>', text), ["status verbose"])
        self.assertNotRegex(text.split("set -uo pipefail")[1], r"systemctl|iptables|\b(rm|mv|cp|install|tee|curl)\b")
        exe(self.d / "bin/ss", "exit 1")
        self.assertEqual(self.go(self.HEAD)[0], 2)
        exe(self.d / "bin/id", "echo 1000")
        self.assertEqual(self.go(self.HEAD)[0], 2)


class GatewayInstallation(unittest.TestCase):
    START = "#!/bin/bash\nTWS_MAJOR_VRSN=1037\nTRADING_MODE=paper\nIBC_INI={d}/ibc/config.paper.ini\nTWS_PATH={tws}\nTWS_SETTINGS_PATH=\nJAVA_PATH=\nTWSPASSWORD=hunter2\nXvfb :99 &\nexec /opt/ibc/scripts/displaybannerandlaunch.sh\n"

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name).resolve()
        self.m = load(RUN / "paper" / "paper_gateway_install_check.py")
        self.xvfb, self.home, self.systemctl = "/usr/bin/Xvfb", self.d / "root", None
        self.unit = dict(LoadState="loaded", NeedDaemonReload="no", User="root", DynamicUser="no", RootDirectory="", RootImage="", Environment="DISPLAY=:99",
                         ExecStart="{ path=%s/ibc/start_ibgateway.sh ; argv[]=%s/ibc/start_ibgateway.sh ; ignore_errors=no ; pid=0 }" % (self.d, self.d))
        for p in ("root/Jts", "ibc/scripts", "log", "java/bin"):
            (self.d / p).mkdir(parents=True)
        self.start("~/Jts")
        (self.d / "ibc/IBC.jar").write_text("x")
        (self.d / "ibc/scripts/ibcstart.sh").write_text("")
        (self.d / "ibc/config.paper.ini").write_text("IbPassword=hunter2\nTradingMode=paper\nOverrideTwsApiPort=4002\n")
        exe(self.d / "java/bin/java", "exit 0")

    def start(self, tws, **kw):
        t = self.START.format(d=self.d, tws=tws)
        for a, b in kw.items():
            t = t.replace({"java": "JAVA_PATH=", "version": "=1037", "launch": "displaybannerandlaunch"}[a], b)
        exe(self.d / "ibc/start_ibgateway.sh", t)

    def program(self, where, options="ibgateway.vmoptions", java="pref_jre.cfg"):
        p = self.d / where
        (p / "jars").mkdir(parents=True)
        (p / ".install4j").mkdir()
        (p / "jars/jts4launch-1037.jar").write_text("x")
        (p / ".install4j/i4jruntime.jar").write_text("x")
        (p / options).write_text("-Xmx768m\n")
        if java:
            (p / ".install4j" / java).write_text("%s/java\n" % self.d)
        return p

    def go(self):
        o = io.StringIO()
        (self.d / "s_out").write_text("".join("%s=%s\n" % kv for kv in self.unit.items()))
        exe(self.d / "sbin/systemctl", self.systemctl or 'echo "$*" > %s/s_args; cat %s/s_out' % (self.d, self.d))
        with mock.patch.dict(os.environ, PATH="%s/sbin:%s" % (self.d, os.environ["PATH"])), mock.patch.object(self.m.os, "geteuid", lambda: 0), redirect_stdout(o):
            rc = self.m.cli(str(self.d / "ibc"), str(self.d / "log"), str(self.home), (str(self.d),), lambda n: self.xvfb)
        for s in SECRETS + (self.d.name,):
            self.assertNotIn(s, o.getvalue())
        return rc, o.getvalue()

    def missing(self, *what):
        rc, out = self.go()
        self.assertEqual((rc, [l[4:] for l in out.splitlines() if l.startswith("  - ")]), (3, list(what)), out)
        return out

    def test_both_places_that_ibc_accepts(self):
        for where, options in (("root/Jts/ibgateway/1037", "ibgateway.vmoptions"), ("root/Jts/1037", "tws.vmoptions")):
            self.setUp()
            self.program(where, options)
            rc, out = self.go()
            self.assertEqual(rc, 0, out)
            self.assertIn("GATEWAY INSTALLATION: READY", out)
            self.assertRegex(out, r"%s +found" % where.split("/", 1)[1])

    def test_the_first_place_wins_and_each_place_has_its_own_options_file(self):
        self.program("root/Jts/1037", "ibgateway.vmoptions")
        self.missing("options file that IBC reads in this place")
        self.program("root/Jts/ibgateway/1037")
        self.assertEqual(self.go()[0], 0)

    def test_not_there_is_searched_elsewhere(self):
        self.assertIn("top folders: none", self.missing("gateway program of that version"))
        self.program("opt/somebodysname/ibgateway/1037")
        out = self.missing("gateway program of that version")
        self.assertIn("/opt/<name>/ibgateway/1037", out)
        self.assertNotIn("somebodysname", out)

    def test_path_forms(self):
        self.program("opt/ibgateway/1037", "tws.vmoptions")
        for form in ("%s/opt/ibgateway" % self.d, "\"%s/opt/ibgateway/\"" % self.d, "${HOME}/../opt/ibgateway", "$HOME/../opt/ibgateway"):
            self.start(form)
            self.assertEqual(self.go()[0], 0, form)
        self.start("")                                                       # IBC's default is ~/Jts
        self.missing("gateway program of that version")
        self.start("$(cat /etc/hunter2)")
        self.missing("program path understood", "gateway program of that version", "gateway settings folder")
        self.start("%s/opt/ibgateway/$(true)" % self.d)
        self.missing("program path understood", "gateway program of that version", "gateway settings folder")

    def incomplete(self, why):
        rc, out = self.go()
        self.assertEqual(rc, 2, out)
        self.assertIn("GATEWAY INSTALLATION: INCOMPLETE: " + why, out)
        self.assertNotIn("INSTALLATION: READY", out)

    def test_a_service_that_cannot_be_read_is_never_ready(self):
        """BLOCKER #44-2: everything is installed, and only systemd's answer is missing or wrong."""
        self.program("root/Jts/ibgateway/1037")
        self.assertEqual(self.go()[0], 0)
        self.assertRegex((self.d / "s_args").read_text(), r"^show ibgateway\.service --property=LoadState .*--property=ExecStart$")
        cat = "cat %s/s_out" % self.d
        for body, why in (("exit 1", "systemctl show failed"), (cat + "; exit 1", "systemctl show failed"), ("exit 0", "systemctl did not report: LoadState"),
                          ("echo hunter2", "systemctl gave an answer"), (cat + "; echo User=root", "systemctl gave an answer"), (cat + "; echo", "systemctl gave an answer")):
            self.systemctl = body
            with self.subTest(body=body):
                self.incomplete(why)
        self.systemctl = None
        for k in ("LoadState", "NeedDaemonReload", "User", "DynamicUser", "RootDirectory", "RootImage", "Environment"):
            v = self.unit.pop(k)
            with self.subTest(left_out=k):
                self.incomplete("systemctl did not report: " + k)
            self.unit[k] = v
        self.unit["LoadState"] = "not-found"                                 # systemctl answers with exit 0 and an empty User=
        self.incomplete("systemd has not loaded the service")
        self.unit["LoadState"] = "loaded"
        with mock.patch.object(self.m.subprocess, "run", side_effect=subprocess.TimeoutExpired("systemctl", 30)):
            self.incomplete("systemctl could not be run")
        with mock.patch.object(self.m.subprocess, "run", side_effect=FileNotFoundError):
            self.incomplete("systemctl could not be run")
        with mock.patch.object(self.m.os, "walk", side_effect=OSError("hunter2")), mock.patch.object(self.m.os.path, "isdir", side_effect=OSError("hunter2")):
            self.assertEqual(self.go()[0], 2)
        self.home = self.d / "nowhere"
        self.incomplete("root's home folder was not found")

    def test_a_service_that_is_not_this_gateway_as_root_is_not_ready(self):
        self.program("root/Jts/ibgateway/1037")
        for k, v, what in (("User", "somebodysname", "the service runs as root"), ("User", "1000", "the service runs as root"), ("DynamicUser", "yes", "the service runs as root"),
                           ("NeedDaemonReload", "yes", "the loaded service is the one on disk"), ("RootDirectory", "/srv/x", "the service sees the normal file system"),
                           ("RootImage", "/x.img", "the service sees the normal file system"), ("ExecStart", "{ path=/bin/true ; argv[]=/bin/true }", "the service runs the start script"),
                           ("ExecStart", "", "the service runs the start script"), ("ExecStart", self.unit["ExecStart"] + "\nExecStart={ path=/bin/true ; }", "the service runs the start script")):
            old = self.unit[k]
            self.unit[k] = v
            with self.subTest(k=k, v=v):
                self.assertNotIn("somebodysname", self.missing(what))
            self.unit[k] = old
        del self.unit["ExecStart"]                                           # systemd leaves out an empty list
        self.missing("the service runs the start script")

    def test_home_is_the_one_the_service_has(self):
        program, nowhere = "gateway program of that version", self.d / "srv"
        self.program("srv/Jts/ibgateway/1037")
        self.start("$HOME/Jts")
        self.missing(program)                                                # root's own folder has none
        self.unit["Environment"] = 'DISPLAY=:99 "HOME=%s" SECRET=hunter2' % nowhere
        self.assertEqual(self.go()[0], 0)
        self.unit["Environment"] = "MYHOME=%s" % nowhere
        self.missing(program)
        self.unit["Environment"] = ""
        self.start("$HOME/Jts", launch="x\nHOME=%s\nibcstart" % nowhere)      # set by the script itself
        self.assertEqual(self.go()[0], 0)
        self.start("$HOME/Jts", launch="x\nHOME=$(hunter2)\nibcstart")
        self.assertEqual(self.go()[0], 3)
        self.program("root/Jts/ibgateway/1037")
        self.start("$HOME/Jts")
        self.assertEqual(self.go()[0], 0)
        self.unit["User"] = ""                                               # then systemd sets no HOME: $HOME is empty, ~ is root's folder
        self.assertEqual(self.go()[0], 3)
        self.start("~/Jts")
        self.assertEqual(self.go()[0], 0)
        self.unit["User"], self.unit["EnvironmentFiles"] = "root", "/etc/x (ignore_errors=no)"
        self.incomplete("the service reads an environment file")

    def test_java(self):
        p = self.program("root/Jts/ibgateway/1037", java=None)
        self.missing("Java that IBC will use")                               # IBC's fallback to PATH does not work
        (p / ".install4j/inst_jre.cfg").write_text("%s/java\n" % self.d)
        self.assertEqual(self.go()[0], 0)
        (p / ".install4j/pref_jre.cfg").write_text("/nonexistent\n")
        self.assertEqual(self.go()[0], 0)
        self.start("~/Jts", java="JAVA_PATH=/nonexistent")
        self.missing("Java that IBC will use")
        self.start("~/Jts", java="JAVA_PATH=%s/java/bin" % self.d)
        self.assertEqual(self.go()[0], 0)
        (self.d / "java/bin/java").chmod(0o644)
        self.missing("Java that IBC will use")

    def test_each_missing_part(self):
        p = self.program("root/Jts/ibgateway/1037")
        ini = self.d / "ibc/config.paper.ini"
        for change, what in ((lambda: (p / "jars/empty.jar").write_text(""), "program files"), (lambda: (p / ".install4j/i4jruntime.jar").unlink(), "installer runtime"),
                             (lambda: (self.d / "ibc/IBC.jar").unlink(), "IBC program"), (lambda: (self.d / "ibc/scripts/ibcstart.sh").unlink(), "IBC start script"),
                             (lambda: ini.write_text("TradingMode=live\n"), "settings file says paper"), (lambda: ini.write_text("TradingMode=paper\nOverrideTwsApiPort=4001\n"), "API port 4002 or the paper default"),
                             (lambda: ini.unlink(), "settings file named by the start script"), (lambda: (self.d / "log").rmdir(), "log folder"),
                             (lambda: setattr(self, "xvfb", None), "virtual display program"), (lambda: (self.d / "ibc/start_ibgateway.sh").chmod(0o644), "start script, executable"),
                             (lambda: self.start("~/Jts", launch="something"), "the script starts the gateway through IBC")):
            self.setUp()
            p, ini = self.program("root/Jts/ibgateway/1037"), self.d / "ibc/config.paper.ini"
            change()
            with self.subTest(what=what):
                self.missing(what)

    def test_a_missing_start_script_is_not_ready(self):
        (self.d / "ibc/start_ibgateway.sh").unlink()
        self.assertEqual(self.go()[0], 3)


# ─── C1: automatic updates ──────────────────────────────────────────────────
class UpdateExclusion(unittest.TestCase):
    PROGRAM = """our $opt_c = '/etc/needrestart/needrestart.conf';
\t\tmy $restart = !$nrconf{defno};
\t\tforeach my $re (keys %{$nrconf{override_rc}}) {
"""
    SAME = "$nrconf{override_rc}{qr(^(?:ibgateway|algo-paper-loop|algo-paper-monitor)\\.service$)} = %d;\n"
    MAIN = """$nrconf{verbosity} = 1;
#$nrconf{restart} = 'i';
$nrconf{override_rc} = { qr(^dbus) => 0, qr(^gdm) => 0, qr(^systemd-logind) => 0, };
if(-d q(DROP)) { foreach my $fn (sort <DROP/*.conf>) { eval do { local(@ARGV, $/) = $fn; <>}; die "Error parsing $fn: $@" if($@); } }
"""

    def setUp(self):
        if not shutil.which("perl"):
            self.skipTest("perl is needed, as on the VPS")
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "conf.d").mkdir()
        (self.d / "main.conf").write_text(self.MAIN.replace("DROP", str(self.d / "conf.d")))
        (self.d / "needrestart").write_text(self.PROGRAM)
        self.sh = (RUN / "paper" / "gateway_update_exclusion.sh").read_text().replace("PROGRAM=/usr/sbin/needrestart", "PROGRAM=%s/needrestart" % self.d).replace("MAIN=/etc/needrestart/needrestart.conf", "MAIN=%s/main.conf" % self.d) \
            .replace("DROP=/etc/needrestart/conf.d", "DROP=%s/conf.d" % self.d).replace("install -o root -g root -m 0644", "install -m 0644")
        exe(self.d / "bin/id", "echo 0")
        self.file = self.d / "conf.d/90-algo-trader.conf"

    def go(self, mode, sh=None, ref=REF):
        (self.d / "x.sh").write_text(sh or self.sh)
        r = subprocess.run(["bash", str(self.d / "x.sh"), mode], capture_output=True, text=True,
                           env=dict(os.environ, PATH="%s/bin:%s" % (self.d, os.environ["PATH"]), C1_APPROVAL_REF=ref))
        return r.returncode, r.stdout

    def test_apply_changes_three_services_only_and_remove_undoes_it(self):
        self.assertEqual(self.go("check")[0], 1)
        rc, out = self.go("apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)
        rc, out = self.go("check")
        self.assertEqual(rc, 0)
        self.assertEqual(sorted(l.strip() for l in out.splitlines() if l.startswith("  ")),
                         ["algo-paper-loop.service: keep", "algo-paper-monitor.service: keep", "algo-trader-dashboard.service: restart",
                          "algo-trader.service: restart", "ibgateway.service: keep", "ssh.service: restart"])
        self.assertIn("ALREADY IN PLACE", self.go("apply")[1])
        self.assertEqual(self.go("remove")[0], 0)
        self.assertEqual((self.go("check")[0], list((self.d / "conf.d").iterdir())), (1, []))
        self.assertIn("NOT THERE", self.go("remove")[1])

    def test_a_wrong_or_broken_rule_is_never_put_in_place(self):
        for line in ("$nrconf{override_rc}{qr(^ibgateway)} = 0;", "$nrconf{override_rc}{qr(.*)} = 0;", "$nrconf{override_rc}{qr(ibgateway", "$nrconf{override_rc} = {};",
                     "$nrconf{override_rc}{qr(^(?:ibgateway|algo-paper-loop|algo-paper-monitor)\\.service$)} = 1;", "$nrconf{defno} = 1;"):
            sh = re.sub(r"^LINE=.*$", lambda m: "LINE='%s'" % line, self.sh, flags=re.M)
            rc, out = self.go("apply", sh)
            self.assertEqual((rc, self.file.exists()), (2, False), (line, out))
            self.assertIn("Nothing was changed", out)

    def files(self):
        return {p.name: p.read_text() for p in (self.d / "conf.d").iterdir()}

    def test_no_invisible_character_separates_the_fields(self):
        """A reader, a browser or an editor must see exactly what is compared (review of 30 December)."""
        for f in ("gateway_update_exclusion.sh", "paper_p2_gateway.sh"):
            self.assertNotRegex((RUN / "paper" / f).read_text(), r"[^\x20-\x7e\n]", f)

    def test_the_answers_come_from_perls_real_output(self):
        """No text in this test is made up: the script's own functions read what its own Perl program prints from real files."""
        functions = self.sh[:self.sh.index("NOW=$(load")]
        ask = 'X=$(load "$DROP"); excluded "$X"; echo "excluded=$?"; conflict "$X"; echo "conflict=$?"; config "$X" | grep -c "^service"; config "$X" | grep -c "^rule"; grep "^service.ibg" <<< "$X"'
        (self.d / "conf.d/90.conf").write_text(self.SAME % 0)
        for extra, want in (("", "excluded=0 conflict=1 0 4 service\tibgateway.service\tkeep"),
                            ("$nrconf{override_rc}{qr(^ibgateway)} = 1;\n", "excluded=1 conflict=0 0 5 service\tibgateway.service\tCONFLICT: rules disagree, the result is random"),
                            ("$nrconf{override_rc} = {};\n", "excluded=1 conflict=1 0 0 service\tibgateway.service\trestart")):
            (self.d / "conf.d/95.conf").write_text(extra)
            self.assertEqual(" ".join(self.go("x", functions + ask)[1].splitlines()), want)

    def test_every_competing_rule_is_refused_wherever_it_stands(self):
        """BLOCKER #44-1: the complete configuration, in needrestart's own order, with the new file in its real position."""
        rule = "$nrconf{override_rc}{qr(%s)} = 1;\n"
        for text in (rule % r"^ibgateway\.service$", rule % "^ibgateway", rule % ".", rule % r"^algo-paper-loop\.service$", rule % "monitor", self.SAME % 1,
                     "$nrconf{override_rc}{$_} = 1 for keys %{$nrconf{override_rc}};\n" + rule % "^algo-paper"):
            for name in ("10-a.conf", "89-z.conf", "90-algo-trader.confx.conf", "99-existing.conf"):
                with self.subTest(text=text, name=name):
                    f = self.d / "conf.d" / name
                    f.write_text(text)
                    before = self.files()
                    rc, out = self.go("apply")
                    self.assertEqual((rc, self.files()), (2, before), out)
                    self.assertEqual(self.go("check")[0], 1)
                    f.unlink()

    def test_check_sees_a_rule_that_is_added_after_the_exclusion(self):
        self.assertEqual(self.go("apply")[0], 0)
        f = self.d / "conf.d/99-later.conf"
        for text, random in (("$nrconf{override_rc}{qr(^ibgateway)} = 1;\n", True), ("$nrconf{override_rc}{qr(^algo-paper-monitor)} = 1;\n", True),
                             (self.SAME % 1, False), ("$nrconf{override_rc} = {};\n", False)):
            f.write_text(text)
            rc, out = self.go("check")
            self.assertEqual(rc, 1, (text, out))
            self.assertEqual("rules disagree" in out, random, out)
            self.assertEqual(self.go("apply")[0], 2)
        f.unlink()
        self.assertEqual(self.go("check")[0], 0)

    def test_a_later_file_that_replaces_all_rules_is_refused_before_anything_is_written(self):
        (self.d / "conf.d/99-x.conf").write_text("$nrconf{override_rc} = { qr(^dbus) => 0 };\n")
        rc, out = self.go("apply")
        self.assertEqual((rc, self.file.exists()), (2, False), out)
        self.assertIn("more or less than this one rule", out)
        (self.d / "conf.d/99-x.conf").rename(self.d / "conf.d/10-x.conf")         # before ours it does no harm
        self.assertEqual((self.go("apply")[0], self.go("check")[0]), (0, 0))

    def test_agreeing_rules_and_a_general_default_are_kept(self):
        (self.d / "conf.d/50-x.conf").write_text("$nrconf{override_rc}{qr(^ibgateway)} = 0;\n$nrconf{defno} = 1;\n")
        self.assertEqual(self.go("check")[0], 1)                                 # a default is not an exclusion of this service
        before = self.files()
        self.assertEqual((self.go("apply")[0], self.go("check")[0], self.go("remove")[0]), (0, 0, 0))
        self.assertEqual(self.files(), before)

    def test_unreadable_or_doubtful_files_are_refused(self):
        c = self.d / "conf.d"
        for make in (lambda: (c / "50-x.conf").symlink_to("/nonexistent"), lambda: (c / "50-x.conf").mkdir(), lambda: os.mkfifo(c / "50-x.conf"),
                     lambda: (c / "50-x.conf").write_text("die 1;\n"), lambda: (c / "50-x.conf").write_text("warn 1;\n"),
                     lambda: (c / "50-x.conf").write_text("$nrconf{override_rc} = [];\n"), lambda: (c / "50-x.conf").write_text("$undeclared = 1;\n"),
                     lambda: (self.d / "main.conf").write_text("$nrconf{restart} = 'a';\n"),                       # conf.d is not loaded at all
                     lambda: (self.d / "main.conf").write_text(self.MAIN.replace("DROP", str(c)).replace("if(-d", "#if(-d")),
                     lambda: (self.d / "main.conf").unlink(), lambda: (self.d / "needrestart").unlink(),
                     lambda: (self.d / "needrestart").write_text(self.PROGRAM.replace("(keys", "(sort keys"))):
            self.setUp()
            c = self.d / "conf.d"
            make()
            for mode in ("check", "apply", "remove"):
                rc, out = self.go(mode)
                self.assertEqual((rc, self.file.exists()), (2, False), out)
                self.assertIn("REFUSED", out)

    def test_a_copy_that_behaves_differently_is_refused(self):
        m = self.d / "main.conf"
        m.write_text(m.read_text() + "$nrconf{note} = '%s/conf.d/x';\n" % self.d)          # depends on where the folder is
        rc, out = self.go("apply")
        self.assertEqual((rc, self.file.exists()), (2, False), out)
        self.assertIn("a copy of the present configuration does not behave like the original", out)

    def test_an_interruption_or_a_failed_result_takes_the_file_out_again(self):
        a = 'AFTER=$(load "$DROP") && [ "$AFTER" = "$NEW" ]'
        self.assertIn(a, self.sh)
        for fault, why in (("kill -TERM $$; ", "interrupted"), ("echo x >> $FILE; ", "not as tested"), ("echo '# other text, same rules' >> $FILE; ", "not as tested"),
                           ("echo '$nrconf{override_rc}{qr(^ssh)} = 0;' >> $FILE; ", "not as tested")):
            rc, out = self.go("apply", self.sh.replace(a, fault + a))
            self.assertEqual((rc, self.files()), (2, {}), out)
            self.assertIn(why + "; the file was taken out again", out)
        broken = "echo 'broken {' > $DROP/50-now.conf; "                          # somebody breaks the folder at that moment
        rc, out = self.go("apply", self.sh.replace(a, broken + a))
        self.assertEqual((rc, self.file.exists()), (3, False), out)
        self.assertIn("STATE UNKNOWN", out)

    def test_remove_proves_that_only_its_rule_went(self):
        self.assertEqual(self.go("apply")[0], 0)
        a = 'rm -f -- "$FILE"\n  AFTER='
        self.assertIn(a, self.sh)
        sh = self.sh.replace(a, 'rm -f -- "$FILE"; echo \'$nrconf{defno} = 1;\' > $DROP/50-now.conf\n  AFTER=')
        rc, out = self.go("remove", sh)
        self.assertEqual(rc, 3, out)

    def test_no_temporary_file_stays_behind(self):
        t = self.d / "tmp"
        t.mkdir()
        with mock.patch.dict(os.environ, TMPDIR=str(t)):
            self.go("apply")
            (self.d / "conf.d/99.conf").write_text(self.SAME % 1)
            self.file.unlink()
            self.go("apply")
        self.assertEqual(list(t.iterdir()), [])

    def test_the_real_program_decides_as_this_script_says(self):
        """needrestart's own lines, if it is installed here: its order is random, so it is asked many times."""
        real = Path("/usr/sbin/needrestart")
        if not real.exists() or self.PROGRAM.splitlines()[2].strip() not in real.read_text():
            self.skipTest("needrestart is not installed here")
        t = real.read_text()
        i = t.index("my $restart = !$nrconf{defno};")
        rule = t[i:t.index("# ...but complain", i)]

        def ask():
            code = "our %nrconf = (override_rc => {}, defno => 0); my $self_unit = ''; my $rc; my $LOGPREF = ''; open my $h, '<', $ARGV[0]; my $c = do { local $/; <$h> }; " \
                   "@ARGV = (); $c =~ s/verbosity\\} = 1/verbosity} = 0/; eval $c; die $@ if $@; $rc = 'ibgateway.service'; " + rule + " print $restart ? 1 : 0;"
            return {subprocess.run(["perl", "-e", code, str(self.d / "main.conf")], capture_output=True, text=True).stdout for _ in range(40)}
        self.assertEqual(ask(), {"1"})
        self.assertEqual(self.go("apply")[0], 0)
        self.assertEqual(ask(), {"0"})
        (self.d / "conf.d/99-b.conf").write_text("$nrconf{override_rc}{qr(^ibgateway\\.service$)} = 1;\n")
        self.assertEqual(ask(), {"0", "1"})                                      # random: this is why every rule must agree
        self.assertEqual(self.go("check")[0], 1)

    def test_the_gateway_alone_is_not_enough(self):
        (self.d / "conf.d/10.conf").write_text("$nrconf{override_rc}{qr(^ibgateway)} = 0;\n")
        self.assertEqual(self.go("check")[0], 1)
        self.assertEqual((self.go("apply")[0], self.go("check")[0]), (0, 0))

    def test_other_files_are_respected(self):
        self.file.write_text("# somebody else's\n")
        for mode in ("apply", "remove"):
            rc, out = self.go(mode)
            self.assertEqual((rc, self.file.read_text()), (2, "# somebody else's\n"), out)

    def test_a_broken_present_configuration_is_refused(self):
        (self.d / "conf.d/10.conf").write_text("syntax error {\n")
        for mode in ("check", "apply"):
            self.assertEqual(self.go(mode)[0], 2)
        self.assertFalse(self.file.exists())

    def test_approval_and_root(self):
        for mode in ("apply", "remove"):
            self.assertEqual(self.go(mode, ref="")[0], 2)
        self.assertFalse(self.file.exists())
        exe(self.d / "bin/id", "echo 1000")
        self.assertEqual(self.go("apply")[0], 2)

    def test_it_touches_no_service_and_no_update_setting(self):
        code = "\n".join(l for l in self.sh.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotRegex(code, r"systemctl|apt-get|unattended-upgrades (?:stop|disable)|nrconf\{restart\}")


class Capture(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        (self.d / "c.sh").write_text(CAPTURE.replace("STORE=/root/algo-trader-evidence", "STORE=%s/ev" % self.d))
        exe(self.d / "bin/id", "echo 0")

    def go(self, *a):
        r = subprocess.run(["bash", str(self.d / "c.sh"), *a], capture_output=True, text=True, env=dict(os.environ, PATH="%s/bin:%s" % (self.d, os.environ["PATH"])))
        return r.returncode, r.stdout, r.stderr

    def test_complete_restricted_and_exit_code_kept(self):
        rc, out, err = self.go("a_name", "bash", "-c", "seq 1 9000; echo hunter2 >&2; exit 3")
        self.assertEqual((rc, err), (3, ""))
        self.assertNotIn("hunter2", out)
        self.assertLess(len(out), 16000)
        f = next((self.d / "ev").iterdir())
        self.assertEqual((f / "output.txt").read_text().split(), [str(i) for i in range(1, 9001)])
        self.assertEqual(((f / "exit_code").read_text(), (f / "errors.txt").read_text()), ("3\n", "hunter2\n"))
        self.assertEqual({p.stat().st_mode & 0o777 for p in f.iterdir()} | {f.stat().st_mode & 0o777}, {0o600, 0o700})
        self.assertIn("exit=3 lines=9000", out)
        parts = re.findall(r"sed -n '(\d+),(\d+)p'", out)                       # the parts cover every line once
        self.assertEqual([int(a) for a, _ in parts], list(range(1, 9001, 120)))
        self.assertGreaterEqual(int(parts[-1][1]), 9000)
        self.assertEqual(subprocess.run(["sha256sum", "-c", "--status", "SHA256SUMS"], cwd=f).returncode, 0)

    def test_short_output_is_shown_in_full(self):
        rc, out, _ = self.go("x", "echo", "hello")
        self.assertEqual((rc, out.splitlines()[0]), (0, "hello"))

    def test_bad_use_runs_nothing(self):
        for a in ((), ("../x", "touch", str(self.d / "ran")), ("A b", "touch", str(self.d / "ran")), ("x",)):
            self.assertEqual(self.go(*a)[0], 70)
        self.assertFalse((self.d / "ran").exists())


if __name__ == "__main__":
    unittest.main()

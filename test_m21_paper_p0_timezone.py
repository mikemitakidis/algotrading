"""test_m21_paper_p0_timezone.py: the read-only gateway time-zone evidence script (acceptance test A1, phase P0).

docs/runbooks/paper/paper_p0_timezone.py is run against a fake root directory and fake systemctl/timedatectl
answers. Offline: this shows how the script behaves for given files, not what the real VPS holds.

Covered: agreement; each missing, unreadable, unrecognised and conflicting source; no gateway or two gateways; a
process that exits during the inspection; nothing secret or unlisted is ever printed; nothing is written, connected to
or attached to.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

SCRIPT = Path(__file__).resolve().parent / "docs" / "runbooks" / "paper" / "paper_p0_timezone.py"
_spec = importlib.util.spec_from_file_location("paper_p0_timezone", SCRIPT)
TZ = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(TZ)

SECRETS = ("hunter2secret", "myibuser", "DU7654321", "topsecretdir", "SECRET_TOKEN_VALUE", "203.0.113.9")
START = """#!/bin/bash
# TZ=Asia/Tokyo in a comment is not a setting
# java -Duser.timezone=Asia/Tokyo
export TWS_MAJOR_VRSN=1030
TWS_PATH=${HOME}/Jts
TWS_SETTINGS_PATH=
IBC_INI=/opt/ibc/config.paper.ini
export IBC_PW=hunter2secret
exec /opt/ibc/scripts/ibcstart.sh "$TWS_MAJOR_VRSN" --gateway --user=myibuser --pw=hunter2secret
"""


class Fake:
    """A VPS root with one running gateway; every source says the same zone."""

    def __init__(self, tc, zone="Etc/UTC"):
        self.dir = tempfile.TemporaryDirectory()
        tc.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.zone = zone
        self.td = "Timezone=%s\nNTPSynchronized=yes\n" % zone
        self.mgr = ""
        self.unit = {"LoadState": "loaded", "ActiveState": "active", "Environment": "DISPLAY=:99",
                     "ExecStart": "{ path=/opt/ibc/start_ibgateway.sh ; argv[]=/opt/ibc/start_ibgateway.sh ; }",
                     "User": "root"}
        self.commands = []
        self.write("etc/timezone", zone + "\n")
        os.symlink("/usr/share/zoneinfo/" + zone, self.root / "etc/localtime")
        self.write("opt/ibc/start_ibgateway.sh", START)
        self.write("opt/ibc/scripts/ibcstart.sh", "echo start\n")
        self.write("opt/ibc/config.paper.ini", "IbLoginId=myibuser\nIbPassword=hunter2secret\nTradingMode=paper\n")
        self.jts("root/Jts", zone)
        self.write("root/Jts/ibgateway/1030/ibgateway.vmoptions", "-Xmx768m\n#-Duser.timezone=Asia/Tokyo\n")
        self.write("var/log/ibgateway/ibgateway.log", "login myibuser DU7654321 from 203.0.113.9\n")
        self.process(1, ["/sbin/init"])
        self.process(50, ["bash", "/opt/ibc/scripts/ibcstart.sh", "--user=myibuser", "--pw=hunter2secret"])
        self.gateway(700)

    def write(self, rel, text):
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def jts(self, d, zone):
        self.write(d + "/jts.ini", "[Logon]\nUserNameToDirectory=myibuser,topsecretdir\n%sLocale=en\n"
                   % ("TimeZone=%s\n" % zone if zone is not None else ""))

    def process(self, pid, argv, env=()):
        d = self.root / "proc" / str(pid)
        d.mkdir(parents=True)
        (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
        (d / "environ").write_bytes(b"".join(e.encode() + b"\0" for e in env))
        return d

    def gateway(self, pid, opts=(), env=(), settings="/root/Jts"):
        return self.process(pid, ["/opt/java/bin/java", "-cp", "/opt/ibc/IBC.jar", *opts,
                                  "-DjtsConfigDir=" + settings, "ibcalpha.ibc.IbcGateway", "/opt/ibc/config.paper.ini",
                                  "myibuser", "hunter2secret"],
                            ["IBC_PW=hunter2secret", "API_TOKEN=SECRET_TOKEN_VALUE", *env])

    def run(self, argv):
        self.commands.append(argv)
        if argv[0] == "timedatectl":
            return self.td
        if argv[:3] == ["systemctl", "show", TZ.UNIT]:
            return None if self.unit is None else "".join("%s=%s\n" % kv for kv in self.unit.items())
        return self.mgr

    def main(self):
        lines = []
        inv = TZ.Inventory(root=str(self.root), run=self.run, out=lines.append)
        rc = inv.main()
        return rc, "\n".join(lines), inv


class _Base(unittest.TestCase):
    def setUp(self):
        self.f = Fake(self)

    def go(self, rc, *needles):
        got, text, inv = self.f.main()
        self.assertEqual(got, rc, text)
        for n in needles:
            self.assertIn(n, text)
        for s in SECRETS:
            self.assertNotIn(s, text)
        self.assertEqual(rc == 0, not inv.att)
        return text


class Agreement(_Base):
    def test_all_sources_agree(self):
        t = self.go(0, "P0 TIME ZONE: consistent, Etc/UTC", "in use: /root/Jts/jts.ini TimeZone",
                    "covers the UTC day in US trading hours on 26", "confirmed only against the real gateway API")
        self.assertNotIn("Tokyo", t)                         # commented-out settings are ignored

    def test_same_rules_under_another_name(self):
        self.f.jts("root/Jts", "UTC")
        self.go(0, "consistent")

    def test_consistent_but_unusable_zone_is_attention(self):
        self.f = Fake(self, "America/New_York")
        t = self.go(3, "every source found names America/New_York", "paper entries are blocked on 26")
        self.assertNotIn("AMBIGUOUS", t)


class Ambiguity(_Base):
    def test_login_zone_differs_from_host(self):
        self.f.jts("root/Jts", "America/New_York")
        self.go(3, "AMBIGUOUS", "gateway settings = America/New_York", "host = Etc/UTC")

    def test_process_settings(self):
        for kw in ({"opts": ["-Duser.timezone=Europe/Athens"]}, {"env": ["TZ=Europe/Athens"]}, {"env": ["TZ=:Europe/Athens"]},
                   {"env": ["JAVA_TOOL_OPTIONS=-Xmx1g -Duser.timezone=Europe/Athens"]}):
            with self.subTest(kw=kw):
                shutil.rmtree(self.f.root / "proc/700")
                self.f.gateway(700, **kw)
                self.go(3, "AMBIGUOUS", "running process = Europe/Athens")

    def test_start_configuration(self):
        cases = {
            "unit": lambda: self.f.unit.update(Environment='DISPLAY=:99 "TZ=Europe/Athens" API_TOKEN=SECRET_TOKEN_VALUE'),
            "environment file": lambda: (self.f.unit.update(EnvironmentFiles="/etc/gw.env (ignore_errors=no)"),
                                         self.f.write("etc/gw.env", "PW=hunter2secret\nTZ=Europe/Athens\n")),
            "manager": lambda: setattr(self.f, "mgr", "LANG=C TZ=Europe/Athens\n"),
            "start script": lambda: self.f.write("opt/ibc/start_ibgateway.sh", START + "export TZ=Europe/Athens\n"),
            "called script": lambda: self.f.write("opt/ibc/scripts/ibcstart.sh", "java -Duser.timezone=Europe/Athens x\n"),
            "vmoptions": lambda: self.f.write("root/Jts/ibgateway/1030/ibgateway.vmoptions", "-Duser.timezone=Europe/Athens\n"),
            "ibc ini": lambda: self.f.write("opt/ibc/config.paper.ini", "IbPassword=hunter2secret\nTimeZone=Europe/Athens\n"),
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                self.f = Fake(self)
                change()
                self.go(3, "AMBIGUOUS", "start configuration = Europe/Athens")

    def test_host_files_disagree(self):
        self.f.write("etc/timezone", "Europe/Berlin\n")
        self.go(3, "conflict inside one source (host)")

    def test_other_copy_and_log(self):
        self.f.jts("opt/ibgateway/old", "Asia/Tokyo")
        self.go(3, "AMBIGUOUS", "other jts.ini copy = Asia/Tokyo")
        self.f = Fake(self)
        self.f.write("var/log/ibgateway/ibgateway.log", "myibuser: Time zone: Asia/Tokyo\n")
        self.go(3, "AMBIGUOUS", "gateway log = Asia/Tokyo")

    def test_running_gateway_uses_another_settings_directory(self):
        shutil.rmtree(self.f.root / "proc/700")
        self.f.gateway(700, settings="/srv/topsecretdir")
        self.f.jts("srv/topsecretdir", "Asia/Tokyo")
        self.go(3, "  - the running gateway uses another settings directory", "in use: /<dir>/<dir>/jts.ini TimeZone", "gateway settings = Asia/Tokyo")

    def test_ibc_ibdir_wins_over_the_start_script(self):
        shutil.rmtree(self.f.root / "proc/700")
        self.f.write("opt/ibc/config.paper.ini", "IbDir=/home/ibgateway\n")
        self.f.jts("home/ibgateway", "Asia/Tokyo")
        self.go(3, "sets IbDir", "in use: /home/ibgateway/jts.ini TimeZone")


class Missing(_Base):
    def test_no_running_gateway(self):
        shutil.rmtree(self.f.root / "proc/700")
        self.f.unit["ActiveState"] = "inactive"
        self.go(3, "zone in actual use is NOT established", "every source found names Etc/UTC")

    def test_two_gateways(self):
        self.f.gateway(701)
        self.go(3, "more than one gateway process")

    def test_jts_without_time_zone_or_absent(self):
        self.f.jts("root/Jts", None)
        self.go(3, "has no TimeZone")
        self.f.jts("root/Jts", "")
        self.go(3, "has no TimeZone")
        (self.f.root / "root/Jts/jts.ini").unlink()
        self.go(3, "no readable jts.ini")

    def test_host_and_unit_answers(self):
        self.f.td = None
        self.go(3, "timedatectl gave no time zone")
        self.f.td = "Timezone=Etc/UTC\nNTPSynchronized=no\n"
        self.go(3, "clock is not confirmed")
        self.f = Fake(self)
        self.f.unit = None
        self.go(3, "gateway unit is not loaded")
        self.f = Fake(self)
        (self.f.root / "etc/localtime").unlink()
        self.go(3, "/etc/localtime is not a readable link")

    def test_start_script_ini_and_environment_file(self):
        (self.f.root / "opt/ibc/config.paper.ini").unlink()
        self.go(3, "IBC config named by the start script is absent")
        (self.f.root / "opt/ibc/start_ibgateway.sh").unlink()
        self.go(3, "start script is absent")
        self.f = Fake(self)
        self.f.unit["EnvironmentFiles"] = "/etc/absent.env (ignore_errors=yes)"
        self.go(3, "EnvironmentFile of the gateway unit is absent")

    def test_unresolvable_settings_path(self):
        self.f.write("opt/ibc/start_ibgateway.sh", START.replace("${HOME}/Jts", "$(hunter2secret)/Jts"))
        self.go(3, "could not be resolved")

    def test_unrecognised_values_are_flagged_and_not_printed(self):
        for v in ("hunter2secret", "EST5EDT,M3.2.0", "localtime", "../../etc/shadow"):
            self.f.jts("root/Jts", v)
            t = self.go(3, "<unrecognised>", "not an IANA time-zone name")
            self.assertNotIn(v, t.replace("/etc/localtime", ""))

    def test_unreadable_is_attention_not_absence(self):
        for rel in ("/root/Jts/jts.ini", "/opt/ibc/start_ibgateway.sh", "/etc/timezone", "/proc/700/cmdline",
                    "/proc/700/environ", "/var/log/ibgateway/ibgateway.log", "ibgateway.vmoptions"):
            def opener(path, *a, **k):
                if str(path).endswith(rel):
                    raise PermissionError(13, "denied")
                return open(path, *a, **k)
            with self.subTest(rel=rel), mock.patch.object(TZ, "open", opener, create=True):
                self.go(3, "PermissionError")
                if rel.startswith("/proc"):
                    self.go(3, "  - a process could not be inspected (PermissionError), so a running gateway cannot be")

    def test_process_list_unreadable(self):
        shutil.rmtree(self.f.root / "proc")
        self.go(3, "process list could not be read")

    def test_process_that_exits_is_skipped(self):
        d = self.f.gateway(800)

        def opener(path, *a, **k):
            if str(path) == str(d / "environ"):
                shutil.rmtree(d)
                raise ProcessLookupError(3, "gone")
            return open(path, *a, **k)
        with mock.patch.object(TZ, "open", opener, create=True):
            self.go(0, "gateway processes found: 1")


class Rules(unittest.TestCase):
    def test_day_coverage(self):
        d = date(2026, 12, 28)
        self.assertEqual(TZ.uncovered_trading_days("Etc/UTC", d)[0], 0)
        self.assertEqual(TZ.uncovered_trading_days("Europe/London", d)[0], 0)
        bad, n = TZ.uncovered_trading_days("America/New_York", d)
        self.assertEqual(bad, n)
        bad, n = TZ.uncovered_trading_days("Asia/Tokyo", d)      # the day changes at 15:00 UTC, mid-session
        self.assertEqual(bad, n)
        self.assertEqual(TZ.uncovered_trading_days("Europe/Athens", d)[0], 0)

    def test_same_rules(self):
        self.assertTrue(TZ.same_rules("US/Eastern", "America/New_York"))
        self.assertFalse(TZ.same_rules("Europe/London", "Etc/UTC"))       # equal in winter only


class ReadOnly(unittest.TestCase):
    TREE = ast.parse(SCRIPT.read_text())

    def test_only_two_read_only_commands(self):
        f = Fake(self)
        f.main()
        self.assertEqual({tuple(c[:2]) for c in f.commands}, {("systemctl", "show"), ("timedatectl", "show")})
        runs = [n for n in ast.walk(self.TREE) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and getattr(n.func.value, "id", "") == "subprocess"]
        self.assertEqual([n.func.attr for n in runs], ["run"])
        self.assertFalse([k for k in runs[0].keywords if k.arg == "shell"])

    def test_nothing_is_written_or_connected(self):
        opens = [n for n in ast.walk(self.TREE) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open"]
        self.assertTrue(opens)
        self.assertEqual({n.args[1].value for n in opens}, {"rb"})
        imported = {a.name.split(".")[0] for n in ast.walk(self.TREE) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module.split(".")[0] for n in ast.walk(self.TREE) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(imported, {"os", "re", "shlex", "subprocess", "sys", "datetime", "zoneinfo"})
        used = {n.attr for n in ast.walk(self.TREE) if isinstance(n, ast.Attribute)
                and getattr(n.value, "id", "") == "os"}
        self.assertEqual(used, {"path", "fstat", "readlink", "listdir", "scandir", "stat", "geteuid"})

    def test_the_root_is_unchanged(self):
        f = Fake(self)

        def snap():
            return sorted((str(p), p.lstat().st_mtime_ns, p.lstat().st_size) for p in f.root.rglob("*"))
        before = snap()
        f.main()
        self.assertEqual(snap(), before)


if __name__ == "__main__":
    unittest.main()

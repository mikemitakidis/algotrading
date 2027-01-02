"""test_m21_release_script.py: docs/runbooks/a2/release.sh on an invented server. EVIDENCE CLASS: OFFLINE. Real git, real bash, real signatures; systemd, ports and web answers are stand-ins."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

REPO = Path(__file__).resolve().parent
A2 = REPO / "docs" / "runbooks" / "a2"
KNOWN = "  015d2cea927b9b4db3ee65604e0b4ebb58211e61|963bb893c81c2482a08d78a11b1aafe98f542b51) ;;"


def exe(p, body):
    p.write_text("#!/bin/bash\n" + body + "\n")
    p.chmod(0o755)


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        for who in ("operator", "somebody"):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(Path(cls.tmp.name) / who)], check=True, stdin=subprocess.DEVNULL)

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = self.d = Path(t.name)
        for p in ("here", "bin", "s", "hub"):
            (d / p).mkdir()
        self.git(d / "hub", "init", "-q", "-b", "main")
        self.put("hub", {"a.py": "1", "gone.py": "x", "dashboard/app.py": "old", "requirements.txt": "x==1", ".gitignore": "data/\n.env\nlogs/\nvenv/\n"})
        self.old = self.commit("old")
        self.git(d, "clone", "-q", str(d / "hub"), str(d / "app"))
        self.put("hub", {"a.py": "2", "dashboard/app.py": "new", "infra/x.timer": "t"})
        (d / "hub/gone.py").unlink()
        self.new = self.commit("new")
        for p in ("app/data", "app/logs", "app/venv/bin"):
            (d / p).mkdir(parents=True)
        (d / "app/.env").write_text("SECRET=hunter2\n")
        (d / "app/logs/dashboard.systemd.err").write_text("Traceback of long ago\n")
        os.symlink("/usr/bin/python3", d / "app/venv/bin/python3")
        with sqlite3.connect(d / "app/data/signals.db") as c:
            c.execute("CREATE TABLE t (x)")
            c.execute("INSERT INTO t VALUES (7)")
        # the files next to the script
        s = (A2 / "release.sh").read_text()
        for a, b in (("APP=/opt/algo-trader", "APP=%s/app" % d), ("STORE=/var/lib/algo-trader/releases", "STORE=%s/store" % d), ("TESTS=/var/tmp", "TESTS=%s" % d), ("USED=/root/algo-trader-evidence/approvals_used", "USED=%s/used" % d), ("sleep 2; done", "sleep 0.01; done")):
            self.assertEqual(s.count(a), 1, a)
            s = s.replace(a, b)
        (d / "here/release.sh").write_text(s)
        o = (REPO / "docs/runbooks/paper/operator_approval.py").read_text()
        o, n = re.subn(r'^OPERATOR_KEY = "[^"]*"', 'OPERATOR_KEY = "%s"' % (Path(self.tmp.name) / "operator.pub").read_text().strip(), o, flags=re.M)
        self.assertEqual(n, 1)
        (d / "here/operator_approval.py").write_text(o)
        self.assertEqual((A2 / "a2_containment.sh").read_text().count("\n" + KNOWN + "\n"), 1)        # the line that the script exchanges
        (d / "here/a2_containment.sh").write_text('case "${1:-}" in\n%s\n  *) echo usage; exit 2;;\nesac\necho "contained at ${1:0:7}"; echo c >> %s/s/contained; [ "$(git -C %s/app rev-parse HEAD)" = "$1" ] && [ ! -e %s/s/loose ] && ! { [ -e %s/s/loose_later ] && [ "$(wc -l < %s/s/contained)" -gt 1 ]; }\n' % (KNOWN, d, d, d, d, d))
        self.write_release()
        # the server
        exe(d / "bin/id", '[ "$1" = -u ] && echo ${FAKE_UID:-0}')
        exe(d / "bin/chown", "exit 0")
        exe(d / "bin/df", "echo h; echo x x x ${FREE:-99999999} x")
        exe(d / "bin/unshare", 'pwd > %s/s/tests_in; git rev-parse HEAD >> %s/s/tests_in; [ -e %s/s/on_tests ] && . %s/s/on_tests; echo "ISOLATED_RUN modules=157 failed=${FAILED:-0} no_tests=1 "; exit ${FAILED:-0}' % (d, d, d, d))
        exe(d / "bin/ss", "echo 'LISTEN 0 5 127.0.0.1:8080 0.0.0.0:* users:((\"python3\",pid='$(cat %s/s/pid)',fd=3))'" % d)
        exe(d / "bin/curl", 'case "$*" in *gateway/health*) printf ${GUARD:-401};; *) printf ${WEB:-200};; esac')
        (d / "s/pid").write_text("100")
        exe(d / "bin/systemctl", '''S=%s/s; echo "$*" >> $S/calls
case "$*" in
  "is-active algo-trader-dashboard.service") cat $S/dashboard 2>/dev/null || echo active;;
  "is-active "*) [ "$2" = "${RUNNING:-}" ] && echo active || echo inactive;;
  "is-enabled "*) echo disabled;;
  "show -p MainPID --value algo-trader-dashboard.service") cat $S/pid;;
  "restart algo-trader-dashboard.service") echo 101 > $S/pid; [ -n "${ERR:-}" ] && echo "$ERR" >> %s/app/logs/dashboard.systemd.err; [ -n "${DEAD:-}" ] && echo failed > $S/dashboard; true;;
  *) exit 1;;
esac''' % (d, d))

    def git(self, where, *a):
        e = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null")
        return subprocess.run(["git", *a], cwd=where, check=True, capture_output=True, text=True, env=e).stdout.strip()

    def put(self, where, files):
        for n, t in files.items():
            (self.d / where / n).parent.mkdir(parents=True, exist_ok=True)
            (self.d / where / n).write_text(t)

    def commit(self, m, where="hub"):
        self.git(self.d / where, "add", "-A")
        self.git(self.d / where, "commit", "-q", "-m", m)
        return self.git(self.d / where, "rev-parse", "HEAD")

    def write_release(self, **kw):
        listed = subprocess.run(["git", "diff", "--name-status", "--no-renames", self.old, self.new], cwd=self.d / "hub", capture_output=True, check=True).stdout
        v = dict(dict([("from", self.old), ("to", self.new), ("tree", self.git(self.d / "hub", "rev-parse", self.new + "^{tree}")), ("modules", "157"), ("changed", hashlib.sha256(listed).hexdigest())]), **kw)
        (self.d / "here/release.txt").write_text("".join("%s=%s\n" % x for x in v.items()))

    def run_(self, *args, **env):
        e = dict(os.environ, PATH="%s/bin:%s" % (self.d, os.environ["PATH"]), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", RELEASE_APPROVAL=str(self.d / "approval.txt"), **env)
        r = subprocess.run(["bash", str(self.d / "here/release.sh"), *args], capture_output=True, text=True, env=e, timeout=120)
        self.assertNotIn("hunter2", r.stdout + r.stderr)
        return r.returncode, r.stdout + r.stderr

    def sign(self, mode="deploy", who="operator", number="2027-01-11-a", ago=5, last=60):
        at = lambda m: (datetime.now(timezone.utc) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")      # noqa: E731
        rc, text = self.run_("text", mode, number, at(-ago), at(last))
        self.assertEqual(rc, 0, text)
        (self.d / "approval.txt").write_text(text)
        (self.d / "approval.txt.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(Path(self.tmp.name) / who), "-n", "algo-trader-approval", str(self.d / "approval.txt")], check=True, stdin=subprocess.DEVNULL, capture_output=True)

    def head(self):
        return self.git(self.d / "app", "rev-parse", "HEAD")

    def untouched(self, rc, out, why, code=2):
        self.assertEqual((rc, self.head(), "STOPPED BEFORE THE CODE CHANGED" in out or "Nothing was changed" in out), (code, self.old, True), out)
        self.assertIn(why, out)
        self.assertNotIn("restart", (self.d / "s/calls").read_text() if (self.d / "s/calls").exists() else "")
        self.assertFalse((self.d / "store/lock").exists())
        self.assertFalse((self.d / "used").exists())                                              # an early stop does not use the signature up

    # ── the good way ──
    def test_deploy_and_back(self):
        self.sign()
        rc, out = self.run_("deploy")
        self.assertEqual((rc, self.head()), (0, self.new), out)
        self.assertIn("RELEASE DEPLOY DONE", out)
        self.assertEqual(((self.d / "app/dashboard/app.py").read_text(), (self.d / "app/gone.py").exists(), (self.d / "app/.env").read_text()), ("new", False, "SECRET=hunter2\n"))
        where, commit = (self.d / "s/tests_in").read_text().split()
        self.assertEqual(commit, self.new)
        self.assertFalse(Path(where).exists())
        copies = list((self.d / "store").glob("*_deploy.*/signals.db"))
        self.assertEqual(oct(copies[0].parent.stat().st_mode & 0o777), "0o700")
        self.assertEqual(len(copies), 1)
        with sqlite3.connect(copies[0]) as c:
            self.assertEqual(c.execute("SELECT x FROM t").fetchall(), [(7,)])
        self.assertEqual([x for x in (self.d / "s/calls").read_text().splitlines() if not x.startswith(("is-", "show "))], ["restart algo-trader-dashboard.service"])
        self.assertIn("used already", self.run_("deploy")[1] + self.again())
        # and back, with a signature of its own
        self.assertEqual(self.run_("rollback")[0], 2)
        self.sign("rollback", number="2027-01-11-b")
        (self.d / "s/pid").write_text("100")
        rc, out = self.run_("rollback")
        self.assertEqual((rc, self.head()), (0, self.old), out)
        self.assertEqual(((self.d / "app/dashboard/app.py").read_text(), (self.d / "app/gone.py").exists(), (self.d / "app/infra").exists()), ("old", True, False))

    def again(self):
        self.git(self.d / "app", "checkout", "-q", "--detach", self.old)
        (self.d / "s/pid").write_text("100")
        out = self.run_("deploy")[1]
        self.assertEqual(self.head(), self.old)
        self.git(self.d / "app", "checkout", "-q", "--detach", self.new)
        return out

    # ── the signature ──
    def test_without_the_operators_signature_for_exactly_this(self):
        self.untouched(*self.run_("deploy"), "the approval or its signature is missing")
        self.sign(who="somebody")
        self.untouched(*self.run_("deploy"), "the signature is not the operator's")
        self.sign("rollback")
        self.untouched(*self.run_("deploy"), "the approval is for something else")
        self.sign(ago=90, last=-30)
        self.untouched(*self.run_("deploy"), "the approval is not valid now")
        for name in ("release.sh", "a2_containment.sh", "operator_approval.py"):
            self.sign()
            p = self.d / "here" / name
            good = p.read_text()
            p.write_text(good + "\n")
            self.untouched(*self.run_("deploy"), "the approval is for something else")
            p.write_text(good)

    def test_the_text_says_what_is_signed(self):
        self.sign()
        t = (self.d / "approval.txt").read_text()
        self.assertIn("step: release_deploy\n", t)
        self.assertIn("sha256-release-txt: %s\n" % hashlib.sha256((self.d / "here/release.txt").read_bytes()).hexdigest(), t)
        for args in (("text",), ("text", "deploy"), ("text", "other", "a", "b", "c"), ("text", "deploy", "a b", "x", "y"), (), ("go",)):
            self.assertEqual(self.run_(*args)[0], 2, args)

    # ── what the release must be ──
    def test_one_file_more_or_less_stops(self):
        self.sign()
        self.write_release(changed="0" * 64)
        self.untouched(*self.run_("deploy"), "the list of changed files is not the reviewed one")
        self.write_release(tree="0" * 40)
        self.untouched(*self.run_("deploy"), "another content than reviewed")

    def test_release_txt(self):
        good = (self.d / "here/release.txt").read_text()
        for bad in ("", good + "more=1\n", good.replace("modules=157", "modules=all"), good.replace("from=", "from=\n"), good + "modules=157\n", good.replace(self.old, self.new), good.replace("tree=", "Tree=")):
            (self.d / "here/release.txt").write_text(bad)
            rc, out = self.run_("deploy")
            self.assertEqual((rc, self.head()), (2, self.old), bad + out)
            self.assertIn("not in the expected form" if "from=%s\nto=%s" % (self.new, self.new) not in bad else "to itself", out)
        (self.d / "here/release.txt").unlink()
        self.assertEqual(self.run_("deploy")[0], 2)

    def test_not_on_main_or_not_on_top(self):
        self.git(self.d / "hub", "branch", "side", self.new)
        self.git(self.d / "hub", "reset", "-q", "--hard", self.old)
        self.untouched(*self.run_("deploy"), "not on GitHub's main")

    def test_other_packages(self):
        self.put("hub", {"requirements.txt": "x==2"})
        self.new = self.commit("packages")
        self.write_release()
        self.untouched(*self.run_("deploy"), "other packages")

    # ── what the server must be ──
    def test_the_server_is_not_as_expected(self):
        self.sign()
        for env, why in ((dict(FAKE_UID="1000"), "run as root"), (dict(RUNNING="algo-paper-loop.timer"), "a service of the bot is running"), (dict(RUNNING="algo-trader.service"), "a service of the bot is running"),
                         (dict(FREE="1000"), "not enough free disk"), (dict(FAILED="2"), "the tests did not pass")):
            self.untouched(*self.run_("deploy", **env), why)
        (self.d / "s/dashboard").write_text("failed")
        self.untouched(*self.run_("deploy"), "the dashboard is not active")
        (self.d / "s/dashboard").unlink()
        (self.d / "s/loose").touch()
        self.untouched(*self.run_("deploy"), "the containment check did not pass")
        (self.d / "s/loose").unlink()
        (self.d / "app/a.py").write_text("by hand")
        self.untouched(*self.run_("deploy"), "without local changes")
        self.git(self.d / "app", "checkout", "-q", "--", "a.py")
        self.put("app", {"infra/x.timer": "ours"})
        self.untouched(*self.run_("deploy"), "files of our own")
        (self.d / "app/infra/x.timer").unlink()
        self.git(self.d / "app", "checkout", "-q", "-b", "other")
        self.untouched(*self.run_("deploy"), "on another branch")

    def test_a_wrong_number_of_tests_is_no_pass(self):
        self.sign()
        self.write_release(modules="156")
        self.untouched(*self.run_("deploy"), "the tests did not pass")

    def test_something_changes_during_the_tests(self):
        for body, why in (("touch %s/s/loose" % self.d, "changed during the tests"), ("echo x >> %s/app/.env" % self.d, "changed meanwhile"), ("echo x > %s/app/a.py" % self.d, "changed meanwhile"), ("echo failed > %s/s/dashboard" % self.d, "changed meanwhile")):
            self.setUp()
            self.sign()
            (self.d / "s/on_tests").write_text(body.replace(body.split("/s/")[0].split("/app/")[0].split(" ")[-1], str(self.d)) + "\n")
            self.untouched(*self.run_("deploy"), why)

    def test_only_one_at_a_time(self):
        self.sign()
        (self.d / "store/lock").mkdir(parents=True)
        rc, out = self.run_("deploy")
        self.assertEqual((rc, self.head(), "holds the lock" in out, (self.d / "store/lock").exists()), (2, self.old, True, True))

    def test_another_containment_check(self):
        p = self.d / "here/a2_containment.sh"
        for text in (p.read_text().replace(KNOWN, KNOWN + " "), p.read_text().replace(KNOWN, KNOWN + "\n" + KNOWN)):
            p.write_text(text)
            self.untouched(*self.run_("deploy"), "not the one this script knows")

    # ── after the change ──
    def test_trouble_after_the_change_is_said_and_not_hidden(self):
        for env, why in ((dict(DEAD="1"), "did not come back"), (dict(WEB="500"), "did not come back"), (dict(ERR="Traceback (most recent call last)"), "reports an error"), (dict(GUARD="200"), "answered without one")):
            self.setUp()
            self.sign()
            rc, out = self.run_("deploy", **env)
            self.assertEqual((rc, self.head(), "NOT COMPLETE" in out, "DONE" in out), (3, self.new, True, False), out)
            self.assertIn(why, out)

    def test_it_never_does_more_than_it_says(self):
        code = "\n".join(l for l in (A2 / "release.sh").read_text().split("set -uo pipefail", 1)[1].splitlines() if not l.strip().startswith("#"))
        self.assertEqual(re.findall(r"systemctl (?!show|is-active|is-enabled)(\S+) (\S+)", code), [("restart", "$DU")])
        self.assertNotRegex(code, r"\bpip\b|deploy\.sh|sync\.sh|rollback\.sh|kill_switch|git (reset|push|stash|clean)|--force|\.env\b(?! > |\)\")")


if __name__ == "__main__":
    unittest.main()

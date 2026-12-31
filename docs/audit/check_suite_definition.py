"""Checks the inactive workflow file, offline: python3 check_suite_definition.py [file]

Two parts: what the definition must say, and the real text of its two deciding steps, run here with a made-up answer of GitHub.
"""
import json, os, stat, subprocess, sys, tempfile, unittest
from pathlib import Path

import yaml

FILE = Path(sys.argv.pop(1) if len(sys.argv) > 1 and sys.argv[1].endswith((".yml", ".example")) else Path(__file__).with_name("independent-suite.yml.example"))
KNOWN, THIS = 52831356388, 52900000000


class Definition(unittest.TestCase):
    def setUp(self):
        self.d = yaml.safe_load(FILE.read_text())
        self.on, self.jobs = self.d[True], self.d["jobs"]                  # YAML reads the word "on" as true

    def step(self, job, tools=None, **env):
        """The step as it stands in the file."""
        s = [x for x in self.jobs[job]["steps"] if "run" in x][0]
        with tempfile.TemporaryDirectory() as t:
            for name, text in (tools or {}).items():
                p = Path(t) / name
                p.write_text(text)
                p.chmod(p.stat().st_mode | stat.S_IEXEC)
            plain = {k: str(v) for k, v in s["env"].items() if "${{" not in str(v)}
            missing = [k for k, v in s["env"].items() if "${{" in str(v) and k not in env]
            self.assertEqual(missing, [])
            return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", s["run"]], capture_output=True, text=True, env=dict(plain, PATH=t + ":/usr/bin:/bin", RUNNER_TEMP=t, **{k: str(v) for k, v in env.items()}))

    def test_only_opening_the_pull_request_starts_it(self):
        self.assertEqual(self.on, {"pull_request": {"types": ["opened"], "branches": ["main"], "paths": [".github/workflows/independent-suite.yml"]}})

    def test_no_run_cancels_another(self):
        c = self.d["concurrency"]
        self.assertIs(c["cancel-in-progress"], False)
        self.assertIn("${{ github.run_id }}", c["group"])
        self.assertNotIn("cancel-in-progress: true", FILE.read_text())
        self.assertFalse([j for j in self.jobs.values() if "concurrency" in j])

    def test_nothing_runs_before_or_without_the_gate(self):
        self.assertEqual(set(self.jobs), {"gate", "suite", "verdict"})
        self.assertEqual((self.jobs["suite"]["needs"], "if" in self.jobs["suite"], "if" in self.jobs["gate"]), ("gate", False, False))
        self.assertEqual((self.jobs["verdict"]["needs"], self.jobs["verdict"]["if"]), (["gate", "suite"], "always()"))
        self.assertIs(self.jobs["suite"]["strategy"]["fail-fast"], False)

    def test_it_can_only_read(self):
        self.assertEqual((self.d["permissions"], self.jobs["gate"]["permissions"]), ({"contents": "read"}, {"actions": "read"}))
        self.assertNotIn("secrets.", FILE.read_text())
        self.assertFalse([1 for j in self.jobs.values() for s in j["steps"] if s.get("continue-on-error")])

    def test_no_setting_of_the_bot_is_passed(self):
        names = {k for j in self.jobs.values() for e in (j.get("env", {}), *(s.get("env", {}) for s in j["steps"])) for k in e}
        self.assertEqual(names, {"OMP_NUM_THREADS", "WANT", "MODULES", "GH_TOKEN", "KNOWN_RUNS", "WHAT", "FROM", "RUNS", "GATE", "SUITE"})

    def test_every_head_is_a_full_commit(self):
        heads = self.jobs["suite"]["strategy"]["matrix"]["head"]
        self.assertEqual((len(heads), len({h["name"] for h in heads}), len({h["sha"] for h in heads})), (18, 18, 18))
        for h in heads:
            self.assertRegex(h["sha"], r"\A[0-9a-f]{40}\Z")
            self.assertTrue(type(h["modules"]) is int and h["modules"] >= 130)

    def gate(self, ids=(KNOWN, THIS), total=None, attempt=1, what="pull_request/opened", source="mikemitakidis/algotrading/ci/independent-suite", answer=None, curl_exit=0):
        text = answer if answer is not None else json.dumps(dict(total_count=len(ids) if total is None else total, workflow_runs=[dict(id=i) for i in ids]))
        r = self.step("gate", {"curl": "#!/bin/bash\ncat <<'X'\n%s\nX\nexit %d\n" % (text, curl_exit)}, GITHUB_RUN_ATTEMPT=attempt, GITHUB_RUN_ID=THIS, GH_TOKEN="t", WHAT=what, FROM=source, RUNS="u")
        return r.returncode == 0, r.stdout

    def test_the_first_run_after_the_known_ones_may_start(self):
        self.assertEqual(self.gate(), (True, "first run after the known ones\n"))
        self.assertTrue(self.gate(ids=(THIS, KNOWN))[0])

    def test_a_second_run_is_refused(self):
        """Another push or another pull request: a new run, and its run_attempt is 1 again."""
        ok, out = self.gate(ids=(KNOWN, 52899999999, THIS), attempt=1)
        self.assertEqual((ok, "other runs than the known ones" in out), (False, True))

    def test_everything_else_is_refused(self):
        for kw in (dict(attempt=2), dict(what="pull_request/synchronize"), dict(what="pull_request/reopened"), dict(what="push/"), dict(source="somebody/algotrading/ci/independent-suite"), dict(source="mikemitakidis/algotrading/other"),
                   dict(ids=(THIS,)), dict(ids=(KNOWN,)), dict(ids=()), dict(total=3), dict(answer=""), dict(answer="{}"), dict(answer="not json"), dict(curl_exit=22)):
            self.assertFalse(self.gate(**kw)[0], kw)

    def test_only_success_of_everything_is_a_pass(self):
        for g in ("success", "failure", "cancelled", "skipped", ""):
            for s in ("success", "failure", "cancelled", "skipped", ""):
                self.assertEqual(self.step("verdict", GATE=g, SUITE=s).returncode == 0, g == s == "success", (g, s))


if __name__ == "__main__":
    unittest.main()

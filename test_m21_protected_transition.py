"""test_m21_protected_transition.py: the one change of protected files before paper trading, prepared as a whole (January 2027).

Until now four patches waited, each tested on its own copy. Applied together they would have turned 14 test modules red: guards that do not
know the change, tests that apply the same patch again, and tests that had never seen the other patches. Here the whole step is made in a
clone that is thrown away: the patches, the record for the guards (docs/research/protected_transition/guards.patch.txt), and then the
guards themselves.

**No production file is changed.** EVIDENCE CLASS: OFFLINE. No broker, no network.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()
import _protected_transition as T  # noqa: E402

REPO = Path(__file__).resolve().parent
GUARDS = REPO / "docs/research/protected_transition/guards.patch.txt"
PLACE = "@TRANSITION_COMMIT@"
THE_GUARDS = ("test_m15_3_a_2_totp.TestProtectedFilesUntouched", "test_m15_3_a_dashboard_auth.TestProtectedFilesUntouched", "test_m15_3_b_manual_reset.TestProtectedFilesUntouched",
              "test_m15_3_c_audit_export.TestProtectedFilesUntouched", "test_m15_5_ibkr_exposure.TestProtectedFilesUntouched", "test_m16_historical_data.TestProtectedFilesUntouched",
              "test_m17_backtesting.G10_Hygiene", "test_m18_ml.G10_Hygiene", "test_m21_c5b_protected_baselines", "test_m14_e_engine.TestGateOrdering.test_gate_count_matches_plan",
              "test_m21_a50_protected_proposals", "test_m14_short_exposure", "test_m21_c5a_test_isolation.TestStaticIsolationGuards", "test_m21_protected_transition.TheRecord")


class TheRecord(unittest.TestCase):
    def test_the_files_are_before_or_after_and_nothing_else(self):
        """All thirteen, also the five that no other guard holds."""
        self.assertIn(T.state(), ("before", "after"), {rel: T.now(rel) for rel in T.FILES})

    def test_the_recorded_contents_are_the_patches(self):
        """If a patch changes, this fails until the record has been made again: python3 _protected_transition.py."""
        self.assertEqual({rel: T.blob(d) for rel, d in T.built().items()}, {rel: new for rel, (_, new) in T.FILES.items()})
        named = sorted({m for p in T.PATCHES for m in re.findall(r"^\+\+\+ b/(\S+)", (REPO / p).read_text(), re.M)})
        self.assertEqual(named, sorted(T.FILES))

    def test_every_patch_in_the_repository_is_in_the_list(self):
        waiting = {str(p.relative_to(REPO)) for d in ("a50_protected_changes", "m14_short_exposure") for p in (REPO / "docs/research" / d).glob("*.patch.txt")}
        self.assertEqual(waiting, set(T.PATCHES))

    def test_a_part_of_the_change_is_neither(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in T.FILES:
                (Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
                if T.before(rel) is not None:
                    (Path(tmp) / rel).write_bytes(T.before(rel))
            self.assertEqual(T.state(Path(tmp)), "before")
            for rel, data in T.built().items():
                self.assertNotEqual(T.state(Path(tmp)), "after")
                (Path(tmp) / rel).write_bytes(data)
            self.assertEqual(T.state(Path(tmp)), "after")
            (Path(tmp) / "dashboard/app.py").write_bytes(T.built()["dashboard/app.py"] + b"\n")
            self.assertEqual(T.state(Path(tmp)), "mixed")


@unittest.skipUnless(T.state() == "before", "the change has been made: the guards themselves hold it now")
class TheWholeStep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        top = Path(tempfile.mkdtemp(prefix="transition_step_"))
        cls.addClassCleanup(shutil.rmtree, top, True)
        cls.root = top / "clone"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(REPO), str(cls.root)], check=True, capture_output=True, timeout=120)
        cls.git("checkout", "-q", "--detach", subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, check=True, capture_output=True, text=True).stdout.strip())
        here = subprocess.run(["git", "ls-files", "-m", "-o", "--exclude-standard"], cwd=REPO, check=True, capture_output=True, text=True).stdout.split()
        for f in here:                                                                            # as they are here, also before they are committed
            (cls.root / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO / f, cls.root / f)
        if here:
            cls.commit("not yet committed")
        for p in T.PATCHES:
            cls.git("apply", str(REPO / p))
        cls.made = cls.commit("the patches")
        (top / "guards.patch").write_text(GUARDS.read_text().replace(PLACE, cls.made))
        cls.git("apply", str(top / "guards.patch"))
        cls.commit("the record for the guards")

    @classmethod
    def git(cls, *args):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args], cwd=cls.root, capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise AssertionError("git %s: %s" % (args, r.stderr))
        return r.stdout.strip()

    @classmethod
    def commit(cls, text):
        cls.git("add", "-A")
        cls.git("commit", "-q", "-m", text)
        return cls.git("rev-parse", "HEAD")

    def run_guards(self, *names):
        r = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", *(names or THE_GUARDS)], cwd=self.root, capture_output=True, text=True, timeout=600, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return r.returncode, r.stderr

    def test_all_guards_hold_afterwards(self):
        rc, out = self.run_guards()
        self.assertEqual(rc, 0, out[-6000:])
        self.assertGreater(int(re.search(r"^Ran (\d+) tests", out, re.M)[1]), 35)
        skipped = int((re.search(r"skipped=(\d+)", out.splitlines()[-1]) or [0, 0])[1])
        self.assertLessEqual(skipped, 0 if shutil.which("node") else 5)                          # five tests run the page itself, which needs node

    def test_exactly_thirteen_program_files_change(self):
        changed = self.git("diff", "--name-only", "HEAD~2", "HEAD~1").splitlines()
        self.assertEqual(sorted(set(changed) & set(T.FILES)), sorted(T.FILES))
        self.assertEqual([f for f in changed if f not in T.FILES and not Path(f).name.startswith(("test_", "_"))], [])
        record = self.git("diff", "--name-only", "HEAD~1", "HEAD").splitlines()
        self.assertEqual(sorted(record), sorted(["_protected_baselines.py", "test_m14_e_engine.py", "test_m15_3_b_manual_reset.py", "test_m17_backtesting.py", "test_m18_ml.py", "test_m21_c5b_protected_baselines.py"]))

    def test_one_more_line_in_any_of_the_files_is_refused(self):
        for rel in T.FILES:
            f = self.root / rel
            good = f.read_bytes()
            try:
                f.write_bytes(good + b"# one more line\n")
                rc, out = self.run_guards("test_m21_protected_transition.TheRecord.test_the_files_are_before_or_after_and_nothing_else")
                self.assertTrue(rc != 0 and "mixed" in out, rel)
                if rel in ("bot/risk_authority/engine.py", "bot/risk_authority/ibkr_paper_reader.py", "tools/ingest_exposure_state.py"):
                    self.assertNotEqual(self.run_guards("test_m15_3_b_manual_reset.TestProtectedFilesUntouched")[0], 0, rel)
            finally:
                f.write_bytes(good)

    def test_without_the_record_the_guards_refuse_the_change(self):
        """The guards really look: with the record of before, the same files are refused."""
        new = {f: (self.root / f).read_bytes() for f in ("_protected_baselines.py",)}
        try:
            shutil.copy(REPO / "_protected_baselines.py", self.root / "_protected_baselines.py")
            for name in THE_GUARDS[:6]:
                self.assertNotEqual(self.run_guards(name)[0], 0, name)
        finally:
            for f, data in new.items():
                (self.root / f).write_bytes(data)

    def test_the_commit_has_to_be_filled_in(self):
        self.assertEqual(GUARDS.read_text().count(PLACE), 11)
        self.assertNotIn(PLACE, (self.root / "_protected_baselines.py").read_text())
        self.assertEqual((self.root / "_protected_baselines.py").read_text().count(self.made), 11)


if __name__ == "__main__":
    unittest.main()

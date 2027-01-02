"""test_m23_d02_drift.py: drift and decay alarms with a known rate of false alarms (M23 D02, B23).

EVIDENCE CLASS: OFFLINE, INVENTED DATA. No market data, no broker, no network. Nothing here says that a strategy works.
"""
from __future__ import annotations

import ast
import copy
import dataclasses
import json
import math
import unittest
from pathlib import Path

import numpy as np

import _test_isolation  # noqa: E402
_test_isolation.install()

from research.drift import detectors as D  # noqa: E402
from research.drift import watch as W  # noqa: E402

REPO = Path(__file__).resolve().parent
RESULT = D.Stream("net result", D.BELOW, 0.0, -2.0, 3.0)
COST = D.Stream("cost", D.ABOVE, 0.1, 0.0, 1.0)
CALIBRATION = D.Stream("outcome minus probability", D.BOTH, 0.0, -1.0, 1.0)
ALL = (RESULT, COST, CALIBRATION)


class TheArithmetic(unittest.TestCase):
    def test_one_stream_by_hand(self):
        d = D.Detector(RESULT)
        want = [0.0] * len(D.STAKES)
        for x in (1.5, -1.0, -2.0, None, 3.0, 0.0):
            got = d.step(x)
            if x is not None:
                want = [(s + 1) * (1 + f * (0.0 - x) / 3.0) for s, f in zip(want, D.STAKES)]
            self.assertAlmostEqual(got, sum(want) / len(want), places=12)
        self.assertEqual(d.steps, 5)
        d.start()
        self.assertEqual((d.value, d.steps), (0.0, 0))

    def test_the_fast_version_is_the_same(self):
        rng = np.random.default_rng(3)
        for s in ALL:
            x = rng.uniform(s.low, s.high, (20, 60))
            when = D.first_alarm(s, x, 40.0)
            for row, w in zip(x, when):
                d, got = D.Detector(s), 0
                for t, v in enumerate(row):
                    if d.step(float(v)) >= 40.0 and not got:
                        got = t + 1
                self.assertEqual(got, w)
        self.assertTrue((when > 0).any() and (D.first_alarm(RESULT, np.full((2, 5), 1.0), 40.0) == 0).all())

    def test_no_factor_can_grow_on_average_while_the_claim_is_true(self):
        """The heart of the promise, exactly: a factor is a straight line in the value, so the two ends of the range decide for every distribution."""
        for s in ALL:
            for d, m in D._sides(s):
                for f in D.STAKES:
                    factor = lambda x: 1 + f * d * (x - s.reference) / m                                  # noqa: E731
                    p = (s.reference - s.low) / (s.high - s.low)                                          # two values only, average exactly the reference
                    self.assertAlmostEqual((1 - p) * factor(s.low) + p * factor(s.high), 1.0, places=12)
                    self.assertAlmostEqual(min(factor(s.low), factor(s.high)), 1 - f, places=12)          # the whole stake, and never zero or below
                    self.assertTrue(d * (factor(s.high) - factor(s.low)) > 0)                             # grows only towards "worse"

    def test_a_good_phase_is_not_saved_up(self):
        d = D.Detector(RESULT)
        for _ in range(500):
            d.step(1.0)
        self.assertLess(d.value, 60)
        n = 0
        while d.step(-1.0) < 1000:
            n += 1
        fresh, k = D.Detector(RESULT), 0
        while fresh.step(-1.0) < 1000:
            k += 1
        self.assertLessEqual(n, k)                                                                       # an old good phase does not hide a new bad one

    def test_a_proposal_that_stays_open_for_years_stays_a_number(self):
        d = D.Detector(COST)
        for _ in range(3000):
            d.step(1.0)
        self.assertEqual(d.value, D.TOP)
        self.assertEqual(D.first_alarm(COST, np.ones((1, 3000)), 2 * D.TOP)[0], 0)

    def test_values(self):
        self.assertIsNone(D.day_value(RESULT, []))
        self.assertEqual(D.day_value(RESULT, [5.0, -9.0]), 0.5)                                          # cut at 3 and -2
        for bad in (float("nan"), float("inf"), None, "1", True):
            self.assertRaises(ValueError, D.day_value, RESULT, [1.0, bad])
        for x in (-2.1, 3.1, float("nan"), True, "1"):
            self.assertRaises(ValueError, D.Detector(RESULT).step, x)
        for args in (("x", "sideways", 0.0, -1.0, 1.0), ("x", D.BELOW, 1.0, -1.0, 1.0), ("x", D.BELOW, -1.0, -1.0, 1.0), ("x", D.BELOW, float("nan"), -1.0, 1.0), ("x", D.BELOW, 0.0, -1.0, float("inf")), ("x", D.BELOW, True, -1.0, 3.0)):
            self.assertRaises(ValueError, D.Stream, *args)


class ThePromise(unittest.TestCase):
    """Simulated, with fixed seeds. L = 60 days, so that whole lives of a detector fit into a test."""
    L, N, DAYS = 60, 4000, 1500

    def first(self, *pairs):
        """The first alarm of several streams together, each at K * L. Histories without an alarm count with their full length, which makes the average smaller."""
        w = np.stack([D.first_alarm(s, x, self.L * len(pairs)) for s, x in pairs])
        return np.where(w > 0, w, self.DAYS + 1).min(0)

    def nothing_wrong(self, seed):
        rng = np.random.default_rng(seed)
        win = rng.random((self.N, self.DAYS)) < 0.4
        cost = np.where(rng.random((self.N, self.DAYS)) < 0.1, 1.0, 0.0)
        p = rng.random((self.N, self.DAYS))
        return rng, np.where(win, 1.5, -1.0), cost, (rng.random((self.N, self.DAYS)) < p) - p

    def test_the_first_false_alarm_is_late_enough_on_average(self):
        _, r, c, k = self.nothing_wrong(1)
        for s, x in ((RESULT, r), (COST, c), (CALIBRATION, k)):
            self.assertGreaterEqual(self.first((s, x)).mean(), self.L, s.name)
        self.assertGreaterEqual(self.first((RESULT, r), (COST, c), (CALIBRATION, k)).mean(), self.L)       # all together
        twin = dataclasses.replace(RESULT, name="twin")
        self.assertGreaterEqual(self.first((RESULT, r), (twin, r), (COST, c)).mean(), self.L)              # two that are the same
        self.assertGreaterEqual(self.first((RESULT, r), (twin, -r[:, ::-1] + 0.0)).mean(), self.L)

    def test_restless_markets_are_no_false_alarm(self):
        rng, r, _, _ = self.nothing_wrong(2)
        calm = np.repeat(rng.random((self.N, self.DAYS // 50)) < 0.5, 50, axis=1)
        self.assertGreaterEqual(self.first((RESULT, np.where(calm, 0.2, 1.0) * r)).mean(), self.L)        # the size of the results jumps every 50 days, the average stays

    def test_better_than_the_reference_is_quieter(self):
        rng = np.random.default_rng(4)
        better = np.where(rng.random((self.N, self.DAYS)) < 0.5, 1.5, -1.0)
        self.assertGreater(self.first((RESULT, better)).mean(), 1.5 * self.L)

    def test_an_ordinary_test_every_day_would_not_keep_it(self):
        """Why not simply 5 percent: the same quiet histories, a one-sided test of the average at 5 percent, looked at every day."""
        _, r, _, _ = self.nothing_wrong(5)
        n = np.arange(1, self.DAYS + 1)
        z = r.cumsum(1) / (np.sqrt(1.5) * np.sqrt(n))
        self.assertGreater((z[:, 19:250] < -1.645).any(1).mean(), 0.25)

    def test_a_change_is_found_and_a_large_one_sooner(self):
        rng, late = np.random.default_rng(6), []
        for average in (-0.2, -0.5):
            x = np.where(rng.random((500, 1500)) < (average + 1) / 2.5, 1.5, -1.0)
            late.append(np.median(D.first_alarm(RESULT, x, 3750.0)))
        self.assertTrue(200 < late[0] < 360 and 60 < late[1] < 100, late)
        for s, x in ((COST, np.where(rng.random((200, 800)) < 0.3, 1.0, 0.0)), (CALIBRATION, (rng.random((200, 800)) < 0.35) - 0.5), (CALIBRATION, (rng.random((200, 800)) < 0.65) - 0.5)):
            self.assertTrue((D.first_alarm(s, x, 3750.0) > 0).all(), s.name)


class TheInputs(unittest.TestCase):
    def series(self, rng, n, move=0.0):
        """Two inputs that remember the day before (0.7) and move together."""
        common, e = rng.normal(size=(n + 50, 1)), rng.normal(size=(n + 50, 2))
        x = np.zeros((n + 50, 2))
        for t in range(1, n + 50):
            x[t] = 0.7 * x[t - 1] + common[t] + e[t]
        return x[50:] + move

    def test_a_hint_is_rare_without_a_change_and_comes_with_one(self):
        rng, wrong, right = np.random.default_rng(7), 0, 0
        for k in range(40):
            ref = self.series(rng, 1000)
            level = D.hint_level(ref, window=40, horizon=120, chance=0.05, block=40, repeats=200, seed=k)
            wrong += D.shift(D.scores(ref, self.series(rng, 120)), 40).max() >= level
            right += D.shift(D.scores(ref, self.series(rng, 120, 4.0)), 40).max() >= level
        self.assertLessEqual(wrong, 8)
        self.assertGreaterEqual(right, 38)

    def test_without_the_blocks_it_would_cry_wolf(self):
        rng = np.random.default_rng(8)
        ref = self.series(rng, 1000)
        a, b = (D.hint_level(ref, window=40, horizon=120, chance=0.05, block=k, repeats=200, seed=1) for k in (1, 40))
        self.assertLess(a, 0.8 * b)

    def test_places(self):
        self.assertEqual(D.scores(np.array([[1.0], [2.0], [2.0], [3.0]]), np.array([[0.0], [2.0], [9.0]])).ravel().tolist(), [0.0, 0.5, 1.0])
        self.assertEqual(D.shift(np.array([[1.0], [1.0], [0.0], [0.0]]), 2).ravel().tolist(), [0.5, 0.0, 0.5])
        good = np.zeros((10, 2))
        for ref, x in ((good, np.zeros((3, 1))), (np.where(np.eye(10, 2) > 0, np.nan, 0), good), (good, np.full((3, 2), np.inf)), (good[:, 0], good)):
            self.assertRaises(ValueError, D.scores, ref, x)
        for change in (dict(chance=0), dict(chance=1), dict(window=0), dict(window=99), dict(block=0), dict(block=3), dict(repeats=0)):
            self.assertRaises(ValueError, D.hint_level, good, **dict(dict(window=2, horizon=5, chance=0.1, block=2, repeats=5, seed=1), **change))


PLAN = W.Plan("strategy A, version 1", (("result", RESULT), ("calibration", CALIBRATION), ("cost", COST)), false_alarm_days=100, retrain_results=30)
DAYS = ["2027-%02d-%02d" % (m, d) for m in range(1, 13) for d in range(1, 29)]
GOOD = {"net result": [1.0], "outcome minus probability": [0.0], "cost": [0.1]}


class TheWatch(unittest.TestCase):
    def run_(self, n, change=lambda k, day: None, decisions=(), plan=PLAN, before=None):
        rec = {}
        for k, day in enumerate(DAYS[:n]):
            rec[day] = dict(GOOD)
            new = change(k, day)
            if new is not None:
                rec[day].update(new)
        return W.watch(plan, DAYS[:n], rec, decisions, before)

    bad = staticmethod(lambda k, day: {"net result": [-1.0]} if k >= 10 else None)

    def test_quiet(self):
        r = self.run_(250)
        self.assertEqual((r["state"], r["proposal"], r["proposals"], r["acts"], r["days"], r["new_results"]), (W.QUIET, None, [], False, 250, 250))
        self.assertIn("No alarm does not prove that nothing has changed", W.text(r))

    def test_one_proposal_however_long_it_lasts(self):
        r = self.run_(200, self.bad)
        self.assertEqual((r["state"], len(r["proposals"]), len(r["proposal"]["evidence"])), (W.OPEN, 1, 1))
        self.assertEqual(r["proposal"]["proposed"], "stop new trades of this strategy and go back to the last approved one (or to none)")
        first = r["proposal"]["since"]
        self.assertEqual(self.run_(DAYS.index(first), self.bad)["state"], W.QUIET)
        self.assertEqual(self.run_(DAYS.index(first) + 1, self.bad)["proposal"]["since"], first)
        self.assertIn("Nothing has been changed", W.text(r))
        # it stays open when the results recover
        r = self.run_(300, lambda k, day: {"net result": [-1.0 if 10 <= k < 120 else 1.0 if k < 10 else 3.0]})
        self.assertEqual((r["state"], r["proposal"]["since"]), (W.OPEN, first))

    def test_every_stream_needs_the_level_of_all_of_them(self):
        r = self.run_(200, self.bad)
        self.assertEqual({v["needed"] for v in r["level"].values()}, {300})
        alone = self.run_(200, self.bad, plan=dataclasses.replace(PLAN, streams=(("result", RESULT),)))
        self.assertLess(alone["proposal"]["since"], r["proposal"]["since"])

    def test_more_evidence_is_added_and_the_careful_step_wins(self):
        r = self.run_(200, lambda k, day: {"cost": [1.0], "net result": [-1.0] if k > 40 else [1.0]})
        self.assertEqual([e["kind"] for e in r["proposal"]["evidence"]], ["cost", "result"])
        self.assertEqual(r["proposal"]["proposed"], W.STEPS[0][1])
        self.assertEqual(len(r["proposals"]), 1)
        for name, v, kind in (("cost", 1.0, "cost"), ("outcome minus probability", 0.9, "calibration"), ("outcome minus probability", -0.9, "calibration")):
            r = self.run_(200, lambda k, day: {name: [v]})
            self.assertEqual((r["proposal"]["evidence"][0]["kind"], r["proposal"]["proposed"]), (kind, dict(W.STEPS)[kind]))

    def test_the_decision_ends_it_and_everything_begins_again(self):
        first = self.run_(200, self.bad)["proposal"]["since"]
        k, fresh, n = DAYS.index(first), D.Detector(RESULT), 1
        while fresh.step(-1.0) < 300:
            n += 1
        for what, results in (("KEEP", k + 6), ("STOPPED", k + 6), ("CHANGED", 5)):
            tell = [dict(day=first, decision=what, by="operator")]
            r = self.run_(k + 6, self.bad, tell)
            self.assertEqual((r["state"], r["days"], r["new_results"], r["level"]["net result"]["days_with_a_value"]), (W.QUIET, 5, results, 5))
            self.assertEqual((r["proposals"][0]["decision"], r["proposals"][0]["by"], r["proposals"][0]["ended"]), (what, "operator", first))
            again = self.run_(200, self.bad, tell)                                                     # still bad: a second proposal, from new evidence only
            self.assertEqual((len(again["proposals"]), again["proposal"]["since"]), (2, DAYS[k + n]))

    def test_decisions_that_cannot_be(self):
        first = self.run_(200, self.bad)["proposal"]["since"]
        good = dict(day=first, decision="KEEP", by="operator")
        for bad in ([dict(good, decision="MORE")], [dict(good, by="")], [dict(good, day="2026-12-31")], [dict(good, day=DAYS[3])], [good, good], [dict(good, day=DAYS[199]), good]):
            self.assertRaises(ValueError, self.run_, 200, self.bad, bad)

    def test_training_again(self):
        for n, want in ((29, False), (30, True)):
            plan = dataclasses.replace(PLAN, retrain_results=n + (0 if want else 300))
            self.assertIs(self.run_(200, self.bad, plan=plan)["training_again_worth_a_thought"], want)
        self.assertIs(self.run_(200)["training_again_worth_a_thought"], False)                          # no alarm, no training
        self.assertIn("a new candidate and has to pass every gate", W.text(self.run_(200, self.bad)))

    def test_unknown_is_never_quiet(self):
        for v in (None, [float("nan")], [1.0, None], ["1"], [True], [float("inf")], "1", 1.0):
            r = self.run_(30, lambda k, day: {"cost": v} if k in (20, 25) else None)
            self.assertEqual((r["state"], r["unknown_days"]), (W.QUIET, [DAYS[20], DAYS[25]]), v)
            self.assertEqual((r["level"]["cost"]["days_with_a_value"], r["level"]["net result"]["days_with_a_value"]), (28, 30))
            r = self.run_(30, lambda k, day: {"cost": v} if k in (20, 25, 29) else None)
            self.assertEqual((r["state"], r["proposal"]["evidence"][0]["kind"]), (W.BLIND, "data"))
        self.assertEqual(self.run_(60, lambda k, day: {"cost": None} if k in (20, 25, 40) else None)["state"], W.QUIET)        # 20 to 40 are 21 days
        self.assertEqual(self.run_(60, lambda k, day: {"cost": None} if k in (20, 25, 39) else None)["state"], W.BLIND)

    def test_a_missing_day_or_stream_is_unknown_and_nothing_closed_is_not(self):
        rec = {d: dict(GOOD) for d in DAYS[:30]}
        for d in DAYS[5:8]:
            del rec[d]
        self.assertEqual(W.watch(PLAN, DAYS[:30], rec)["proposal"]["since"], DAYS[7])
        rec = {d: dict(GOOD) for d in DAYS[:30]}
        for d in DAYS[5:8]:
            del rec[d]["cost"]
        self.assertEqual(W.watch(PLAN, DAYS[:30], rec)["state"], W.BLIND)
        r = self.run_(30, lambda k, day: {"net result": [], "cost": [], "outcome minus probability": []})
        self.assertEqual((r["state"], r["unknown_days"], r["new_results"], r["level"]["cost"]["reached"]), (W.QUIET, [], 0, 0.0))

    def test_blind_ends_with_the_decision_too(self):
        r = self.run_(40, lambda k, day: {"cost": None} if k < 3 else None, [dict(day=DAYS[9], decision="KEEP", by="operator")])
        self.assertEqual((r["state"], r["unknown_days"], len(r["proposals"])), (W.QUIET, [], 1))

    def test_the_past_must_not_change(self):
        one = self.run_(50, self.bad)
        self.assertEqual(self.run_(90, self.bad, before=one)["day"], DAYS[89])
        self.assertEqual(self.run_(50, self.bad, before=one)["chain"], one["chain"])
        for change in (lambda k, day: {"net result": [-1.0]} if k >= 11 else None, lambda k, day: {"net result": [-1.0], "cost": None} if k == 30 else self.bad(k, day)):
            self.assertRaisesRegex(ValueError, "the past", self.run_, 90, change, (), PLAN, one)
        self.assertRaisesRegex(ValueError, "the past", self.run_, 90, self.bad, (), dataclasses.replace(PLAN, false_alarm_days=99), one)
        self.assertRaisesRegex(ValueError, "the past", self.run_, 40, self.bad, (), PLAN, one)
        self.assertRaisesRegex(ValueError, "the past", self.run_, 90, self.bad, (), PLAN, dict(one, chain=None))

    def test_a_decision_on_the_evening_of_the_report(self):
        k = DAYS.index(self.run_(200, self.bad)["proposal"]["since"])
        evening, tell = self.run_(k + 1, self.bad), [dict(day=DAYS[k], decision="KEEP", by="operator")]
        self.assertEqual(self.run_(k + 2, self.bad, tell, before=evening)["state"], W.QUIET)
        next_day = self.run_(k + 2, self.bad)
        self.assertRaisesRegex(ValueError, "the past", self.run_, k + 3, self.bad, tell, PLAN, next_day)            # but not put in later

    def test_the_calendar(self):
        rec = {d: dict(GOOD) for d in DAYS[:3]}
        for days in ([], DAYS[:3][::-1], DAYS[:2] + DAYS[:1], DAYS[:2], DAYS[:3] + [20270105]):
            self.assertRaises(ValueError, W.watch, PLAN, days, rec)

    def test_plans_that_cannot_be(self):
        for change in (dict(subject=""), dict(streams=()), dict(streams=(("result", RESULT), ("cost", RESULT))), dict(streams=(("data", RESULT),)), dict(false_alarm_days=1), dict(false_alarm_days=100.5), dict(false_alarm_days=True),
                       dict(blind_days=0), dict(blind_days=True), dict(blind_days=21), dict(retrain_results=0)):
            self.assertRaises(ValueError, dataclasses.replace, PLAN, **change)

    def test_the_input_is_not_changed_and_the_report_can_be_stored(self):
        rec = {d: copy.deepcopy(GOOD) for d in DAYS[:5]}
        same = copy.deepcopy(rec)
        r = W.watch(PLAN, DAYS[:5], rec)
        self.assertEqual(rec, same)
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)


class Shadow(unittest.TestCase):
    def test_it_reaches_nothing_and_nothing_reaches_it(self):
        for p in (REPO / "research" / "drift").glob("*.py"):
            for n in ast.walk(ast.parse(p.read_text())):
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
                for name in names:
                    self.assertIn(name.split(".")[0], {"__future__", "dataclasses", "hashlib", "json", "math", "numpy", "typing", "research"}, p.name)
                    self.assertTrue(not name.startswith("research") or name.startswith("research.drift"), name)
        for top in ("bot", "tools", "dashboard", "main.py", "research"):
            for p in ([REPO / top] if top.endswith(".py") else (REPO / top).rglob("*.py")):
                if (REPO / "research" / "drift") not in p.parents:
                    self.assertNotIn("research.drift", p.read_text(errors="replace"), str(p))

    def test_the_report_has_no_word_for_an_action(self):
        r = W.watch(PLAN, DAYS[:3], {d: dict(GOOD) for d in DAYS[:3]})
        self.assertIs(r["acts"], False)
        self.assertEqual(sorted(W.DECISIONS), ["CHANGED", "KEEP", "STOPPED"])
        self.assertFalse([t for _, t in W.STEPS if any(w in t for w in ("larger", "increase", "more money", "automatically"))])


if __name__ == "__main__":
    unittest.main()

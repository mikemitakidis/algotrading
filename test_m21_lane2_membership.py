"""test_m21_lane2_membership.py: M21 B02/E05, who was in the index on which day.

EVIDENCE CLASS: SYNTHETIC FIXTURES, invented companies. No download, no network.
"""
from __future__ import annotations

import dataclasses
import random
import unittest
import unittest.mock
from datetime import date, timedelta

import _test_isolation  # noqa: E402
_test_isolation.install()

import pandas as pd  # noqa: E402

from research.dataqa import membership as M  # noqa: E402
from research.dataqa import readiness as R  # noqa: E402
from research.dataqa.calendar import synthetic_calendar  # noqa: E402
from research.dataqa.membership import Change, Feed, MembershipError  # noqa: E402
from research.dataqa.readiness import membership_arrays, survivorship_check  # noqa: E402

D = date
START, AS_OF = D(2020, 1, 2), D(2026, 12, 30)
SRC = "press release"
CAL = synthetic_calendar(START, AS_OF)
NOW = {"AAA", "BBB", "NEW", "META"}
CHANGES = [Change(D(2023, 6, 20), SRC, added="NEW", removed="OLD"), Change(D(2022, 6, 9), SRC, added="META", removed="FB", rename=True)]


class Rebuild(unittest.TestCase):
    def test_the_past_contains_the_losers(self):
        p = M.rebuild(NOW, AS_OF, CHANGES, START)
        self.assertEqual(M.members_on(p, AS_OF), NOW)
        self.assertEqual(M.members_on(p, D(2023, 6, 20)), NOW)                                    # effective before the open
        self.assertEqual(M.members_on(p, D(2023, 6, 19)), {"AAA", "BBB", "OLD", "META"})
        self.assertEqual(M.members_on(p, START), {"AAA", "BBB", "OLD", "FB"})
        self.assertEqual(M.members_on(p, START - timedelta(1)), set())
        r = {x.symbol: x for x in p.itertuples()}
        self.assertEqual((r["OLD"].start, r["OLD"].end, r["OLD"].start_known), (START, D(2023, 6, 19), False))
        self.assertEqual((r["NEW"].start, r["NEW"].end, r["NEW"].start_known), (D(2023, 6, 20), None, True))
        self.assertEqual(r["FB"].company, r["META"].company)                                       # a new name, not a loss
        self.assertNotEqual(r["OLD"].company, r["NEW"].company)

    def test_a_ticker_used_again_is_another_company(self):
        ch = [Change(D(2021, 3, 1), SRC, removed="Q", added="AAA"), Change(D(2025, 3, 3), SRC, added="Q", removed="ZZZ")]
        p = M.rebuild({"Q", "AAA"}, AS_OF, ch, START)
        q = p[p["symbol"] == "Q"]
        self.assertEqual((len(q), q["company"].nunique()), (2, 2))
        self.assertNotIn("Q", M.members_on(p, D(2023, 1, 3)))
        self.assertEqual(M.members_on(p, START), {"Q", "ZZZ"})

    def test_a_long_random_history_is_found_again(self):
        """Play an index forwards, keep its true members of every day, and rebuild it backwards from the last list and the changes alone."""
        g = random.Random(3)
        members, pool, truth, ch, d = {"S%03d" % k for k in range(60)}, ["S%03d" % k for k in range(60, 400)], {}, [], START
        truth[START] = set(members)
        while d < AS_OF:
            d += timedelta(g.randint(3, 25))
            if d >= AS_OF:
                break
            for _ in range(g.randint(1, 3)):
                out = g.choice(sorted(members - {c.added for c in ch if c.day == d}))
                members.remove(out)
                new = pool.pop(0)
                members.add(new)
                ch.append(Change(d, SRC, added=new, removed=out, rename=g.random() < 0.2))
                if g.random() < 0.3 and out not in {c.removed for c in ch if c.day == d and c.removed != out}:
                    pool.append(out)                                                               # may come back years later
            truth[d] = set(members)
        g.shuffle(ch)
        p = M.rebuild(members, AS_OF, ch, START)
        for day, want in truth.items():
            self.assertEqual(M.members_on(p, day), want, day)
        self.assertGreater(len(ch), 150)
        lists = {day: truth[day] for day in list(truth)[:5]}
        feed, second = Feed("one", START, AS_OF, tuple(ch)), [c for c in ch]
        g.shuffle(second)
        ok = lambda two: M.usable(members, AS_OF, feed, lists=lists, lists_origin="lists", second=Feed("two", START, AS_OF, tuple(two)), size=range(60, 61), start=START)     # noqa: E731
        self.assertTrue(ok(second).complete)
        for k in range(0, len(second), 11):                                                        # any single change that one source forgot is found
            with self.assertRaisesRegex(MembershipError, "sources of changes differ"):
                ok(second[:k] + second[k + 1:])

    def test_contradictions_stop_everything(self):
        for ch, why in (([Change(D(2023, 1, 3), SRC, added="XXX")], "no member afterwards"), ([Change(D(2023, 1, 3), SRC, removed="AAA")], "is a member afterwards"),
                        ([Change(D(2023, 1, 3), SRC, added="AAA"), Change(D(2024, 1, 3), SRC, added="AAA")], "no member afterwards"), ([CHANGES[0], CHANGES[0]], "listed twice"),
                        ([Change(D(2027, 1, 3), SRC, removed="OLD")], "after the day of the list"), ([Change(D(2023, 1, 3), SRC, added="AAA"), Change(D(2023, 1, 3), SRC, removed="AAA")], "two changes on the same day")):
            with self.assertRaisesRegex(MembershipError, why):
                M.rebuild(NOW, AS_OF, ch, START)
        for members, a, z in (([], START, AS_OF), (["A", "A"], START, AS_OF), (["A"], AS_OF, AS_OF)):
            with self.assertRaises(MembershipError):
                M.rebuild(members, z, [], a)
        for bad in (dict(added="A", source=" "), dict(), dict(added="A", removed="A"), dict(added="A", rename=True), dict(removed="A", rename=True)):
            with self.assertRaises(MembershipError):
                Change(**dict(dict(day=D(2023, 1, 3), source=SRC), **bad))

    def test_changes_before_the_period_do_not_matter(self):
        self.assertEqual(M.rebuild(NOW, AS_OF, CHANGES + [Change(D(2019, 1, 3), SRC, added="WHO", removed="EVER"), Change(START, SRC, added="AAA", removed="GONE")], START).to_dict(), M.rebuild(NOW, AS_OF, CHANGES, START).to_dict())


class TheGate(unittest.TestCase):
    LIST = {D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB"}}

    def ok(self, lists, size=range(4, 5), changes=CHANGES, second="same", **kw):
        two = Feed("exchange notices", START, AS_OF, tuple(changes if second == "same" else second)) if second is not None else None
        d = dict(lists=lists, lists_origin="fund reports", size=size, start=START, second=two)
        d.update(kw)
        return M.usable(NOW, AS_OF, Feed("encyclopedia", START, AS_OF, tuple(changes)), **d)

    def test_an_earlier_independent_list_is_needed(self):
        r = self.ok(self.LIST)
        self.assertEqual((len(r.periods), r.complete, r.blind_days, r.origins), (6, True, 0, ("encyclopedia", "exchange notices", "fund reports")))
        for lists in ({}, {AS_OF: NOW}, {D(2019, 1, 2): NOW}):
            with self.assertRaisesRegex(MembershipError, "not proven"):
                self.ok(lists)

    def test_a_forgotten_change_is_found(self):
        with self.assertRaisesRegex(MembershipError, "2021-01-04 differs from the published list: missing OLD, extra NEW"):
            self.ok({D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB"}}, changes=CHANGES[1:])
        with self.assertRaisesRegex(MembershipError, "missing none, extra BBB"):
            self.ok({D(2021, 1, 4): {"AAA", "OLD", "FB"}})
        with self.assertRaisesRegex(MembershipError, "missing XXX, extra none"):
            self.ok({D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB", "XXX"}})

    def test_a_visit_between_two_lists_is_not_overlooked(self):
        """Review of 30 Dec: TMP came in for BBB and left again for BBB. If the source forgot both days, every list agrees and nobody misses TMP."""
        gone = [Change(D(2024, 2, 1), SRC, added="TMP", removed="BBB"), Change(D(2024, 9, 3), SRC, added="BBB", removed="TMP")]
        true = M.rebuild(NOW, AS_OF, CHANGES + gone, START)
        self.assertIn("TMP", M.members_on(true, D(2024, 5, 2)))
        lists = {D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB"}}
        self.assertEqual({d: M.members_on(true, d) for d in lists}, lists)
        with self.assertRaisesRegex(MembershipError, "2024-02-01 added TMP only in exchange notices; 2024-02-01 removed BBB only in exchange notices; 2024-09-03 added BBB"):
            self.ok(lists, second=CHANGES + gone)
        with self.assertRaisesRegex(MembershipError, "only one source of changes"):
            self.ok(lists, second=None)
        got = self.ok(lists, changes=CHANGES + gone)                                               # both sources know it: TMP is there, on its days only
        self.assertEqual([("TMP" in M.members_on(got.periods, d)) for d in (D(2024, 1, 31), D(2024, 2, 1), D(2024, 9, 2), D(2024, 9, 3))], [False, True, True, False])
        with self.assertRaisesRegex(MembershipError, "2024-06-28 differs from the published list: missing TMP, extra BBB"):
            self.ok({**lists, D(2024, 6, 28): {"AAA", "TMP", "NEW", "META"}})                       # both forgot it, but a list lies on its days

    def test_only_one_half_of_a_change_is_forgotten(self):
        extra = Change(D(2024, 2, 1), SRC, added="AAA", removed="TMP")
        for two in (CHANGES + [Change(D(2024, 2, 1), SRC, added="AAA")], CHANGES + [Change(D(2024, 2, 1), SRC, removed="TMP")], CHANGES + [Change(D(2024, 2, 2), SRC, added="AAA", removed="TMP")]):
            with self.assertRaisesRegex(MembershipError, "sources of changes differ"):
                self.ok({D(2021, 1, 4): {"TMP", "BBB", "OLD", "FB"}}, changes=CHANGES + [extra], second=two)
        halves = CHANGES + [Change(D(2024, 2, 1), SRC, added="AAA"), Change(D(2024, 2, 1), SRC, removed="TMP")]
        self.assertTrue(self.ok({D(2021, 1, 4): {"TMP", "BBB", "OLD", "FB"}}, changes=CHANGES + [extra], second=halves).complete)      # only written differently
        plain = [CHANGES[0], Change(D(2022, 6, 9), SRC, added="META", removed="FB")]
        with self.assertRaisesRegex(MembershipError, "renamed FB to META only in encyclopedia"):
            self.ok(self.LIST, second=plain)                                                       # a rename or another company? that must be settled first
        with self.assertRaisesRegex(MembershipError, "listed twice"):
            self.ok(self.LIST, second=CHANGES + [Change(D(2023, 6, 20), SRC, added="NEW")])

    def test_with_lists_alone_the_blind_spot_is_named_and_must_be_accepted(self):
        quarter = {d: M.members_on(M.rebuild(NOW, AS_OF, CHANGES, START), d) for d in [START] + [x.date() for x in pd.date_range("2020-03-31", "2026-09-30", freq="QE")]}
        with self.assertRaisesRegex(MembershipError, "a visit of up to 91 days"):
            self.ok(quarter, second=None)
        with self.assertRaises(MembershipError):
            self.ok(quarter, second=None, accept_blind_days=90)
        r = self.ok(quarter, second=None, accept_blind_days=91)
        self.assertEqual((r.complete, r.blind_days), (False, 91))                                  # usable, but never called complete
        every = lambda first, last: [first + timedelta(k) for k in range((last - first).days)]     # noqa: E731
        self.assertEqual(M._blind_days(START, AS_OF, every(START, AS_OF)), 0)
        self.assertEqual(M._blind_days(D(2024, 1, 10), D(2024, 1, 20), [D(2024, 1, 15)]), 5)        # 10 to 14 January before the first list
        self.assertEqual(M._blind_days(D(2024, 1, 10), D(2024, 1, 20), [D(2024, 1, 12), D(2024, 1, 11)]), 7)

    def test_the_sources_must_be_different_and_complete_by_their_own_claim(self):
        two = lambda o, a, z: Feed(o, a, z, tuple(c for c in CHANGES if a <= c.day <= z))         # noqa: E731
        for kw in (dict(second=None, lists_origin=" Encyclopedia"), dict(lists_origin=""), dict(lists_origin="encyclopedia")):
            with self.assertRaisesRegex(MembershipError, "another origin"):
                self.ok(self.LIST, **kw)
        call = lambda f, s: M.usable(NOW, AS_OF, f, lists=self.LIST, lists_origin="fund", size=range(4, 5), start=START, second=s)     # noqa: E731
        good = two("a", START, AS_OF)
        with self.assertRaisesRegex(MembershipError, "another origin"):
            call(good, two("A ", START, AS_OF))
        for f, s in ((good, two("b", D(2020, 1, 4), AS_OF)), (good, two("b", START, AS_OF - timedelta(1))), (two("a", D(2020, 1, 4), AS_OF), two("b", START, AS_OF)), (two("a", START, AS_OF - timedelta(1)), two("b", START, AS_OF))):
            with self.assertRaisesRegex(MembershipError, "does not cover"):
                call(f, s)
        self.assertTrue(call(good, two("b", D(2020, 1, 3), AS_OF)).complete)                       # a change on the first day belongs to its list already
        self.assertTrue(call(good, Feed("b", START, AS_OF, (*CHANGES, Change(START, SRC, added="AAA", removed="GONE")))).complete)
        for bad in (("", START, AS_OF, ()), (" ", START, AS_OF, ()), ("a", AS_OF, START, ()), ("a", D(2023, 1, 1), AS_OF, tuple(CHANGES))):
            with self.assertRaises(MembershipError):
                Feed(*bad)

    def test_the_size_of_the_index(self):
        one_sided = CHANGES + [Change(D(2024, 1, 3), SRC, removed="LOST")]                          # nobody took its place: a change is missing
        with self.assertRaisesRegex(MembershipError, "5 members on 2020-01-02 cannot be right"):
            self.ok({D(2025, 1, 6): NOW}, changes=one_sided)

    def test_it_fits_the_existing_survivorship_check(self):
        proof = self.ok(self.LIST)
        p = proof.periods
        days = pd.to_datetime(["2023-06-16T20:00Z", "2023-06-20T20:00Z"])
        bars = {s: pd.DataFrame(dict(ts_utc=days, close=[1.0, 1.1])) for s in ("OLD", "NEW")}
        got = membership_arrays(p, bars)
        self.assertEqual((got["OLD"].tolist(), got["NEW"].tolist()), ([True, False], [False, True]))
        c = survivorship_check(proof, bars, window_start=START, window_end=AS_OF)
        self.assertIn("FB", c.detail["members_without_bars"])
        self.assertEqual(c.detail["exited_in_window"], ["FB", "OLD"])


class Readiness(unittest.TestCase):
    """Second review of 30 Dec: a study may be called ready only with a proven membership."""

    def daily(self):
        days = pd.date_range(START, AS_OF, freq="B", tz="UTC") + pd.Timedelta(hours=21)
        return {s: pd.DataFrame(dict(ts_utc=days, close=[100.0 + k % 7 for k in range(len(days))])) for s in ("AAA", "BBB", "NEW", "META", "OLD", "FB")}

    def test_a_table_that_nobody_has_proven_never_passes(self):
        c = survivorship_check(M.rebuild(NOW, AS_OF, CHANGES, START), self.daily(), window_start=START, window_end=AS_OF)
        self.assertEqual((c.verdict, c.reasons), ("INCONCLUSIVE", ["membership_not_complete:_a_table_without_proof"]))

    def proof(self, **kw):
        return TheGate.ok(self, TheGate.LIST, **kw)

    def check(self, proof, a=START, z=AS_OF):
        return survivorship_check(proof, self.daily(), window_start=a, window_end=z)

    def test_only_a_complete_proof_over_the_whole_window_passes(self):
        c = self.check(self.proof())
        self.assertEqual((c.verdict, c.reasons, c.detail["membership"]), ("PASS", ["bias_quantified"], dict(complete=True, why="", blind_days=0, origins=["encyclopedia", "exchange notices", "fund reports"])))
        self.assertEqual(self.check(self.proof(), D(2021, 1, 4), D(2025, 1, 6)).verdict, "PASS")
        for a, z in ((START - timedelta(1), AS_OF), (START, AS_OF + timedelta(1))):
            c = self.check(self.proof(), a, z)
            self.assertEqual((c.verdict, "does_not_cover" in c.reasons[0]), ("INCONCLUSIVE", True))

    def test_an_accepted_blind_spot_stays_visible(self):
        proof = self.proof(second=None, accept_blind_days=9999)
        c = self.check(proof)
        self.assertEqual((c.verdict, c.reasons), ("INCONCLUSIVE", ["membership_not_complete:_a_visit_of_up_to_2185_days_would_not_be_seen"]))
        self.assertEqual((c.detail["membership"]["blind_days"], proof.blind_days), (2185, 2185))

    def test_a_proof_cannot_be_made_by_hand_or_changed_afterwards(self):
        p = self.proof()
        for seal in (None, object(), True, p.seal):
            with self.assertRaisesRegex(MembershipError, "not by hand"):
                M.Proven(p.periods, START, AS_OF, True, 0, ("a", "b", "c"), seal)
        half = self.proof(second=None, accept_blind_days=9999)
        for kw in (dict(complete=True), dict(blind_days=0), dict(origins=("a", "b")), dict(start=D(2019, 1, 1)), dict(as_of=D(2027, 1, 1)), dict(periods=half.periods.iloc[1:])):
            with self.assertRaisesRegex(MembershipError, "not by hand"):
                dataclasses.replace(half, **kw)
        self.assertTrue(dataclasses.replace(half).unchanged())
        self.assertTrue(p.unchanged())
        p.periods.loc[0, "start"] = D(2022, 1, 3)
        c = self.check(p)
        self.assertEqual((c.verdict, "changed_after_the_proof" in c.reasons[0]), ("INCONCLUSIVE", True))

    def test_the_other_findings_come_first(self):
        d = self.daily()
        d.pop("OLD")
        self.assertEqual(survivorship_check(self.proof(), d, window_start=START, window_end=AS_OF).verdict, "FAIL")
        self.assertEqual(survivorship_check(None, d, window_start=START, window_end=AS_OF).detail, {})
        nobody_left = M.usable(NOW, AS_OF, Feed("a", D(2024, 1, 2), AS_OF, ()), lists={D(2025, 1, 6): NOW}, lists_origin="c", second=Feed("b", D(2024, 1, 2), AS_OF, ()), size=range(4, 5), start=D(2024, 1, 2))
        c = self.check(nobody_left, D(2024, 1, 2))
        self.assertEqual((c.verdict, c.reasons), ("INCONCLUSIVE", ["membership_records_no_exits_survivorship_cannot_be_ruled_out"]))

    def test_the_whole_report(self):
        """A real report is ready only if everything passes. The other checks are replaced here by a yes, so that only the membership decides."""
        def report(membership, origin="real"):
            with unittest.mock.patch.object(R, "worst", lambda v: "PASS" if set(v) <= {"PASS"} else "INCONCLUSIVE"), unittest.mock.patch.object(R, "parity_check", lambda *a, **k: R.Check("parity", "PASS", [])):
                return R.assess({}, CAL, origin=origin, provider="x", declared_convention={}, declared_basis="raw", membership=membership, window_start=START, window_end=AS_OF, run_parity=False)
        with unittest.mock.patch.object(R, "survivorship_check", lambda m, *a, real=R.survivorship_check, **k: real(m, self.daily(), window_start=START, window_end=AS_OF)):
            good = report(self.proof())
            self.assertEqual((good["real_data_ready"], good["membership"]["complete"]), (True, True))
            self.assertIn("Index membership: **complete**", R.render_markdown(good))
            for bad, words in ((self.proof().periods, "a table without proof"), (self.proof(second=None, accept_blind_days=9999), "a visit of up to 2185 days would not be seen"), (None, "no membership given")):
                r = report(bad)
                self.assertEqual((r["real_data_ready"], r["overall"], r["membership"]["complete"]), (False, "INCONCLUSIVE", False))
                self.assertIn("Index membership: **NOT COMPLETE, %s. Results can look better than they were**" % words, R.render_markdown(r))


if __name__ == "__main__":
    unittest.main()

"""test_m21_lane2_membership.py: M21 B02/E05, who was in the index on which day.

EVIDENCE CLASS: SYNTHETIC FIXTURES, invented companies. No download, no network.
"""
from __future__ import annotations

import random
import unittest
from datetime import date, timedelta

import _test_isolation  # noqa: E402
_test_isolation.install()

import pandas as pd  # noqa: E402

from research.dataqa import membership as M  # noqa: E402
from research.dataqa.membership import Change, MembershipError  # noqa: E402
from research.dataqa.readiness import membership_arrays, survivorship_check  # noqa: E402

D = date
START, AS_OF = D(2020, 1, 2), D(2026, 12, 30)
SRC = "press release"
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
        M.usable(p, AS_OF, {day: truth[day] for day in list(truth)[:5]}, size=range(60, 61), start=START)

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
    def ok(self, lists, size=range(4, 5), changes=CHANGES):
        return M.usable(M.rebuild(NOW, AS_OF, changes, START), AS_OF, lists, size=size, start=START)

    def test_an_earlier_independent_list_is_needed(self):
        self.assertEqual(len(self.ok({D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB"}})), 6)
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
        with self.assertRaises(MembershipError):
            self.ok(lists)

    def test_the_size_of_the_index(self):
        one_sided = CHANGES + [Change(D(2024, 1, 3), SRC, removed="LOST")]                          # nobody took its place: a change is missing
        with self.assertRaisesRegex(MembershipError, "5 members on 2020-01-02 cannot be right"):
            self.ok({D(2025, 1, 6): NOW}, changes=one_sided)

    def test_it_fits_the_existing_survivorship_check(self):
        p = self.ok({D(2021, 1, 4): {"AAA", "BBB", "OLD", "FB"}})
        days = pd.to_datetime(["2023-06-16T20:00Z", "2023-06-20T20:00Z"])
        bars = {s: pd.DataFrame(dict(ts_utc=days, close=[1.0, 1.1])) for s in ("OLD", "NEW")}
        got = membership_arrays(p, bars)
        self.assertEqual((got["OLD"].tolist(), got["NEW"].tolist()), ([True, False], [False, True]))
        c = survivorship_check(p, bars, window_start=START, window_end=AS_OF)
        self.assertIn("FB", c.detail["members_without_bars"])
        self.assertEqual(c.detail["exited_in_window"], ["FB", "OLD"])


if __name__ == "__main__":
    unittest.main()

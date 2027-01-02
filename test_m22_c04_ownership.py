"""test_m22_c04_ownership.py: whose shares are these, and is every one of ours protected? (M22 C04, part 1). EVIDENCE CLASS: OFFLINE, INVENTED ACCOUNTS."""
from __future__ import annotations

import ast
import dataclasses
import random
import unittest
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.scanner_risk import ownership as O  # noqa: E402

C = 1001
A = O.Ours("SCN:a", C, "long", 10, 1, 2, 3)            # entry 1, stop 2, target 3


def ex(n, side, qty, perm=None, ref="", fee=1.0, c=C):
    return O.Execution("e%s" % n, c, side, qty, perm, ref, fee)


def wk(perm, side, kind, left, ref="", status="Submitted", group="", c=C):
    return O.Working(perm, c, side, kind, left, status, ref, group)


BUY = ex(1, "BUY", 10, 1, "SCN:a")
STOP, TARGET = wk(2, "SELL", "STP", 10, "SCN:a", "PreSubmitted", "g"), wk(3, "SELL", "LMT", 10, "SCN:a", group="g")


def look(executions=(BUY,), working=(STOP, TARGET), now=10.0, before=None, ours=(A,), **kw):
    d = dict(executions_complete=True, working_complete=True, positions_complete=True)
    return O.look(ours, before=before or {}, executions=executions, working=working, now={C: now} if not isinstance(now, dict) else now, **dict(d, **kw))[C]


class TheTwoOwners(unittest.TestCase):
    def names(self, x):
        self.assertEqual(x.state, O.KNOWN, x.why)
        return [f for f, _ in x.findings]

    def test_a_trade_as_it_should_be(self):
        x = look()
        self.assertEqual((x.state, x.total, x.ours, x.others, x.findings, O.may_trade(x)), (O.KNOWN, 10, 10, 0, (), True))
        x = look((BUY, ex(2, "SELL", 10, 3, "SCN:a")), (), 0.0)
        self.assertEqual((x.ours, x.others, x.findings), (0, 0, ()))

    def test_shares_of_other_people_stay_theirs(self):
        x = look((BUY, ex(2, "BUY", 7)), now=57.0, before={C: dict(ours=0.0, others=40.0)})
        self.assertEqual((x.ours, x.others, x.findings), (10, 47, ()))
        x = look((BUY, ex(2, "SELL", 40)), now=10.0, before={C: dict(ours=0.0, others=40.0)})              # they sell their own
        self.assertEqual((x.ours, x.others, x.findings), (10, 0, ()))

    def test_somebody_sells_ours(self):
        for sold, mine in ((10, 0), (4, 6)):
            x = look((BUY, ex(2, "SELL", sold)), now=10.0 - sold)
            self.assertEqual((x.ours, x.others), (mine, 0))
            self.assertIn("closed_by_others", self.names(x))
            self.assertIn("would_open_short" if mine else "orphan_exit", self.names(x))                     # our exits sell ten, there are six or none
            self.assertFalse(O.may_trade(x))

    def test_a_short_of_ours(self):
        s = dataclasses.replace(A, direction="short")
        sold, stop, target = ex(1, "SELL", 10, 1, "SCN:a"), wk(2, "BUY", "STP", 10, "SCN:a", group="g"), wk(3, "BUY", "LMT", 10, "SCN:a", group="g")
        x = look((sold,), (stop, target), -10.0, ours=(s,))
        self.assertEqual((x.ours, x.others, x.findings), (-10, 0, ()))
        x = look((sold, ex(2, "BUY", 4)), (stop, target), -6.0, ours=(s,))
        self.assertEqual((x.ours, x.others, set(self.names(x))), (-6, 0, {"closed_by_others", "would_open_short"}))
        self.assertIn("unprotected", self.names(look((sold,), (target,), -10.0, ours=(s,))))

    def test_everything_or_nothing(self):
        """The equation does not hold, or something was not seen: nobody's number is stated."""
        for kw in (dict(now=9.0), dict(now=11.0), dict(now={}), dict(executions=()), dict(executions_complete=False), dict(working_complete=False), dict(positions_complete=False), dict(before={C: dict(ours=0.0, others=1.0)})):
            x = look(**kw)
            self.assertEqual((x.state, x.total, x.ours, x.others, x.findings, O.may_trade(x)), (O.UNKNOWN, None, None, None, (), False), kw)
            self.assertTrue(x.why)

    def test_half_an_identity_is_none(self):
        for e in (ex(1, "BUY", 10, 99, "SCN:a"), ex(1, "BUY", 10, None, "SCN:a"), ex(1, "BUY", 10, 1, ""), ex(1, "BUY", 10, 1, "SCN:other")):
            self.assertIn("attributed", look((e,)).why)
        for w in (wk(99, "BUY", "LMT", 10, "SCN:a"), wk(1, "BUY", "LMT", 10, "manual"), wk(None, "SELL", "STP", 10, "SCN:a")):
            self.assertIn("sent twice", look(working=(STOP, TARGET, w)).why)
        b = O.Ours("SCN:b", C, "long", 5, 4, 5, 6)
        self.assertEqual(look((ex(1, "BUY", 10, 1, "SCN:b"),), ours=(A, b)).state, O.UNKNOWN)                # the reference of one, the id of the other
        far = dataclasses.replace(A, contract=2002)
        self.assertEqual(look(ours=(far,)).state, O.UNKNOWN)                                                # our order, another contract

    def test_an_id_that_was_never_learned(self):
        x = look(ours=(dataclasses.replace(A, stop=None),))
        self.assertEqual(x.state, O.UNKNOWN)

    def test_other_contracts_are_judged_by_themselves(self):
        r = O.look((A,), before={2002: dict(ours=0.0, others=3.0)}, executions=(BUY, ex(2, "BUY", 1, c=3003)), executions_complete=True, working=(STOP, TARGET), working_complete=True, now={C: 10.0, 2002: 3.0, 3003: 5.0}, positions_complete=True)
        self.assertEqual({k: v.state for k, v in r.items()}, {C: O.KNOWN, 2002: O.KNOWN, 3003: O.UNKNOWN})
        self.assertTrue(O.may_trade(r.get(4004)))

    def test_any_mixture_of_events(self):
        """Random accounts in which the truth is known: two books, and nobody ever sells more than his own."""
        for seed in range(300):
            r = random.Random(seed)
            o = O.Ours("SCN:a", C, "long", 20, 1, 2, 3)
            mine, theirs = 0, r.randrange(0, 50)
            first, events = theirs, []
            for n in range(r.randrange(1, 15)):
                if r.random() < 0.5:
                    q = r.randrange(1, 9)
                    if r.random() < 0.5 and theirs >= q:
                        theirs -= q
                        events.append(ex(n, "SELL", q, r.choice((None, 77)), r.choice(("", "by hand"))))
                    else:
                        theirs += q
                        events.append(ex(n, "BUY", q))
                elif mine < 20 and r.random() < 0.6:
                    q = r.randrange(1, 21 - mine)
                    mine += q
                    events.append(ex(n, "BUY", q, 1, "SCN:a"))
                elif mine:
                    q = r.randrange(1, mine + 1)
                    mine -= q
                    events.append(ex(n, "SELL", q, r.choice((2, 3)), "SCN:a"))
            r.shuffle(events)
            x = look(tuple(events), (), float(mine + theirs), {C: dict(ours=0.0, others=float(first))}, (o,))
            self.assertEqual((x.ours, x.others), (mine, theirs), seed)
            if events:
                self.assertEqual(look(tuple(events[1:]), (), float(mine + theirs), {C: dict(ours=0.0, others=float(first))}, (o,)).state, O.UNKNOWN, seed)


class TheFindings(unittest.TestCase):
    names = TheTwoOwners.names

    def test_a_stop_that_is_missing_small_or_asleep(self):
        for working in ((TARGET,), (), (dataclasses.replace(STOP, remaining=9), TARGET), (dataclasses.replace(STOP, status="PendingSubmit"), TARGET), (dataclasses.replace(STOP, status="PendingCancel"), TARGET), (dataclasses.replace(STOP, kind="LMT"), TARGET),
                        (dataclasses.replace(STOP, side="BUY"), TARGET), (wk(50, "SELL", "STP", 10), TARGET)):
            self.assertIn("unprotected", self.names(look(working=working)), working)
        self.assertEqual(self.names(look(working=(dataclasses.replace(STOP, kind="STP LMT"), TARGET))), [])

    def test_exits_that_are_too_many(self):
        alone = (dataclasses.replace(STOP, group=""), dataclasses.replace(TARGET, group=""))
        self.assertEqual(self.names(look(working=alone)), ["would_open_short"])                            # nothing says that one ends the other
        self.assertEqual(self.names(look(working=(STOP, TARGET, wk(60, "SELL", "LMT", 1)))), ["would_open_short", "foreign_order"])
        self.assertEqual(self.names(look((BUY, ex(2, "BUY", 5)), (STOP, TARGET, wk(60, "SELL", "LMT", 5)), 15.0)), ["foreign_order"])
        self.assertEqual(self.names(look(working=(STOP, TARGET, wk(1, "BUY", "LMT", 0, "SCN:a")))), [])

    def test_an_exit_without_shares(self):
        done = (BUY, ex(2, "SELL", 10, 3, "SCN:a"))
        x = look(done, (STOP,), 0.0)
        self.assertEqual(x.findings, (("orphan_exit", "SCN:a"),))
        self.assertEqual(self.names(look(done, (dataclasses.replace(STOP, remaining=0),), 0.0)), [])
        x = look(done, (STOP,), 40.0, {C: dict(ours=0.0, others=40.0)})                                    # it would sell the shares of other people
        self.assertEqual((x.others, x.findings), (40, (("orphan_exit", "SCN:a"),)))

    def test_an_entry_that_waits_has_exits_that_wait_too(self):
        """Before the purchase the exits are held back by the broker; they are no orphans as long as the entry works."""
        waiting = wk(1, "BUY", "LMT", 10, "SCN:a")
        self.assertEqual(self.names(look((), (waiting, STOP, TARGET), 0.0)), [])

    def test_a_part_was_bought(self):
        part, stop, target = ex(1, "BUY", 4, 1, "SCN:a"), dataclasses.replace(STOP, remaining=4), dataclasses.replace(TARGET, remaining=4)
        self.assertEqual(self.names(look((part,), (stop, target), 4.0)), ["not_whole"])
        self.assertEqual(self.names(look((part,), (stop, target, wk(1, "BUY", "LMT", 6, "SCN:a")), 4.0)), [])
        self.assertEqual(self.names(look((part, ex(2, "SELL", 4, 2, "SCN:a")), (), 0.0)), [])

    def test_fees(self):
        x = look((dataclasses.replace(BUY, fee=None),))
        self.assertEqual((self.names(x), O.may_trade(x)), (["fee_missing"], True))
        self.assertEqual(self.names(look((BUY, dataclasses.replace(ex(2, "BUY", 1), fee=None)), now=11.0)), [])      # theirs is not our business
        self.assertEqual(self.names(look((dataclasses.replace(BUY, fee=0.0),))), [])

    def test_the_most_urgent_first_and_a_step_for_each(self):
        x = look((dataclasses.replace(BUY, fee=None), ex(2, "SELL", 4)), (TARGET, wk(70, "SELL", "LMT", 1)), 6.0)
        self.assertEqual(self.names(x), ["would_open_short", "unprotected", "closed_by_others", "foreign_order", "fee_missing"])
        text = "\n".join(O.report({C: x, 7: O.Contract(O.UNKNOWN, "reason", None, None, None, ())}))
        for f in self.names(x):
            self.assertIn("%s" % O.STEPS[f], text)
        self.assertIn("contract 7: UNKNOWN: reason", text)
        for step in O.STEPS.values():
            self.assertNotRegex(step, r"send|again the order|buy more|enlarge")


class TheInput(unittest.TestCase):
    def test_what_no_broker_reports(self):
        nan = float("nan")
        for kw in (dict(executions=(BUY, BUY)), dict(executions=(dataclasses.replace(BUY, qty=0),)), dict(executions=(dataclasses.replace(BUY, qty=-1),)), dict(executions=(dataclasses.replace(BUY, side="buy"),)), dict(executions=(dataclasses.replace(BUY, fee=nan),)),
                   dict(executions=(dataclasses.replace(BUY, exec_id=""),)), dict(working=(dataclasses.replace(STOP, remaining=-1),)), dict(working=(dataclasses.replace(STOP, remaining=nan),)), dict(working=(dataclasses.replace(STOP, side=""),)), dict(now=nan), dict(now=True),
                   dict(before={C: dict(ours=1.0)}), dict(before={C: dict(ours=nan, others=0.0)}), dict(ours=(A, A)), dict(ours=(A, dataclasses.replace(A, ref="SCN:b"))), dict(ours=(dataclasses.replace(A, stop=1),)),
                   dict(ours=(dataclasses.replace(A, direction="up"),)), dict(ours=(dataclasses.replace(A, qty=0),)), dict(ours=(dataclasses.replace(A, ref=""),))):
            self.assertRaises(O.Contradiction, look, **kw)

    def test_it_is_not_connected_and_sends_nothing(self):
        repo = Path(__file__).resolve().parent
        tree = ast.parse((repo / "bot/scanner_risk/ownership.py").read_text())
        names = {(a.name if isinstance(n, ast.Import) else n.module) for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        self.assertEqual(names, {"__future__", "math", "dataclasses", "typing"})
        for p in [repo / "main.py", *(repo / "bot").rglob("*.py"), *(repo / "tools").rglob("*.py"), *(repo / "dashboard").rglob("*.py")]:
            self.assertNotIn("scanner_risk.ownership", p.read_text(errors="replace"), str(p))


if __name__ == "__main__":
    unittest.main()

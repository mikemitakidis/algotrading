"""test_m21_second_review.py: the findings of the second review of #56, at 20d83d8 (2 January 2027).

The first class shows each finding through interfaces that existed at 20d83d8; there every one of these tests fails. The rest tests the
corrections. M14's own drawdown protection is in test_m21_m14_drawdown_proposal.py. EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator as O  # noqa: E402
import test_m21_a50_protected_proposals as P  # noqa: E402
import test_m21_paper_h_day_rule as H  # noqa: E402
import test_m21_r56_corrections as R56  # noqa: E402

from bot.monitoring.checks import ALARM, CRITICAL, OK, WARN, CheckResult  # noqa: E402

UTC = timezone.utc


def loop_for(test, **kw):
    """(the helpers of R56.TheStop, a loop on the simulated broker under the paper account's name with a signed starting point)"""
    s = R56.TheStop("test_just_above_the_limit_is_no_stop")
    s.addCleanup = test.addCleanup
    return s, s.harness(**kw)


def waiting_entry(test, fill=0.0):
    """A loop whose purchase lies at the broker and waits for its price; ``fill`` of its one share are bought already."""
    _, h = loop_for(test)
    h.broker.slip_next_entry = 5.0                                                # the market jumped while it was on its way
    h.prices["AAA"] = 105.0
    h.loop._quote_block = lambda cand, now: (None, 100.0)
    h.tick(15)
    test.assertEqual(h.orders()[0]["state"], "SUBMITTED")
    if fill:
        part_fill(h, fill)
    return h


def entry_of(h):
    return next(o for o in h.broker._s["orders"] if o["kind"] == "entry")


def part_fill(h, qty, price=101.0):
    """The broker buys a part; the order goes on working for the rest."""
    o = entry_of(h)
    whole, o["qty"] = o["qty"], qty
    h.broker._fill(o, price)
    o.update(qty=whole, status="Submitted", filled=qty)


def position(h):
    return h.broker._s["positions"].get("AAA", {"qty": 0.0})["qty"]


def working(h, kind):
    return [o for o in h.broker._s["orders"] if o["kind"] == kind and o["status"] == "Submitted"]


def stop(test, h, value=80_000.0):
    R56.TheStop.value(None, h, value)
    return h.tick(15)


class TheFindings(unittest.TestCase):
    def test_1_a_waiting_purchase_is_withdrawn_after_the_stop(self):
        h = waiting_entry(self)
        self.assertTrue(stop(self, h)["entry_block"].startswith("risk_halt:"))
        h.prices["AAA"] = 100.0                                                   # now it could be bought
        h.tick(15)
        self.assertEqual((position(h), working(h, "entry")), (0.0, []))

    def test_1_a_partly_filled_purchase_is_ended_after_the_stop(self):
        h = waiting_entry(self, fill=0.4)
        stop(self, h)
        h.tick(15)
        self.assertEqual((working(h, "entry"), position(h)), ([], 0.0))

    def test_2_an_older_copy_of_the_journal_does_not_trade(self):
        s, h = loop_for(self)
        candidates, h.candidates = h.candidates, []
        s.tick(h, 100_000.0)
        shutil.copy(h.db, h.db + ".copy")
        self.assertTrue(s.tick(h, 80_000.0).startswith("risk_halt:"))
        shutil.copy(h.db + ".copy", h.db)                                         # the restore
        h.candidates = candidates
        for _ in range(2):
            s.restart(h)
            self.assertNotEqual(s.tick(h, 80_500.0 if _ else 99_000.0), "entered")

    def status(self, h, market_open=False, now=None):
        from tools.monitoring.run_checks import collect
        got = collect(journal_db=h if isinstance(h, str) else h.db, now=now or h.clock(), interval=timedelta(minutes=15), market_open=market_open, gateway_health=None, observations={})
        return next(r for r in got if r.check == "permanent_stop")

    def test_3_the_monitor_asks_the_record_not_the_last_scan(self):
        from bot.paper_loop_d2 import risk_halt
        s, h = loop_for(self)
        s.tick(h)
        with sqlite3.connect(h.db) as c:
            risk_halt.add(c, risk_halt.HALT, at_utc=h.clock().isoformat(), account=h.broker.account, data_source="ibkr_paper", why="test")
        self.assertEqual(self.status(h).status, ALARM)

    def test_3_nothing_to_read_or_old_readings_are_not_ok(self):
        s, h = loop_for(self)
        s.tick(h)
        now = h.clock()
        self.assertNotEqual(self.status(h.db + ".none", now=now).status, OK)
        self.assertNotEqual(self.status(h, market_open=True, now=now + timedelta(hours=3)).status, OK)

    def program(self):
        t = H.TheProgram("test_three_days")
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.register()
        t.live()
        return t

    def test_3_a_warning_counts_as_critical_only_from_the_moment_it_was(self):
        t = self.program()
        for at, severity, status in ((datetime(2027, 1, 19, 16, tzinfo=UTC), WARN, ALARM), (datetime(2027, 1, 20, 16, tzinfo=UTC), CRITICAL, ALARM), (datetime(2027, 1, 20, 17, tzinfo=UTC), CRITICAL, OK)):
            t.now = at
            t.mon.evaluate([CheckResult("disk_space", status, severity, "x")])
        t.now = datetime(2027, 1, 20, 22, tzinfo=UTC)
        t.mon.acknowledge(t.mon.open_alarms()[0].alarm_id, operator="Mike", reason="cleaned")
        self.assertRegex(t.go("judge")[1], r"2027-01-19  QUALIFIES .*\n2027-01-20  DOES NOT QUALIFY .*\n2027-01-21  QUALIFIES")

    def test_3_no_day_counts_until_the_stop_has_ended(self):
        from bot.paper_loop_d2 import risk_halt
        t = self.program()
        with t.j._tx() as c:
            risk_halt.add(c, risk_halt.HALT, at_utc="2027-01-19T16:00:07+00:00", account="DU1", data_source="ibkr_paper", why="drawdown_0.1000")
        self.assertEqual(t.go("judge")[1].count("  QUALIFIES"), 0)                 # also 20 and 21 January, whose scans look normal

    def page(self):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        return Q.D.HTML

    def test_3_the_page_does_not_call_unknown_zero_or_ok(self):
        page = self.page()
        self.assertNotIn(": '0.00%')", page)
        self.assertNotIn("snap.risk_status || 'ok'", page)

    def test_4_reaching_the_daily_loss_limit_blocks(self):
        class Q(P._Engine):
            patched = True
            addClassCleanup = classmethod(lambda cls, *a: self.addCleanup(*a))
        Q.setUpClass()
        self.assertEqual(Q().ask(Q.SET, realised_daily_loss=99.99)[0], "allow")
        self.assertEqual(Q().ask(Q.SET, realised_daily_loss=100.0), ("block", ("broker_daily_loss_exceeded",)))
        self.assertEqual(Q().ask(dict(Q.SET, **{"ibkr.max_daily_loss": 3000.0}), realised_daily_loss=3000.0)[0], "block")

    def test_4_a_day_at_the_daily_loss_limit_does_not_qualify(self):
        for code in ("broker_daily_loss_exceeded", "global_daily_loss_exceeded", "daily_loss_block_active"):
            c = H.cycles()
            c[9] = dict(c[9], reason="risk:risk_authority_block:" + code)
            self.assertNotEqual(H.judge(cycles=c)["verdict"], H.R.QUALIFIES, code)


if __name__ == "__main__":
    unittest.main()

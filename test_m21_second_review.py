"""test_m21_second_review.py: the findings of the second review of #56, at 20d83d8 (2 January 2027).

The first class shows each finding through interfaces that existed at 20d83d8; there every one of these tests fails. The rest tests the
corrections. M14's own drawdown protection is in test_m21_m14_drawdown_proposal.py. EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator as O  # noqa: E402
import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
import test_m21_a50_protected_proposals as P  # noqa: E402
import test_m21_paper_h_day_rule as H  # noqa: E402
import test_m21_r56_corrections as R56  # noqa: E402

from bot.monitoring.checks import ALARM, CRITICAL, OK, WARN, CheckResult  # noqa: E402
from bot.paper_loop_d2.broker_port import FlattenResult, OwnedTrade  # noqa: E402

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


class TheWithdrawal(unittest.TestCase):
    """1. A purchase that waits at the broker when trading has been stopped for good."""

    def row(self, h):
        return h.orders()[0]

    def test_nothing_bought(self):
        h = waiting_entry(self)
        r = stop(self, h)
        o = self.row(h)
        self.assertEqual((o["state"], r["withdrawn"], position(h), [x["status"] for x in h.broker._s["orders"]]), ("REJECTED", [o["client_ref"]], 0.0, ["Cancelled"] * 3))
        self.assertIn("withdrawn after the permanent stop", o["note"])
        self.assertEqual((h.outcomes(), h.tick(15)["entry_block"].split(":")[0], h.submits()), ([], "risk_halt", 1))

    def test_it_is_not_withdrawn_without_a_stop(self):
        h = waiting_entry(self)
        h.tick(15)
        self.assertEqual((self.row(h)["state"], len(working(h, "entry")), h.broker.calls.count("withdraw_entry")), ("SUBMITTED", 1, 0))

    def test_every_kind_of_stop_withdraws(self):
        from bot.paper_loop_d2 import risk_halt
        h = waiting_entry(self)                                                     # M14 or a wrong fill: written by somebody else
        h.loop.journal.stop_now(account=h.broker.account, data_source="ibkr_paper", why="m14:x", now=h.clock())
        h.tick(15)
        self.assertEqual(working(h, "entry"), [])
        h = waiting_entry(self)                                                     # the state is unknown: no signature
        with mock.patch.object(risk_halt, "signed", lambda *a, **k: False):
            h.tick(15)
        self.assertEqual(working(h, "entry"), [])

    def test_m14s_stop_becomes_the_loops_stop(self):
        s, h = loop_for(self)
        h.risk = (False, "risk_authority_block:drawdown_throttle_hit", "d")
        self.assertEqual(s.tick(h), "risk:risk_authority_block:drawdown_throttle_hit")
        self.assertEqual(s.kinds(h), ["BASELINE", "HALT"])
        h.risk = (True, "allow", "d")
        self.assertTrue(s.tick(h).startswith("risk_halt:m14:drawdown_throttle_hit"))
        h.risk = (False, "risk_authority_block:spread_too_wide", "d")
        s, h2 = loop_for(self)
        h2.risk = h.risk
        s.tick(h2)
        self.assertEqual(s.kinds(h2), ["BASELINE"])

    def test_bought_completely_before_the_cancellation_arrived(self):
        h = waiting_entry(self)
        h.broker.fill_during_withdrawal = 1.0
        stop(self, h)
        self.assertEqual((self.row(h)["state"], position(h), len(working(h, "take_profit")), len(working(h, "stop_loss"))), ("OPEN", 1.0, 1, 1))      # with both exits
        h.prices["AAA"] = 94.0
        self.assertEqual(h.tick(15)["closed"][0]["exit_reason"], "stop_loss")
        self.assertEqual(position(h), 0.0)

    def test_a_part_was_bought(self):
        for survive in (False, True):                                               # what the real gateway does with the exits is not measured: both
            for before, during in ((0.4, 0.0), (0.0, 0.4), (0.3, 0.1)):
                h = waiting_entry(self, fill=before)
                h.broker.exits_survive_withdrawal, h.broker.fill_during_withdrawal = survive, during
                stop(self, h)
                o, out = self.row(h), h.outcomes()
                self.assertEqual((o["state"], o["planned_qty"], out[0]["exit_reason"], position(h)), ("CLOSED", 1.0, "stopped_part_fill", 0.0), (survive, before, during))
                self.assertAlmostEqual(o["qty"], 0.4)
                self.assertAlmostEqual(sum(f["qty"] * (1 if f["side"] == "BUY" else -1) for f in h.broker._s["fills"]), 0.0)
                self.assertEqual([x for x in h.broker._s["orders"] if x["status"] == "Submitted"], [])
                h.prices["AAA"] = 120.0
                h.tick(15)
                self.assertEqual(position(h), 0.0)                                  # no exit is left that could open a short position

    def test_the_real_result_of_the_part_is_kept(self):
        h = waiting_entry(self, fill=0.4)                                           # bought at 101, sold at 105
        stop(self, h)
        out = h.outcomes()[0]
        self.assertAlmostEqual(out["gross_pnl"], 0.4 * 4.0)
        self.assertEqual((out["qty"], out["is_edge_outcome"], out["fees_final"]), (0.4, 1, 1))

    def test_a_purchase_in_two_steps_is_read_from_its_beginning(self):
        """Found while testing this: the look back began at the LAST step of a purchase. The closing then seemed larger than the purchase, and late fees were never settled."""
        h = waiting_entry(self, fill=0.3)
        h.broker.hold_commissions = True
        h.clock.advance(1)
        part_fill_more = entry_of(h)
        h.broker._fill(part_fill_more, 101.5, 0.1)
        h.broker.hold_commissions = True
        stop(self, h)
        self.assertEqual((self.row(h)["state"], h.outcomes()[0]["fees_final"]), ("CLOSED", 0))
        h.broker.release_commissions()
        h.tick(15)
        self.assertEqual(h.outcomes()[0]["fees_final"], 1)

    def test_with_the_kill_switch(self):
        """Nothing bought: withdrawn all the same, it only reduces risk. A part bought: its sale is forbidden now, so it keeps its exits and the operator is called AT ONCE."""
        h = waiting_entry(self)
        h.kill = True
        stop(self, h)
        self.assertEqual((self.row(h)["state"], working(h, "entry")), ("REJECTED", []))
        h = waiting_entry(self, fill=0.4)
        h.kill = True
        r = stop(self, h)
        self.assertEqual((self.row(h)["state"], len(working(h, "entry")), r["errors"]), ("NEEDS_REVIEW", 1, ["withdrawal_pending:AAA:partly_filled"]))
        with mock.patch.object(h.loop, "kill_switch_active", lambda: 1 / 0):          # unreadable counts as on
            h.tick(15)
        self.assertEqual(len(working(h, "entry")), 1)
        h.kill = False                                                              # the operator ends the kill switch: now it is brought to its end
        h.tick(15)
        self.assertEqual((self.row(h)["state"], position(h)), ("CLOSED", 0.0))

    def test_uncertainty_is_asked_again_and_then_reported(self):
        h = waiting_entry(self)
        h.broker.ignore_withdrawal = True
        r = stop(self, h)
        self.assertEqual((self.row(h)["state"], r["errors"]), ("SUBMITTED", ["withdrawal_pending:AAA:sent"]))
        h.tick(15), h.tick(15)
        self.assertEqual((self.row(h)["state"], h.broker.calls.count("withdrawal_sent")), ("SUBMITTED", 3))
        r = h.tick(15)
        self.assertEqual((self.row(h)["state"], r["review"][0]["reason"][:65]), ("NEEDS_REVIEW", "a purchase could not be withdrawn after the permanent stop (sent;"))
        h.broker.ignore_withdrawal = False                                          # and it goes on trying, but a person ends the review
        h.tick(15)
        self.assertEqual((self.row(h)["state"], working(h, "entry")), ("NEEDS_REVIEW", []))

    def test_an_incomplete_view_proves_nothing(self):
        h = waiting_entry(self)
        h.broker.incomplete_lookup = True
        stop(self, h)
        self.assertEqual((self.row(h)["state"], working(h, "entry")), ("SUBMITTED", []))
        h.broker.incomplete_lookup = False
        h.tick(15)
        self.assertEqual(self.row(h)["state"], "REJECTED")

    def test_two_steps_and_an_exit_during_the_time_stop(self):
        h = waiting_entry(self, fill=0.3)
        h.prices["AAA"], h.candidates = 100.0, []
        h.tick(15)
        self.assertEqual((self.row(h)["state"], position(h)), ("OPEN", 1.0))
        real = h.broker.positions

        def the_target_is_reached_right_now():
            h.prices["AAA"], h.broker.positions = 111.0, real
            return real()
        h.broker.positions = the_target_is_reached_right_now
        h.loop.config = dataclasses.replace(h.loop.config, max_hold_minutes=10)
        r = h.tick(15)
        self.assertEqual((r["closed"][0]["exit_reason"], r["review"], position(h)), ("take_profit", [], 0.0))

    def test_a_dead_purchase_with_a_living_exit_is_not_ended(self):
        """Nothing was bought, but a sell order still works: it would open a short position. Asked again, then the operator is called."""
        h = waiting_entry(self)
        real = h.broker.withdraw_entry

        def leaves_an_exit(trade, **k):
            r = real(trade, **k)
            next(o for o in h.broker._s["orders"] if o["kind"] == "stop_loss")["status"] = "Submitted"
            return r
        h.broker.withdraw_entry = leaves_an_exit
        for want in ("SUBMITTED", "SUBMITTED", "SUBMITTED", "NEEDS_REVIEW"):
            stop(self, h)
            self.assertEqual(self.row(h)["state"], want)

    def test_orders_that_contradict_each_other(self):
        h = waiting_entry(self)
        real = h.broker.lookup_order_ref
        h.broker.lookup_order_ref = lambda ref, since: (lambda lk: dataclasses.replace(lk, orders=[dataclasses.replace(o, account="OTHER") for o in lk.orders]))(real(ref, since))
        r = stop(self, h)
        self.assertEqual((self.row(h)["state"], r["review"][0]["reason"][:29]), ("NEEDS_REVIEW", "withdrawal: identity conflict"))

    def test_the_candidate_ledger_says_cancelled(self):
        import test_m21_1_wp7_ledger_wiring as WP7
        db = WP7.LedgerDB(self)
        h = WP7.with_ledger(self, D23.LoopHarness(self), db)
        h.broker.slip_next_entry, h.prices["AAA"] = 5.0, 105.0
        h.loop._quote_block = lambda cand, now: (None, 100.0)
        cid = WP7.cid_of(h, h.candidates[0])
        h.tick()
        h.loop.journal.stop_now(account=h.broker.account, data_source="simulated", why="test", now=h.clock())
        h.tick(15)
        self.assertEqual((self.row(h)["state"], db.terminal(cid)), ("REJECTED", "cancelled"))
        for report in db.report(h.db):
            self.assertTrue(report.ok, report)

    def test_half_an_answer_proves_nothing(self):
        """The list of orders shows a dead order, but the executions could not be read; or the order says 0.4 and no execution is there yet."""
        for change in (dict(complete=False, reasons=["executions_unavailable"]), dict(fills=[], filled=0.4)):
            h = waiting_entry(self, fill=0.4)
            real = h.broker.lookup_order_ref

            def half(ref, since):
                lk = real(ref, since)
                orders = [dataclasses.replace(o, filled=change.get("filled")) for o in lk.orders]
                return dataclasses.replace(lk, orders=orders, fills=[], **{k: v for k, v in change.items() if k in ("complete", "reasons")})
            h.broker.lookup_order_ref = half
            stop(self, h)
            self.assertEqual((self.row(h)["state"], position(h)), ("SUBMITTED", 0.4), change)
            h.broker.lookup_order_ref = real
            h.tick(15)
            self.assertEqual((self.row(h)["state"], position(h)), ("CLOSED", 0.0), change)

    def test_every_crash_and_lost_answer(self):
        """Before the broker is asked, after it has acted, and while the part is sold. A new program goes on with the same journal and broker."""
        def crash(*a, **k):
            raise KeyboardInterrupt
        for fill in (0.0, 0.4):
            h = waiting_entry(self, fill=fill)
            with mock.patch.object(h.broker, "withdraw_entry", crash), self.assertRaises(KeyboardInterrupt):
                stop(self, h)
            self.assertIsNotNone(self.row(h)["withdraw_requested_at_utc"])           # the wish was written down first
            self.end(h)
            h = waiting_entry(self, fill=fill)
            with mock.patch.object(h.broker, "lookup_order_ref", crash), self.assertRaises(KeyboardInterrupt):
                stop(self, h)
            self.assertEqual(working(h, "entry"), [])
            self.end(h)
            h = waiting_entry(self, fill=fill)
            h.broker.lose_withdrawal_ack = True
            stop(self, h)
            self.end(h)
        h = waiting_entry(self, fill=0.4)
        with mock.patch.object(h.broker, "flatten_owned", crash), self.assertRaises(KeyboardInterrupt):
            stop(self, h)
        self.assertEqual((self.row(h)["state"], self.row(h)["close_state"]), ("OPEN", "INTENT"))
        h.broker.calls.clear()
        R56.TheStop.restart(None, h)
        for _ in range(4):
            h.tick(15)
        self.assertEqual((self.row(h)["state"], h.broker.calls.count("close_placed")), ("NEEDS_REVIEW", 0))      # perhaps sold, perhaps not: never sent again
        h = waiting_entry(self, fill=0.4)
        h.broker.lose_flatten_ack = True
        stop(self, h)
        self.end(h)
        self.assertEqual(h.broker.calls.count("close_placed"), 1)

    def end(self, h):
        R56.TheStop.restart(None, h)
        h.tick(15)
        self.assertEqual((self.row(h)["state"] in ("REJECTED", "CLOSED"), position(h), [x for x in h.broker._s["orders"] if x["status"] == "Submitted"]), (True, 0.0, []))

    def test_a_wish_outlives_the_stop(self):
        """Asked for, not yet settled, and then the operator ends the stop: it is still brought to its end, by reading and not by a guess."""
        h = waiting_entry(self, fill=0.4)
        h.broker.incomplete_lookup = True
        stop(self, h)                                                               # cancelled, but nothing is proven yet
        with mock.patch.object(h.loop.journal, "risk_block", lambda **k: None):
            h.broker.incomplete_lookup, h.candidates = False, []
            h.tick(15)
        self.assertEqual((self.row(h)["state"], h.outcomes()[0]["exit_reason"], position(h)), ("CLOSED", "stopped_part_fill", 0.0))

    def test_an_order_of_which_nobody_knew_yet(self):
        """The program died between sending and writing: found by its reference, adopted and withdrawn in the same run."""
        s, h = loop_for(self)
        h.broker.slip_next_entry, h.prices["AAA"], h.broker.lose_ack_next_submit = 5.0, 105.0, True
        h.loop._quote_block = lambda cand, now: (None, 100.0)
        h.tick(15)
        self.assertEqual(self.row(h)["state"], "PENDING_SUBMIT")
        stop(self, h)
        self.assertEqual((self.row(h)["state"], working(h, "entry")), ("REJECTED", []))

    def test_an_entry_under_review_is_withdrawn_too(self):
        for fill, state in ((0.0, "NEEDS_REVIEW"), (0.4, "CLOSED")):
            h = waiting_entry(self, fill=fill)
            h.broker.ignore_withdrawal = True                                       # after 30 minutes it is withdrawn, and the broker does not do it
            for _ in range(6):
                h.tick(15)
            self.assertEqual(self.row(h)["state"], "NEEDS_REVIEW")
            h.broker.ignore_withdrawal = False
            stop(self, h)
            self.assertEqual((self.row(h)["state"], working(h, "entry"), position(h)), (state, [], 0.0), fill)

    def test_a_stop_in_the_same_run_as_the_timeout(self):
        h = waiting_entry(self, fill=0.4)
        h.clock.advance(45)
        stop(self, h)
        self.assertEqual((self.row(h)["state"], position(h)), ("CLOSED", 0.0))
        self.assertTrue(self.row(h)["withdraw_reason"].startswith("risk_halt:"))       # the stop is the reason, not the time

    def test_only_our_own(self):
        h = waiting_entry(self)
        theirs = h.broker.manual_order("AAA", "BUY", 1, price=90.0)
        stop(self, h)
        self.assertEqual((h.broker.order_by_perm(theirs)["status"], self.row(h)["state"]), ("Submitted", "REJECTED"))

    def test_a_part_that_cannot_be_sold_raises_an_alarm(self):
        from bot.monitoring.checks import check_unresolved_execution
        h = waiting_entry(self, fill=0.4)
        real, h.broker.flatten_owned = h.broker.flatten_owned, lambda t: FlattenResult(confirmed=False, close_placed=False, detail={"reason": "kill_switch_active"})
        for want in (OK, OK, OK, ALARM):
            stop(self, h)
            self.assertEqual(self.row(h)["state"], "OPEN")
            self.assertEqual(check_unresolved_execution(h.orders(), h.clock()).status, want)
        h.broker.flatten_owned = real
        h.tick(15)
        self.assertEqual((self.row(h)["state"], position(h)), ("CLOSED", 0.0))


class TheAdapter(unittest.TestCase):
    """1. The same at the gateway as far as it can be imitated. How the real one treats the exits after a part fill belongs to the first supervised trade."""
    REF = "M21L:j:x|AAA"

    def setUp(self):
        self.a = D23.D23IbkrAdapter("test_refuses_non_paper")
        self.a.setUp()
        self.addCleanup(self.a.doCleanups)

    def placed(self, **trade):
        b = self.a.adapter()
        self.w = self.a.w
        self.w.fill_market = False
        ack = b.submit_bracket(self.a.REQ)
        self.assertTrue(ack.accepted)
        t = dict(client_ref="c", order_ref=self.REF, symbol="AAA", con_id="111", account=D23.ACCT, direction="long", open_qty=1.0, leg_perm_ids=tuple(v.perm_id for v in ack.legs.values()),
                 exit_leg_perm_ids=(ack.legs["take_profit"].perm_id, ack.legs["stop_loss"].perm_id))
        return b, OwnedTrade(**dict(t, **trade))

    def states(self):
        return [t.orderStatus.status for t in self.w.trades]

    def buy(self, qty):
        p = self.w.placed[0]
        self.w.add_execution("AAA", 111, "BOT", qty, 101.0, ref=self.REF, perm=p.permId)
        self.w.trades[0].orderStatus.filled = qty

    def test_the_entry_and_then_its_exits(self):
        b, t = self.placed()
        r = b.withdraw_entry(t)
        self.assertEqual((r.sent, r.reason, self.states()), (True, "sent", ["Cancelled"] * 3))
        self.assertEqual(self.w.cancelled[0], self.w.placed[0].permId)               # the entry first
        self.assertEqual(b.withdraw_entry(t).sent, False)                           # a second time there is nothing to do

    def test_exits_that_a_dead_entry_left_behind(self):
        b, t = self.placed()
        self.w.trades[0].orderStatus.status = "Cancelled"
        self.assertEqual((b.withdraw_entry(t).sent, self.states()), (True, ["Cancelled"] * 3))
        b, t = self.placed()
        self.buy(0.4)
        self.w.trades[0].orderStatus = type(self.w.trades[0].orderStatus)(status="Cancelled", permId=self.w.placed[0].permId)      # no quantity, only the execution
        self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []))
        b, t = self.placed()
        self.w.trades[0].orderStatus.status = "Cancelled"
        self.w.placed[0].filledQuantity = 0.4                                       # something was bought after all: its exits stay
        self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []))

    def test_a_part_was_bought(self):
        b, t = self.placed()
        self.buy(0.4)
        self.assertEqual((b.withdraw_entry(t).sent, self.states()), (True, ["Cancelled", "PreSubmitted", "PreSubmitted"]))      # its exits are not touched here
        for how in ("asked", "kill", "kill_error"):
            b, t = self.placed()
            self.buy(0.4)
            if how != "asked":
                self.a.state["kill"] = True
            if how == "kill_error":
                b._kill = lambda: 1 / 0
            r = b.withdraw_entry(t, only_unfilled=how == "asked")
            self.assertEqual((r.sent, r.reason, self.w.cancelled), (False, "partly_filled", []), how)

    def test_bought_while_the_cancellation_was_on_its_way(self):
        b, t = self.placed()
        def fill():
            self.w.trades[0].orderStatus.status = "Filled"
            self.buy(1.0)
        self.w.on_cancel, self.w.cancel_ok = fill, False
        b.withdraw_entry(t)
        self.assertEqual(self.states(), ["Filled", "PreSubmitted", "PreSubmitted"])

    def test_the_kill_switch_does_not_keep_a_purchase_alive(self):
        b, t = self.placed()
        self.a.state["kill"] = True
        self.assertEqual((b.withdraw_entry(t).sent, self.states()), (True, ["Cancelled"] * 3))

    def test_only_the_paper_account_and_only_what_is_proven(self):
        for key, val in (("live", True), ("params", ("h", 4001, D23.ACCT, 1)), ("params", ("h", 4002, "OTHER", 1))):
            b, t = self.placed()
            self.a.state[key] = val
            self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []), key)
        b, t = self.placed()
        self.w.accounts = [D23.ACCT, "U7654321"]
        self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []))
        for bad in (dict(con_id="222"), dict(symbol="BBB"), dict(leg_perm_ids=("999",))):
            b, t = self.placed(**bad)
            self.assertEqual((b.withdraw_entry(t).reason, self.w.cancelled), ("the_waiting_order_is_not_proven_to_be_ours", []), bad)
        b, t = self.placed(order_ref="M21L:other")
        self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []))
        b, t = self.placed()
        self.w.trades[0].order.account = "DU0000009"
        self.assertEqual((b.withdraw_entry(t).sent, self.w.cancelled), (False, []))

    def test_a_lost_connection(self):
        b, t = self.placed()
        def lost():
            raise ConnectionError
        self.w.on_cancel = lost
        self.assertEqual(b.withdraw_entry(t).sent, None)
        b._ib_factory = lambda: 1 / 0
        self.assertEqual(b.withdraw_entry(t).sent, False)

    def test_how_much_was_bought_is_never_guessed(self):
        from types import SimpleNamespace as N
        f = D23.IbkrLoopBroker._filled
        for o, st, want in ((N(), N(), None), (N(), N(filled=0.0), None), (N(), N(filled=0.4), 0.4), (N(filledQuantity=0.0), N(filled=0.0), 0.0), (N(filledQuantity=1.7976931348623157e308), N(filled=0.0), None), (N(filledQuantity="x"), None, None),
                            (N(filledQuantity=0.5), N(filled=0.0), 0.5)):
            self.assertEqual(f(o, st), want, (o, st))


class TheReading(unittest.TestCase):
    """R56-1: the value must be of this account and of now."""

    def test_another_account_or_an_old_reading_is_none(self):
        for change, why in ((dict(account="DU999"), "reading_of_another_account"), (dict(data_source="simulated"), "reading_of_another_account"), (dict(as_of_utc="2027-01-01T00:00:00+00:00"), "reading_not_of_now"),
                            (dict(as_of_utc="2030-01-01T00:00:00+00:00"), "reading_not_of_now"), (dict(as_of_utc="2027-01-01T00:00:00"), "reading_without_a_usable_time"), (dict(as_of_utc=None), "reading_without_a_usable_time")):
            s, h = loop_for(self)
            s.value(h, 100_000.0)
            good = h.broker.account_snapshot
            h.broker.account_snapshot = lambda: dataclasses.replace(good(), **change)
            r = h.tick(15)
            self.assertEqual((r["entry_block"], r["errors"], h.submits()), ("equity_unavailable", ["equity_unavailable:" + why], 0), change)
            with sqlite3.connect(h.db) as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM paper_equity_snapshots").fetchone()[0], 0)


class TheWitness(unittest.TestCase):
    """2. A journal that is not the one that was there last."""

    def witness(self, h):
        return h.loop.journal.witness

    def running(self):
        s, h = loop_for(self)
        self.candidates, h.candidates = h.candidates, []
        s.tick(h, 100_000.0)
        return s, h

    def last(self, h):
        with sqlite3.connect(h.db) as c:
            return c.execute("SELECT why, peak FROM loop_risk_events ORDER BY n DESC LIMIT 1").fetchone()

    def test_the_normal_case_never_stops(self):
        s, h = self.running()
        for v in (101_000.0, 99_000.0, 102_000.0):
            s.restart(h)
            self.assertEqual(s.tick(h, v), "no_candidate")
        self.assertEqual(s.kinds(h), ["BASELINE"])
        self.assertFalse(Path(str(self.witness(h)) + ".history").exists())

    def test_what_is_found(self):
        from bot.paper_loop_d2.journal import LoopJournal
        for how, want in (("older", "older:it_was_stopped"), ("missing", "missing:state_unknown"), ("broken", "unreadable:state_unknown"), ("form", "unreadable:state_unknown"), ("new", "other:it_was_stopped")):
            s, h = self.running()
            shutil.copy(h.db, h.db + ".copy")
            s.tick(h, 80_000.0)
            w = self.witness(h)
            if how == "older":
                shutil.copy(h.db + ".copy", h.db)
            elif how == "missing":
                shutil.copy(h.db + ".copy", h.db)
                w.unlink()
            elif how == "broken":
                w.write_text("{")
            elif how == "form":
                w.write_text("{}")
            else:
                Path(h.db).unlink()
                LoopJournal(h.db)
            s.restart(h)
            if how != "new":
                broken = h.broker.account_snapshot
                h.broker.account_snapshot = lambda: 1 / 0                              # seen also when the account cannot be read
                self.assertTrue(s.tick(h).startswith("risk_halt"), how)
                h.broker.account_snapshot = broken
            s.value(h, 99_000.0)
            self.assertTrue(s.tick(h).startswith("risk_halt"), how)
            with sqlite3.connect(h.db) as c:
                self.assertIn("journal_not_the_latest:" + want, [r[0] for r in c.execute("SELECT why FROM loop_risk_events")])
            self.assertIsNone(self.last(h)[1])                                       # it was stopped, or nobody knows: then no highest value is handed on
            n = len(s.kinds(h))
            s.tick(h)
            self.assertEqual(len(s.kinds(h)), n)                                    # written once
            self.assertEqual(Path(str(w) + ".history").exists(), how != "missing")
            self.assertEqual(s.approve(h)[0], 0)
            h.candidates = self.candidates
            self.assertEqual(s.tick(h), "entered", how)

    def test_the_same_old_copy_twice(self):
        s, h = self.running()
        shutil.copy(h.db, h.db + ".copy")
        s.tick(h, 80_000.0)
        for _ in range(2):
            shutil.copy(h.db + ".copy", h.db)
            self.assertTrue(s.tick(h, 99_000.0).startswith("risk_halt:journal_not_the_latest:older"))
            self.assertEqual(s.approve(h)[0], 0)
            self.assertEqual(s.tick(h), "no_candidate")

    def test_orders_count_too(self):
        """The copy was made after the last reading of the day, but before the order."""
        s, h = self.running()
        h.candidates = self.candidates
        real = h.broker.submit_bracket
        h.broker.submit_bracket = lambda q: (shutil.copy(h.db, h.db + ".copy"), real(q))[1]
        self.assertEqual(s.tick(h), "entered")
        with sqlite3.connect(h.db + ".copy") as c:
            c.execute("DELETE FROM loop_orders")
        shutil.copy(h.db + ".copy", h.db)
        self.assertTrue(s.tick(h, 100_000.0).startswith("risk_halt:journal_not_the_latest:older"))

    def test_a_changed_journal(self):
        """Not an old copy, but the same file with something taken out of it: the stop, or an order from before."""
        for sql in ("DROP TRIGGER loop_risk_events_no_delete; DELETE FROM loop_risk_events WHERE kind='HALT'; UPDATE paper_equity_snapshots SET net_liquidation=net_liquidation", "DELETE FROM loop_orders WHERE client_ref='a'"):
            s, h = self.running()
            with sqlite3.connect(h.db) as c:
                for ref, at in (("a", "2026-01-01"), ("b", "2026-01-02")):
                    c.execute("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, updated_at_utc) VALUES (?,'k',?,'long',1,'CLOSED','ibkr_paper',?,?)", (ref, ref, at, at))
            if "HALT" in sql:
                h.loop.journal.stop_now(account=h.broker.account, data_source="ibkr_paper", why="test", now=h.clock())
            s.tick(h, 100_000.0)
            with contextlib.closing(sqlite3.connect(h.db)) as c:
                c.executescript(sql)
            self.assertTrue(s.tick(h, 100_000.0).startswith("risk_halt:journal_not_the_latest:older"), sql)

    def test_a_restore_does_not_lower_the_highest_value(self):
        s, h = self.running()
        shutil.copy(h.db, h.db + ".copy")
        for v in (104_000.0, 109_000.0, 100_000.0):
            s.tick(h, v)
        shutil.copy(h.db + ".copy", h.db)
        self.assertEqual(s.tool(h)[0], 2)                                           # the tool sees it too, and nothing can be signed yet
        s.tick(h, 100_000.0)
        self.assertEqual(self.last(h), ("journal_not_the_latest:older:it_was_running", 109_000.0))
        self.assertIn("highest value known then: 109000", s.tool(h)[1])
        self.assertEqual(s.approve(h, "--peak", "100000"), (2, "no text"))
        self.assertEqual(s.approve(h)[0], 0)
        self.assertEqual(s.tick(h, 98_200.0), "no_candidate")
        self.assertTrue(s.tick(h, 98_100.0).startswith("risk_halt:drawdown_0.1000"))

    def test_a_crash_between_journal_and_witness_is_harmless(self):
        from bot.paper_loop_d2 import stop_witness
        s, h = self.running()
        with mock.patch.object(stop_witness, "_write", side_effect=OSError("disk full")):
            self.assertNotEqual(s.tick(h, 99_000.0), "entered")
        self.assertEqual((s.tick(h, 98_000.0), s.kinds(h)), ("no_candidate", ["BASELINE"]))

    def test_a_lost_witness_is_not_replaced_in_silence(self):
        s, h = self.running()
        self.witness(h).unlink()
        h.loop.journal.note()
        self.assertFalse(self.witness(h).exists())
        h.broker.account_snapshot = lambda: 1 / 0
        s.tick(h)
        self.assertFalse(self.witness(h).exists())

    def test_a_signature_is_known_outside_at_once(self):
        from bot.paper_loop_d2 import stop_witness as W
        s, h = self.running()
        s.tick(h, 80_000.0)
        shutil.copy(h.db, h.db + ".copy")
        self.assertEqual(s.approve(h)[0], 0)
        shutil.copy(h.db + ".copy", h.db)                                           # before any new reading
        with contextlib.closing(sqlite3.connect(h.db)) as c:
            self.assertEqual(W.why_not_latest(c, self.witness(h)), "older")

    def test_it_holds_no_account(self):
        s, h = self.running()
        s.tick(h, 80_000.0)
        shutil.copy(h.db, h.db + ".x")
        self.assertNotIn(h.broker.account, self.witness(h).read_text())
        self.assertEqual(self.witness(h).stat().st_mode & 0o777, 0o600)

    def test_where_it_lies(self):
        from bot.paper_loop_d2 import stop_witness as W
        self.assertEqual(W.place(W.DATA / "paper_lifecycles.db"), Path("/var/lib/algo-trader/stop_witness/paper_lifecycles.db.json"))
        self.assertEqual(W.place("/x/y.db"), Path("/x/y.db.witness"))

    def test_a_simulation_has_none(self):
        h = D23.LoopHarness(self)
        h.tick()
        self.assertFalse(h.loop.journal.witness.exists())


class TheRestore(unittest.TestCase):
    """2. The backup tool: what it gives back does not trade."""

    def run_tool(self, *a):
        from tools.operations import backup as B
        o = io.StringIO()
        with contextlib.redirect_stdout(o), mock.patch.object(B, "RESERVE", 0):
            return B.main([*a]), o.getvalue()

    def test_from_backup_to_signature(self):
        s, h = loop_for(self)
        candidates, h.candidates = h.candidates, []
        s.tick(h, 100_000.0)
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        (t / "data").mkdir()
        shutil.copy(h.db, t / "data" / "paper_lifecycles.db")
        with contextlib.closing(sqlite3.connect(t / "data" / "signals.db")) as c, c:
            O.m14_starting_point(c, h.broker.account)
            c.execute("INSERT INTO m14_equity_readings VALUES ('a','2027-01-01T00:00:00+00:00',?,100000.0,'USD','ibkr_paper')", (h.broker.account,))
        args = ("--data", str(t / "data"), "--store", str(t / "store"))
        self.assertEqual(self.run_tool("create", *args)[0], 0)
        self.assertEqual(self.run_tool("drill", *args)[0], 0)
        rc, out = self.run_tool("restore", "--to", str(t / "new"), *args)
        self.assertEqual(rc, 0, out)
        self.assertIn("TRADING STAYS STOPPED with these files until the operator has signed (2 record(s) marked)", out)
        for f, table in (("paper_lifecycles.db", "loop_risk_events"), ("signals.db", "m14_risk_events")):
            with sqlite3.connect(t / "new" / f) as c:
                self.assertRegex(c.execute("SELECT why FROM %s ORDER BY n DESC LIMIT 1" % table).fetchone()[0], r"^restored_from_backup:\d{8}T\d{6}Z$")
        # Even without any witness, for example on a new server:
        h.loop.journal.witness.unlink()
        shutil.copy(t / "new" / "paper_lifecycles.db", h.db)
        s.restart(h)
        h.candidates = candidates
        self.assertTrue(s.tick(h, 100_000.0).startswith("risk_halt:restored_from_backup"))
        self.assertEqual(s.approve(h)[0], 0)
        self.assertEqual(s.tick(h), "entered")
        # The backup itself is as it was.
        self.assertEqual(self.run_tool("verify", *args)[0], 0)

    def test_a_backup_of_an_empty_journal(self):
        from bot.paper_loop_d2.journal import LoopJournal
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        (t / "data").mkdir()
        LoopJournal(str(t / "data" / "paper_lifecycles.db"))
        args = ("--data", str(t / "data"), "--store", str(t / "store"))
        self.run_tool("create", *args)
        self.assertIn("needs the operator's first starting point", self.run_tool("restore", "--to", str(t / "new"), *args)[1])


class TheStatus(unittest.TestCase):
    """3. The monitor and the days."""
    status = TheFindings.status
    program = TheFindings.program

    def test_every_state(self):
        s, h = loop_for(self, start=None)
        now = h.clock()
        empty = self.status(h)
        self.assertEqual((empty.status, empty.detail), ("UNKNOWN", "no reading of the account yet"))
        s.tick(h, 100_000.0)
        self.assertEqual(self.status(h).status, ALARM)                                # no signed starting point: it cannot trade
        s.approve(h)
        self.assertEqual(self.status(h).status, OK)
        now = h.clock()
        for market, minutes, want in ((True, 32, OK), (True, 33, "UNKNOWN"), (None, 33, "UNKNOWN"), (False, 6000, OK), (True, -6, "UNKNOWN"), (False, -6, "UNKNOWN")):
            self.assertEqual(self.status(h, market_open=market, now=now + timedelta(minutes=minutes)).status, want, (market, minutes))
        with mock.patch("bot.operator_approval.OPERATOR_KEY", ""):
            self.assertIn("starting_point_not_signed", self.status(h).detail)          # the monitor checks the signature as the loop does
        shutil.copy(h.db, h.db + ".copy")
        s.tick(h, 80_000.0)
        self.assertEqual(self.status(h).status, ALARM)
        shutil.copy(h.db + ".copy", h.db)
        self.assertEqual((self.status(h).status, "journal_not_the_latest:older" in self.status(h).detail), (ALARM, True))
        with sqlite3.connect(h.db) as c:
            c.execute("DROP TABLE loop_risk_events")
        self.assertEqual(self.status(h).status, "UNKNOWN")
        Path(h.db).write_bytes(b"no database at all, but long enough to be looked at" * 50)
        self.assertEqual(self.status(h).status, "UNKNOWN")

    def halt(self, t, at, kind="HALT", sign=True, db="paper_lifecycles.db"):
        from bot.paper_loop_d2 import risk_halt as R
        store = R.LOOP if db.startswith("paper") else R.M14
        with contextlib.closing(sqlite3.connect(t.data / db)) as c, c:
            c.executescript(R.SCHEMA if store is R.LOOP else R.M14_SCHEMA)
            kw = {}
            if kind == "RESET":
                last = c.execute("SELECT MAX(n) FROM " + store.events).fetchone()[0]
                n, text, sig = O.sign(store.step[kind], R.subject(journal_id=R.own_id(c, store), account="DU1", data_source="ibkr_paper", currency="USD", peak=90_000.0, before=last), who="operator" if sign else "somebody")
                kw = dict(currency="USD", peak=90_000.0, number=n, text=text, signature=sig)
            R.add(c, kind, at_utc=at, account="DU1", data_source="ibkr_paper", why="x", store=store, **kw)

    def verdicts(self, t):
        return re.findall(r"^2027-01-(\d\d)  (QUALIFIES|DOES NOT QUALIFY|UNKNOWN)", t.go("judge")[1], re.M)

    def test_the_whole_time_of_a_stop(self):
        O.install(self)
        Y, N = "QUALIFIES", "DOES NOT QUALIFY"
        for end, sign, want in (("2027-01-19T22:00:00+00:00", True, [N, N, Y]), ("2027-01-20T22:00:00+00:00", True, [N, N, N]), ("2027-01-19T20:59:00+00:00", True, [N, Y, Y]), ("2027-01-19T20:59:00+00:00", False, [N, N, N])):
            t = self.program()
            self.halt(t, "2027-01-19T16:00:07+00:00")
            self.halt(t, end, "RESET", sign)
            self.assertEqual([v for _, v in self.verdicts(t)], want, (end, sign))

    def test_m14s_own_stop_counts_as_well(self):
        O.install(self)
        t = self.program()
        t.signed_limit(100.0)
        self.halt(t, "2027-01-20T16:00:07+00:00", db="signals.db")
        self.assertEqual([v for _, v in self.verdicts(t)], ["QUALIFIES", "DOES NOT QUALIFY", "DOES NOT QUALIFY"])

    def trade(self, t, ref, opened, closed, entry=100.0, out=101.0, fees=(1.0, 1.0)):
        with contextlib.closing(sqlite3.connect(t.data / "paper_lifecycles.db")) as c, c:
            c.execute("INSERT INTO loop_orders (client_ref, cycle_key, symbol, direction, qty, state, data_source, planned_at_utc, updated_at_utc, entry_fill_price, exit_fill_price, entry_filled_at_utc, exit_filled_at_utc, entry_fees, exit_fees)"
                      " VALUES (?,'k',?,'long',1,'CLOSED','ibkr_paper','x','x',?,?,?,?,?,?)", (ref, ref, entry, out, opened, closed, *fees))

    def test_the_counts_begin_again_after_a_stop_and_the_history_stays(self):
        O.install(self)
        t = self.program()
        t.signed_limit(1000.0)
        self.halt(t, "2027-01-19T16:00:07+00:00")
        self.halt(t, "2027-01-19T20:30:00+00:00", "RESET")
        self.trade(t, "old", "2027-01-19T15:00:00+00:00", "2027-01-20T16:00:00+00:00")       # bought before the stop, sold after it
        self.trade(t, "new", "2027-01-20T15:00:00+00:00", "2027-01-20T17:00:00+00:00")
        o = t.go("judge")[1]
        self.assertIn("qualifying days: 2 of 20; unattended days in a row: 2 now, longest 2 of 10; completed trades: 1 of at least 5", o)
        self.assertIn("trades entered since 2027-01-19 21:00 UTC; the complete history, also from before a stop, stays in the journal and in the profit question (2 trades closed)", o)
        self.assertIn("profit question: 2 of 200 trades entered", o)

    def test_the_loss_of_the_day(self):
        row = {"date": "2027-01-20", "open": "09:30", "close": "16:00"}
        t0, t1 = datetime(2027, 1, 19, tzinfo=UTC), datetime(2027, 1, 20, 22, tzinfo=UTC)
        o = lambda out, **kw: dict(dict(state="CLOSED", direction="long", qty=1.0, entry_fill_price=100.0, exit_fill_price=out, entry_fees=1.0, exit_fees=1.0, entry_filled_at_utc="2027-01-20T15:00:00+00:00", exit_filled_at_utc="2027-01-20T17:00:00+00:00"), **kw)   # noqa: E731
        for orders, limits, want in (([], [], None), ([], [(t0, 10.0)], False), ([o(92.0)], [(t0, 10.0)], True), ([o(92.01)], [(t0, 10.0)], False), ([o(145.0, exit_filled_at_utc="2027-01-20T16:00:00+00:00"), o(50.0)], [(t0, 10.0)], False), ([o(50.0), o(140.0)], [(t0, 10.0)], True), ([o(92.0, exit_fees=None)], [(t0, 10.0)], None),
                                     ([o(92.0)], [], None), ([o(92.0)], [(t0, 50.0), (t1, 10.0)], False), ([o(108.0, direction="short")], [(t0, 10.0)], True), ([o(50.0, exit_filled_at_utc="2027-01-21T17:00:00+00:00")], [(t0, 10.0)], False), ([o(50.0, state="OPEN")], [(t0, 10.0)], False)):
            self.assertIs(H.R.loss_limit(orders, limits, row), want, (orders, limits))

    def test_a_day_at_the_limit_without_any_scan_that_says_so(self):
        t = self.program()
        t.signed_limit(10.0)
        self.trade(t, "a", "2027-01-20T15:00:00+00:00", "2027-01-20T16:00:00+00:00", out=92.0)
        o = t.go("judge")[1]
        self.assertRegex(o, r"2027-01-20  DOES NOT QUALIFY  the daily loss limit was reached")
        self.assertIn("qualifying days: 2 of 20; unattended days in a row: 1 now, longest 1 of 10", o)        # decided by the owner: the days before it stay, the row begins again
        t = self.program()
        with contextlib.closing(sqlite3.connect(t.data / "signals.db")) as c, c:
            c.execute("DROP TABLE risk_limit_changes")
        self.trade(t, "a", "2027-01-20T15:00:00+00:00", "2027-01-20T16:00:00+00:00")
        self.assertIn("2027-01-20  UNKNOWN           the loss of the day cannot be proven", t.go("judge")[1])      # no signed limit to compare with

    def test_the_owners_decision_about_the_twenty(self):
        """Issue #3, comment 8312965838 (2 January 2027): such a day does not count and ends the row; the days before it stay; nothing undoes it."""
        days = lambda text: [dict(d, loss_limit=x == "l") for d, x in zip(H.TheRun.days(None, text.replace("l", "f")), text)]      # noqa: E731
        for text, total, now, longest in (("q" * 8 + "l", 8, 0, 8), ("q" * 8 + "lq", 9, 1, 8), ("q" * 10 + "l" + "q" * 19, 29, 19, 19), ("l" + "q" * 20, 20, 20, 20), ("q" * 19 + "l", 19, 0, 19),
                                          ("q" * 8 + "h", 0, 0, 0), ("q" * 8 + "c", 0, 0, 0), ("q" * 8 + "lh", 0, 0, 0)):          # a permanent stop and a changed system still end both
            r = H.R.judge_run(days(text), H.RULE, 0)
            self.assertEqual((r["qualifying"], r["row_now"], r["in_a_row"]), (total, now, longest), text)
        self.assertFalse(hasattr(H.RULE, "daily_loss_restarts"))                              # decided: there is no switch for it
        self.assertEqual(H.R.registration(H.RULE, H.P.Plan(), {}, "c", H.date(2027, 1, 19))["rule"]["version"], 7)

    def test_the_report_shows_the_row_of_now(self):
        t = self.program()
        t.signed_limit(10.0)
        self.trade(t, "a", "2027-01-21T15:00:00+00:00", "2027-01-21T16:00:00+00:00", out=92.0)                # the last of the three days
        self.assertIn("qualifying days: 2 of 20; unattended days in a row: 0 now, longest 2 of 10", t.go("judge")[1])

    def test_an_alarm_without_its_history_is_unreadable(self):
        t = self.program()
        with contextlib.closing(sqlite3.connect(t.data / "monitor_alarms.db")) as c, c:
            c.execute("DROP TABLE monitor_events")
        self.assertEqual({v for _, v in self.verdicts(t)}, {"UNKNOWN"})


class TheLock(unittest.TestCase):
    """A50-12, found on 2 January 2027 while reading bot/paper_loop_d2/lock.py."""

    def setUp(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.path = d + "/loop.lock"

    def leave(self, pid, **more):
        Path(self.path).write_text(json.dumps(dict(pid=pid, started_at_utc="2027-01-01T00:00:00+00:00", **more)))

    def test_two_that_find_a_leftover_lock_do_not_both_get_it(self):
        from bot.paper_loop_d2.lock import CycleLock, LockHeld
        self.leave(999999999)
        first, second, got = CycleLock(self.path), CycleLock(self.path), []
        real = second._read

        def read_then_the_other_is_faster():
            data = real()
            if not got:
                got.append("first")
                try:
                    first.acquire()
                except LockHeld:
                    got.clear()
                    got.append("first refused")
            return data
        second._read = read_then_the_other_is_faster
        try:
            second.acquire()
            got.append("second")
        except LockHeld:
            pass
        self.assertNotEqual(got, ["first", "second"])
        self.assertEqual(len([g for g in got if g in ("first", "second")]), 1, got)

    def test_a_lock_that_is_just_being_written_is_not_taken_away(self):
        from bot.paper_loop_d2.lock import CycleLock, LockHeld
        one = CycleLock(self.path)
        seen = []

        def while_writing():
            try:
                CycleLock(self.path).acquire()
                seen.append("taken")
            except LockHeld:
                seen.append("held")
            return b"{}"
        one._payload_bytes = while_writing
        one.acquire()
        self.assertEqual(seen, ["held"])

    def test_the_number_of_a_dead_process_that_now_belongs_to_another(self):
        """After a crash or a restart of the server the number in the file can belong to any program that lives for months."""
        from bot.paper_loop_d2.lock import CycleLock, LockHeld
        other = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (other.kill(), other.wait()))
        self.leave(other.pid, process="boot-of-last-week:12345")
        CycleLock(self.path).acquire().release()
        mine = CycleLock(self.path)
        mine.acquire()
        self.assertRegex(json.loads(Path(self.path).read_text())["process"], r"^[0-9a-f-]{36}:\d+$")
        with self.assertRaises(LockHeld):                                           # a living holder is still respected
            CycleLock(self.path).acquire()
        mine.release()
        self.leave(other.pid)                                                       # a file of the earlier version: no more is known, so it is respected
        with self.assertRaises(LockHeld):
            CycleLock(self.path).acquire()

    def test_it_is_free_again(self):
        from bot.paper_loop_d2.lock import CycleLock
        for _ in range(3):
            with CycleLock(self.path):
                pass
        code = "import os,sys; sys.path.insert(0, %r)\nfrom bot.paper_loop_d2.lock import CycleLock\nCycleLock(%r).acquire(); os._exit(9)" % (str(Path(__file__).resolve().parent), self.path)
        self.assertEqual(subprocess.run([sys.executable, "-c", code]).returncode, 9)   # died while holding it
        CycleLock(self.path).acquire().release()


class ThePage(unittest.TestCase):
    """What nobody has measured is called unknown. The real page runs in node."""

    def show(self, state=None, scopes=None):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        answers = {"/api/portfolio-risk/state": state or {}, "/api/risk-authority/scopes": {"scopes": scopes or {}}}
        js = P.page_js(Q.D.HTML, answers) + """
;(async function(){ var wait = function(){ return new Promise(function(r){ setTimeout(r, 20); }); };
  loadRisk(); await wait(); loadRiskAuthority(); await wait(); var out = {}; Object.keys(els).forEach(function(k){ out[k] = els[k].innerHTML || els[k].textContent; }); console.log(JSON.stringify(out)); })();
"""
        r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return {k: re.sub(r"<[^>]*>", "", str(v)) for k, v in json.loads(r.stdout.splitlines()[-1]).items()}

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_an_empty_or_old_answer_is_unknown(self):
        old = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
        for state, banner in (({}, "Risk Status: UNKNOWN (no snapshot)"), (dict(latest_snapshot=dict(id=1, risk_status="ok", created_at=old, policy_json="{}")), "Risk Status: UNKNOWN (last snapshot: %s)" % old),
                              (dict(latest_snapshot=dict(id=1, risk_status=None, created_at=datetime.now(UTC).isoformat(), policy_json="{}")), "UNKNOWN"), (dict(latest_snapshot=dict(id=1, risk_status="ok", policy_json="{}")), "UNKNOWN (last snapshot: no time)")):
            p = self.show(state)
            self.assertIn(banner, p["riskBanner"])
            self.assertEqual((p["rKillSwitch"], p["rLossStreak"], p["rDailyLossBlock"][:7]), ("unknown", "unknown", "unknown"))
        self.assertIn("unknown", p["rSnapshot"].split("Portfolio")[1][:12])

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_known_values_are_shown(self):
        now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
        p = self.show(dict(latest_snapshot=dict(id=1, risk_status="ok", created_at=now, portfolio_value=0, policy_json="{}"), kill_switch=dict(active=False), persistent_state=dict(consecutive_losses=0),
                           daily_state=dict(daily_pnl_available=1, realised_pnl_pct=0.0, daily_loss_block_active=0)))
        self.assertEqual((p["riskBanner"], p["rKillSwitch"], str(p["rLossStreak"]), p["rDailyLossBlock"], p["rDailyPnl"]), ("Risk Status: OK", "INACTIVE", "0", "No block active", "0.00%"))
        self.assertIn("$0", p["rSnapshot"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_the_drawdown_of_each_scope(self):
        zero = dict(pnl_status="absent", realised_daily_loss=0.0, exposure_status="absent", open_positions=0, capital_deployed=0.0, exposure_fresh_reads_count=0)
        for sv, want in ((dict(drawdown_from_peak=0.0), "Drawdown: unknown"), (dict(drawdown_from_peak=0.0, drawdown_status="known"), "Drawdown: 0.00%"), (dict(drawdown_from_peak=None, drawdown_status="known"), "Drawdown: unknown"),
                         (dict(drawdown_from_peak=0.0312, drawdown_status="known"), "Drawdown: 3.12%"), (dict(drawdown_from_peak=0.2, drawdown_status="stopped", drawdown_why="risk_halt:x"), "Drawdown: STOPPED 20.00% risk_halt:x"),
                         (dict(drawdown_from_peak=None, drawdown_status="unknown", drawdown_why="no reading"), "Drawdown: unknown (no reading)")):
            text = self.show(scopes={"ibkr_paper": dict(zero, **sv)})["raScopes"].split("ibkr_paper")[1].split("etoro_real")[0]
            self.assertIn(want, text)
            for word in ("Realised loss: unknown", "Open positions: unknown", "Capital deployed: unknown"):
                self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()

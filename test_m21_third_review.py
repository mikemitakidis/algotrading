"""test_m21_third_review.py: the findings of the third review of #56, at 6b1880a (2 January 2027): R56-9, R56-10, R56-11.

``TheFindings`` shows each finding through interfaces that existed at 6b1880a; there every one of these tests fails. The rest tests the
corrections. What M14 itself has to do is in test_m21_m14_drawdown_proposal.py (``InsideTheThirdReview``).
EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS. Every account number, key and amount is invented.
"""
from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator as O  # noqa: E402
import test_m21_paper_h_day_rule as H  # noqa: E402
import test_m21_r56_corrections as R56  # noqa: E402
import test_m21_second_review as S2  # noqa: E402
from test_m21_second_review import loop_for, position, waiting_entry, working  # noqa: E402

from bot.monitoring.checks import ALARM, CRITICAL, OK, UNKNOWN, check_unresolved_execution  # noqa: E402
from bot.paper_loop_d2.broker_port import BrokerUnavailable  # noqa: E402

UTC = timezone.utc
ROW = {"date": "2027-01-20", "open": "09:30", "close": "16:00"}


def no_reading(h):
    def fail():
        raise BrokerUnavailable("no account value")
    h.broker.account_snapshot = fail


def old_reading(h):
    import dataclasses
    now = h.broker.account_snapshot()
    h.broker.account_snapshot = lambda: dataclasses.replace(now, as_of_utc=(h.clock() - timedelta(minutes=30)).isoformat())


def lost_exits(h):
    """Bought completely while the cancellation was on its way, and the exits went with the cancellation."""
    h.broker.fill_during_withdrawal = 1.0
    real = h.broker.withdraw_entry

    def withdraw(*a, **kw):
        got = real(*a, **kw)
        for o in h.broker._s["orders"]:
            if o["kind"] in ("take_profit", "stop_loss") and o["status"] == "Submitted":
                o["status"] = "Cancelled"
        return got
    h.broker.withdraw_entry = withdraw


class TheFindings(unittest.TestCase):
    """Red at 6b1880a."""

    def test_r56_9_no_current_account_value(self):
        for unknown in (no_reading, old_reading):
            h = waiting_entry(self)
            unknown(h)
            h.tick(15)
            self.assertEqual((working(h, "entry"), position(h)), ([], 0.0), unknown.__name__)

    def test_r56_9_a_part_was_bought_and_the_account_value_is_unknown(self):
        h = waiting_entry(self, fill=0.4)
        no_reading(h)
        h.tick(15)
        self.assertEqual((working(h, "entry"), position(h)), ([], 0.0))

    def test_r56_9_m14_refuses_while_nobody_asks_for_a_new_trade(self):
        """max_open_trades ends the run before M14 is asked, so its answer was never heard."""
        for why in ("drawdown_throttle_hit", "drawdown_unknown", "exposure_stale", "daily_pnl_unknown", "broker_daily_loss_exceeded", "global_kill"):
            h = waiting_entry(self)
            h.risk = (False, "risk_authority_block:" + why, "d")
            h.tick(15)
            self.assertEqual(working(h, "entry"), [], why)

    def test_r56_9_m14s_stop_is_taken_over_in_the_same_run(self):
        s, _ = loop_for(self)
        h = waiting_entry(self)
        h.risk = (False, "risk_authority_block:drawdown_throttle_hit", "d")
        h.tick(15)
        self.assertEqual((s.kinds(h), working(h, "entry")), (["BASELINE", "HALT"], []))

    def test_r56_9_the_operator_has_taken_the_permission_back(self):
        for change in (dict(kill=True), dict(d0=(False, "revoked"))):
            h = waiting_entry(self)
            for k, v in change.items():
                setattr(h, k, v)
            h.tick(15)
            self.assertEqual(working(h, "entry"), [], change)

    def test_protective_exits_a_complete_purchase_without_exits(self):
        h = waiting_entry(self)
        lost_exits(h)
        S2.stop(self, h)
        self.assertEqual(position(h), 0.0)                                          # it was left open, without any protection

    def trade(self, out, at, **kw):
        return dict(dict(state="CLOSED", direction="long", qty=1.0, entry_fill_price=100.0, exit_fill_price=out, entry_fees=1.0, exit_fees=1.0, entry_filled_at_utc="2027-01-20T15:00:00+00:00",
                         exit_filled_at_utc="2027-01-20T%s:00+00:00" % at), **kw)

    def test_r56_10_a_later_gain_does_not_undo_the_loss(self):
        limits = [(datetime(2027, 1, 19, tzinfo=UTC), 10.0)]
        self.assertIs(H.R.loss_limit([self.trade(50.0, "16:00"), self.trade(200.0, "17:00")], limits, ROW), True)
        self.assertIs(H.R.loss_limit([self.trade(200.0, "17:00"), self.trade(50.0, "16:00")], limits, ROW), True)       # whatever the order of the rows

    def test_r56_10_the_limit_that_held_at_that_time(self):
        """Lost 52 at 16:00 under a limit of 50; raised to 1000 at 17:00."""
        limits = [(datetime(2027, 1, 19, tzinfo=UTC), 50.0), (datetime(2027, 1, 20, 17, tzinfo=UTC), 1000.0)]
        self.assertIs(H.R.loss_limit([self.trade(50.0, "16:00")], limits, ROW), True)

    def test_r56_10_no_evidence_of_m14_is_no_qualifying_day(self):
        t = S2.TheFindings.program(self)
        with contextlib.closing(sqlite3.connect(t.data / "signals.db")) as c, c:
            c.execute("DROP TABLE IF EXISTS daily_state_per_broker")
        self.assertNotIn("  QUALIFIES", t.go("judge")[1])

    def test_r56_11_the_account_is_worth_nothing(self):
        for v in (0.0, -5.0):
            s, h = loop_for(self)
            s.tick(h, v)
            self.assertEqual(s.kinds(h), ["BASELINE", "HALT"], v)
            s.restart(h)
            self.assertTrue(s.tick(h, 100_000.0).startswith("risk_halt:"), v)         # a recovery ends nothing
            self.assertEqual(h.submits(), 0)

    def adapter(self, *values):
        import test_m21_1extra_d2_3_learning_loop as D23
        t = next(c for c in vars(D23).values() if isinstance(c, type) and "REQ" in vars(c))("test_refuses_non_paper")
        b = t.adapter()
        t.w.account_values = [D23.FakeIBValue(account=D23.ACCT, tag="NetLiquidation", value=v, currency=c) for v, c in values]
        return b

    def test_r56_11_the_adapter_hands_on_what_is_known(self):
        for v in ("0", "-5.5"):
            self.assertEqual(self.adapter((v, "USD")).account_snapshot().net_liquidation, float(v))

    def test_truth_two_values_are_no_value(self):
        """M14 refuses two different values. The loop took the first one."""
        with self.assertRaises(BrokerUnavailable):
            self.adapter(("100000", "USD"), ("90000", "EUR")).account_snapshot()


if __name__ == "__main__":
    unittest.main()

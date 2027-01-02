"""test_m21_paper_f_monitoring_sources.py: M21 A14 / RD-12 (a) and (b), the two monitoring gaps.

(a) Broker-side duplicate orders: the reader (against fakes and against ib_insync's real
    request/response code) and the leg-aware comparison with the loop journal.
(b) Data freshness from the states the loop saved with its newest scan.

EVIDENCE CLASS: OFFLINE SIMULATION. No gateway is contacted. The real-gateway tests are B6
and C7 in docs/runbooks/paper/IBKR_PAPER_gateway_acceptance_tests.md.
"""
from __future__ import annotations

import ast
import io
import itertools
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

REPO = Path(__file__).resolve().parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
import test_m21_paper_e2e_ibkr_paper as E2E  # noqa: E402
from bot.monitoring.broker_orders import (  # noqa: E402
    BrokerOrdersReading, BrokerOrdersUnavailable, check_broker_orders)
from bot.monitoring.checks import ALARM, CRITICAL, OK, UNKNOWN, check_data_freshness  # noqa: E402
from bot.monitoring.data_states import read_states  # noqa: E402
from bot.paper_loop_d2.broker_port import OrderView, flatten_ref  # noqa: E402
from bot.paper_loop_d2.journal import LoopJournal  # noqa: E402
from tools.monitoring import broker_orders_reader as BR  # noqa: E402
from tools.monitoring import run_checks as RC  # noqa: E402
from tools.monitoring.broker_orders_reader import BrokerOrdersReader  # noqa: E402
from tools.paper_loop import loop_journal_setup as JS  # noqa: E402
from tools.signal_scoring.evidence import cycle_data_states  # noqa: E402

ACCT = "DU0000001"
NOW = datetime(2026, 12, 29, 16, 0, tzinfo=timezone.utc)
HEALTH = dict(E2E.HEALTHY)
REF = "M21L:j:20261229T1545|AAA"


def row(state="OPEN", ref=REF, symbol="AAA", updated=None, **kw):
    r = dict(client_ref="c-" + ref, order_ref=ref, symbol=symbol, direction="long", qty=10, state=state,
             con_id="111", broker_perm_id="1", tp_perm_id="2", sl_perm_id="3", flatten_perm_id=None,
             updated_at_utc=(updated or NOW - timedelta(hours=1)).isoformat())
    r.update(kw)
    return r


def order(perm, side="SELL", kind="LMT", ref=REF, symbol="AAA", con="111", **kw):
    d = dict(order_id=str(100 + int(perm or 0)), symbol=symbol, side=side, qty=10.0, status="Submitted",
             order_ref=ref, perm_id=perm, con_id=con, account=ACCT, order_type=kind)
    d.update(kw)
    return OrderView(**d)


ENTRY, TP, SL = order("1", "BUY", "LMT"), order("2", "SELL", "LMT"), order("3", "SELL", "STP")


def reading(*orders, at=NOW, filled=None):
    return BrokerOrdersReading(ACCT, at.isoformat(), tuple(orders), filled or {})


def check(rows, *orders, at=NOW, filled=None, **kw):
    return check_broker_orders(rows, reading(*orders, at=at, filled=filled), now=NOW, **kw)


# ─── the comparison ─────────────────────────────────────────────────────────
class LegAwareCheck(unittest.TestCase):
    def expect(self, r, status, *needles):
        self.assertEqual((r.check, r.status, r.severity), ("duplicate_orders_broker", status, CRITICAL), r)
        for n in needles:
            self.assertIn(n, r.detail)

    def test_a_normal_bracket_is_not_a_duplicate(self):
        self.expect(check([row("SUBMITTED")], ENTRY, TP, SL), OK, "3 working order(s)")
        self.expect(check([row()], TP, SL), OK, "2 working order(s)")
        self.expect(check([row()]), OK, "0 working")

    def test_legs_are_told_apart_without_recorded_ids(self):
        r = row(broker_perm_id=None, tp_perm_id=None, sl_perm_id=None)
        self.expect(check([r], ENTRY, TP, SL), OK)
        self.expect(check([r], ENTRY, TP, SL, order("9", "BUY", "LMT")), ALARM, "claim leg entry")

    def test_two_orders_for_one_leg(self):
        for extra, leg in ((order("9", "BUY", "LMT"), "entry"), (order("9", "SELL", "LMT"), "take_profit"),
                           (order("9", "SELL", "STP"), "stop_loss"), (order("9", "SELL", "STP LMT"), "stop_loss")):
            with self.subTest(leg=leg):
                self.expect(check([row("SUBMITTED")], ENTRY, TP, SL, extra), ALARM, "claim leg " + leg)

    def test_the_same_order_listed_twice_is_one_order(self):
        self.expect(check([row()], TP, SL, TP), OK, "2 working order(s)")

    def test_short_trade(self):
        r = row("SUBMITTED", direction="short")
        self.expect(check([r], order("1", "SELL", "LMT"), order("2", "BUY", "LMT"), order("3", "BUY", "STP")), OK)

    def test_leg_that_cannot_be_told_is_unknown(self):
        self.expect(check([row()], TP, SL, order("9", "SELL", "TRAIL")), UNKNOWN, "cannot be told")

    def test_an_alarm_is_not_hidden_by_an_unknown(self):
        self.expect(check([row()], TP, SL, order("9", "SELL", "TRAIL"), order("8", "SELL", "LMT")), ALARM,
                    "claim leg take_profit", "cannot be told")

    def test_contradicting_identity(self):
        for o in (order("2", ref="M21L:j:other"), order("2", symbol="BBB"), order("2", con="999")):
            with self.subTest(o=o):
                self.expect(check([row()], o, SL), ALARM)

    def test_working_order_of_a_finished_trade(self):
        for state in ("CLOSED", "REJECTED", "NOT_SUBMITTED"):
            self.expect(check([row(state)], SL), ALARM, "1 working order(s) for a %s trade" % state)
        for age in (timedelta(minutes=1), -timedelta(seconds=20)):          # the loop is still cancelling it
            self.expect(check([row("CLOSED", updated=NOW - age)], SL), UNKNOWN, "just finished")
        self.expect(check([row("CLOSED", updated=NOW - timedelta(minutes=6))], SL), ALARM)
        self.expect(check([row("CLOSED", updated_at_utc="garbage")], SL), ALARM)
        self.expect(check([row("CLOSED")]), OK)

    def test_close_order(self):
        flat = order("7", "SELL", "MKT", ref=flatten_ref(REF))
        self.expect(check([row()], flat), OK)
        self.expect(check([row()], flat, order("8", "SELL", "MKT", ref=flatten_ref(REF))), ALARM, "claim leg flatten")
        self.expect(check([row()], flat, ENTRY), ALARM, "entry and close orders")

    def test_orders_nobody_knows(self):
        self.expect(check([row()], TP, SL, order("9", ref="M21L:other:x")), ALARM, "unknown to this journal")
        self.expect(check([row()], TP, SL, order("9", ref=None)), ALARM, "not placed by the loop")
        self.expect(check([row()], TP, SL, order("9", ref="manual", order_id=None)), ALARM, "of another client")
        self.expect(check([], TP), ALARM, "unknown to this journal")
        self.expect(check([row(order_ref=None)], TP), ALARM)

    def test_a_reference_that_only_starts_like_ours_is_unknown_to_us(self):
        self.expect(check([row()], TP, SL, order("9", ref=REF + "0")), ALARM, "unknown to this journal")

    def test_several_trades(self):
        ref2 = "M21L:j:20261229T1545|BBB"
        r2 = row(ref=ref2, symbol="BBB", con_id="222", broker_perm_id="4", tp_perm_id="5", sl_perm_id="6")
        two = [order("5", ref=ref2, symbol="BBB", con="222"), order("6", "SELL", "STP", ref=ref2, symbol="BBB", con="222")]
        self.expect(check([row(), r2], TP, SL, *two), OK, "4 working")
        self.expect(check([row(), r2], TP, SL, *two, order("9", "SELL", "STP", ref=ref2, symbol="BBB", con="222")), ALARM, ref2)

    def test_reading_missing_or_not_current(self):
        self.expect(check_broker_orders([], None, now=NOW, unavailable="gateway_not_ready"), UNKNOWN, "gateway_not_ready")
        self.expect(check([row()], TP, SL, at=NOW - timedelta(minutes=3)), UNKNOWN, "not current")
        self.expect(check([row()], TP, SL, at=NOW + timedelta(minutes=3)), UNKNOWN, "not current")
        self.expect(check_broker_orders([], BrokerOrdersReading(ACCT, "junk", ()), now=NOW), UNKNOWN)
        self.expect(check([row()], order(None)), UNKNOWN, "permanent id")

    def test_no_account_id_in_any_message(self):
        r = check([row()], order("2", symbol="BBB", account="DU7654321"))
        self.assertEqual(r.status, ALARM)
        self.assertNotIn("DU", r.detail)


    # Review of PR #42, finding A: two different orders under one permanent id.
    def test_contradictory_records_of_one_id_alarm_in_every_order(self):
        for kw in (dict(symbol="BBB"), dict(con="999"), dict(side="BUY"), dict(kind="STP"), dict(qty=5.0), dict(ref=None), dict(ref="M21L:x"),
                   dict(order_id="77"), dict(account="DU7654321"), dict(parent_id="5")):
            other, seen = order("2", **kw), set()
            for p in itertools.permutations((TP, other, SL)):
                r = check([row()], *p)
                self.expect(r, ALARM, "different orders under one permanent id (1)")
                seen.add(r.detail)
            self.assertEqual(len(seen), 1, "the message depends on the order of the input")

    def test_a_status_change_between_two_listings_is_one_order(self):
        for p in itertools.permutations((TP, order("2", status="PreSubmitted"), SL)):
            self.expect(check([row()], *p), OK, "2 working order(s)")

    # Finding B: the journal's leg against the broker's own evidence.
    def test_recorded_leg_must_fit_the_brokers_side_and_type(self):
        self.expect(check([row("SUBMITTED")], ENTRY, order("2", side="BUY", kind="MKT"), SL), ALARM, "take_profit order is on the wrong side",
                    "take_profit order has the wrong type")
        for legs in ((order("1", "SELL", "LMT"), TP, SL), (order("1", "BUY", "MKT"), TP, SL), (ENTRY, order("2", "BUY", "LMT"), SL),
                     (ENTRY, order("2", "SELL", "STP"), SL), (ENTRY, order("2", "SELL", "MKT"), SL), (ENTRY, TP, order("3", "BUY", "STP")),
                     (ENTRY, TP, order("3", "SELL", "LMT")), (ENTRY, TP, order("3", "SELL", "TRAIL")), (ENTRY, TP, order("3", "SELL", None))):
            with self.subTest(legs=legs):
                self.expect(check([row("SUBMITTED")], *legs), ALARM)
                flip = [order(o.perm_id, "BUY" if o.side == "SELL" else "SELL", o.order_type) for o in legs]
                self.expect(check([row("SUBMITTED", direction="short")], *flip), ALARM)
        for kind in ("STP LMT", "stp"):
            self.expect(check([row()], TP, order("3", "SELL", kind)), OK)

    def test_close_order_must_fit_too(self):
        f = flatten_ref(REF)
        self.expect(check([row()], order("7", "BUY", "MKT", ref=f)), ALARM, "flatten order is on the wrong side")
        self.expect(check([row()], order("7", "SELL", "LMT", ref=f)), ALARM, "wrong type")
        self.expect(check([row(flatten_perm_id="8")], order("7", "SELL", "MKT", ref=f)), ALARM, "not the recorded one")
        self.expect(check([row(flatten_perm_id="7")], order("7", "SELL", "MKT", ref=REF)), ALARM, "another leg's reference")
        self.expect(check([row()], order("2", ref=f), SL), ALARM, "another leg's reference")
        self.expect(check([row(flatten_perm_id="7")], order("7", "SELL", "MKT", ref=f)), OK)

    def test_another_order_cannot_stand_in_for_a_recorded_leg(self):
        for o, leg in ((order("9", "SELL", "LMT"), "take_profit"), (order("9", "SELL", "STP"), "stop_loss"), (order("9", "BUY", "LMT"), "entry")):
            self.expect(check([row()], o), ALARM, "%s order is not the recorded one" % leg)
        self.expect(check([row(tp_perm_id=None)], order("9", "SELL", "LMT"), SL), OK)          # the id was never recorded
        self.expect(check([row()], order("2", ref=None), SL), OK)                              # the recorded id alone identifies it
        self.expect(check([row(flatten_perm_id="7")], order("7", "SELL", "MKT", ref=None)), OK)

    def test_one_order_of_two_trades(self):
        for a, b in ((row(), row(ref=REF + "b")), (row(ref=REF + "b"), row())):
            self.expect(check([a, b], order("2", ref=None)), ALARM, "also belongs to another trade")

    def test_quantity(self):
        for o in (order("1", "BUY", "LMT", qty=11.0), order("2", qty=11.0), order("3", "SELL", "STP", qty=1000.0),
                  order("7", "SELL", "MKT", ref=flatten_ref(REF), qty=11.0)):
            self.expect(check([row()], o), ALARM, "larger than the trade")
        self.expect(check([row()], order("7", "SELL", "MKT", ref=flatten_ref(REF), qty=4.0)), OK)          # closes what is left
        self.expect(check([row()], TP, order("3", "SELL", "STP", qty=1.0)), UNKNOWN, "stop_loss order is smaller")
        self.expect(check([row()], order("2", qty=6.0), SL), UNKNOWN, "take_profit order is smaller")
        self.expect(check([row("SUBMITTED")], order("1", "BUY", "LMT", qty=6.0), TP, SL, filled={"2": 4.0, "3": 4.0}), UNKNOWN, "entry order is smaller")
        for q in (None, 0, "x", float("nan")):
            self.expect(check([row(qty=q)], TP, SL), UNKNOWN, "cannot be compared")
        self.expect(check([row()], order("2", qty=None), SL), UNKNOWN, "cannot be compared")
        self.expect(check([row()], order("2", qty=float("nan")), SL), UNKNOWN, "cannot be compared")

    def test_legitimate_partial_fills(self):
        self.expect(check([row("SUBMITTED")], ENTRY, TP, SL, filled={"1": 4.0}), OK)                       # entry filling
        sl6 = order("3", "SELL", "STP", qty=6.0)
        self.expect(check([row()], TP, sl6, filled={"2": 4.0}), OK)                                        # take-profit filling
        self.expect(check([row()], order("2", qty=7.0), SL, filled={"3": 3.0}), OK)                        # stop filling
        self.expect(check([row()], TP, sl6, filled={"2": 3.0}), UNKNOWN, "stop_loss order is smaller")     # not explained in full
        self.expect(check([row()], TP, order("3", "SELL", "STP", qty=8.0), filled={"2": 4.0}), UNKNOWN)    # protects more than is left
        self.expect(check([row()], sl6, filled={"2": 4.0}), UNKNOWN)                                       # the sibling is not working
        self.expect(check([row()], TP, sl6, filled={"3": 4.0}), UNKNOWN)                                   # its own fill explains nothing

    def test_a_contradiction_is_not_hidden_by_a_doubt(self):
        self.expect(check([row()], order("2", "BUY"), order("3", "SELL", "STP", qty=1.0)), ALARM, "wrong side", "smaller than the trade")

    def test_no_single_or_double_fault_ever_gives_ok(self):
        """An independent, deliberately simple rule written for this test decides what is right; the check may never say OK where
        this rule does not. Every value of the list goes into every field of every order, alone and in pairs."""
        wanted = {"1": ("entry", "BUY", ("LMT",)), "2": ("tp", "SELL", ("LMT",)), "3": ("sl", "SELL", ("STP", "STP LMT")), "7": ("flat", "SELL", ("MKT",))}

        def right(orders, state):
            ids = [o.perm_id for o in orders]
            if len(set(ids)) != len(ids) or any(i not in wanted for i in ids) or {"1", "7"} <= set(ids) or (state == "CLOSED" and orders):
                return False
            for o in orders:
                leg, side, kinds = wanted[o.perm_id]
                ref = flatten_ref(REF) if leg == "flat" else REF
                if (o.side, o.symbol, o.con_id, o.account) != (side, "AAA", "111", ACCT) or (o.order_type or "").upper() not in kinds or o.order_ref not in (ref, None, ""):
                    return False
                if o.qty != 10.0 and not (leg == "flat" and o.qty is not None and 0 < o.qty < 10):
                    return False
            return True
        values = dict(side=("BUY", "SELL", "", None), order_type=("MKT", "LMT", "STP", "STP LMT", "TRAIL", "", None), symbol=("AAA", "BBB", ""), con_id=("111", "999"),
                      order_ref=(REF, flatten_ref(REF), "M21L:x", "manual", None), qty=(10.0, 9.0, 11.0, 0.0, -10.0, float("nan"), None), perm_id=("1", "2", "3", "7", "8", ""),
                      account=(ACCT, "DU7654321", "U1234567"))
        single = [(k, v) for k, vs in values.items() for v in vs]
        flat = order("7", "SELL", "MKT", ref=flatten_ref(REF))
        seen = {True: 0, False: 0}
        for state, base in (("SUBMITTED", (ENTRY, TP, SL)), ("OPEN", (TP, SL)), ("OPEN", (TP, SL, flat)), ("CLOSED", (TP, SL)), ("CLOSED", ())):
            r = row(state, flatten_perm_id="7")
            for i in range(len(base) or 1):
                for faults in [()] + [(a,) for a in single] + list(itertools.combinations(single, 2)):
                    orders = list(base)
                    if base:
                        orders[i] = replace(orders[i], **dict(faults))
                    ok = check([r], *orders).status == OK
                    seen[ok] += 1
                    if ok:
                        self.assertTrue(right(orders, state), (state, i, faults))
        self.assertGreater(min(seen.values()), 40, seen)                    # both answers really occur

    def test_expected_types_are_those_the_bot_sends(self):
        from bot.monitoring.broker_orders import LEG_TYPES
        # the adapter builds on the shared bracket and makes the entry a limit order (R56-6)
        import test_m21_1extra_d2_3_learning_loop as D23
        t = D23.D23IbkrAdapter("test_quote")
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.adapter().submit_bracket(t.REQ)
        kinds = [o.orderType for o in t.w.placed]
        self.assertEqual(len(kinds), 3)
        for k, leg in zip(kinds, ("entry", "take_profit", "stop_loss")):
            self.assertIn(k, LEG_TYPES[leg])
        self.assertIn("close = MarketOrder(", (REPO / "bot/paper_loop_d2/ibkr_adapter.py").read_text())
        import ib_insync
        self.assertIn(ib_insync.MarketOrder("SELL", 1).orderType, LEG_TYPES["flatten"])


# ─── the reader ─────────────────────────────────────────────────────────────
def trade(perm=1, **kw):
    o = dict(orderId=perm, permId=perm, action="SELL", orderType="LMT", totalQuantity=10, orderRef=REF, account=ACCT, parentId=0)
    o.update({k: v for k, v in kw.items() if k in o})
    return NS(order=NS(**o), contract=NS(symbol=kw.get("symbol", "AAA"), conId=111), orderStatus=NS(status="Submitted", permId=perm, filled=kw.get("filled", 0.0)))


class FakeIB:
    def __init__(self, trades=(), accounts=(ACCT,), fail=None):
        self.trades, self.accounts, self.fail, self.calls, self.up = trades, accounts, fail, [], False

    def connect(self, host, port, clientId=0, timeout=0, readonly=False, account=""):
        self.calls.append(("connect", host, port, clientId, readonly, account, timeout > 0))
        if self.fail == "connect":
            raise ConnectionRefusedError("DU9999999 secret")
        self.up = True

    def managedAccounts(self):
        return list(self.accounts)

    def reqAllOpenOrders(self):
        self.calls.append(("orders", getattr(self, "RequestTimeout", 0) > 0))
        if self.fail == "timeout":
            raise TimeoutError()
        if self.fail == "drop":
            self.up = False
        return self.trades

    def isConnected(self):
        return self.up

    def disconnect(self):
        self.calls.append(("disconnect",))

    def __getattr__(self, name):
        if name.startswith("_") or name == "RequestTimeout":
            raise AttributeError(name)
        raise AssertionError("unexpected broker call: " + name)


class Reader(unittest.TestCase):
    def read(self, ib, health=HEALTH, **kw):
        return BrokerOrdersReader(expected_account=ACCT, health_checker=lambda: health, ib_factory=lambda: ib,
                                  clock=lambda: NOW, **kw).read()

    def refused(self, reason, ib=None, **kw):
        ib = ib or FakeIB()
        with self.assertRaises(BrokerOrdersUnavailable) as c:
            self.read(ib, **kw)
        self.assertEqual(str(c.exception), reason)
        return ib

    def test_reads_all_orders_read_only(self):
        ib = FakeIB([trade(1), trade(2, orderType="STP")])
        r = self.read(ib)
        self.assertEqual([(o.perm_id, o.order_type, o.order_ref) for o in r.orders], [("1", "LMT", REF), ("2", "STP", REF)])
        self.assertEqual(ib.calls, [("connect", "127.0.0.1", 4002, 17, True, ACCT, True), ("orders", True), ("disconnect",)])
        self.assertEqual(self.read(FakeIB([])).orders, ())
        for ts in ([trade(1, filled=4), trade(1, filled=3), trade(2)], [trade(1, filled=3), trade(2), trade(1, filled=4)]):
            self.assertEqual(self.read(FakeIB(ts)).filled, {"1": 4.0, "2": 0.0})

    def test_never_connects_unless_the_gateway_is_proven_paper(self):
        for h in (None, {}, dict(HEALTH, ready_for_ibkr_trading=False), dict(HEALTH, ready_for_ibkr_trading="yes")):
            self.assertEqual(self.refused("gateway_not_ready", health=h).calls, [])
        for h in (dict(HEALTH, mode="live"), dict(HEALTH, expected_port=4001), dict(HEALTH, mode=None)):
            self.assertEqual(self.refused("gateway_not_paper", health=h).calls, [])
        self.assertEqual(self.refused("gateway_login_error", health=dict(HEALTH, login_error_detected=True)).calls, [])

    def test_only_the_expected_account(self):
        for accts in ((), ("U1234567",), (ACCT, "U1234567"), (ACCT, ACCT)):
            ib = self.refused("unexpected_accounts", FakeIB(accounts=accts))
            self.assertNotIn(("orders", True), ib.calls)
            self.assertEqual(ib.calls[-1], ("disconnect",))

    def test_failures(self):
        for fail, why in (("connect", "read_failed:ConnectionRefusedError"), ("timeout", "read_failed:TimeoutError"),
                          ("drop", "connection_lost")):
            self.assertEqual(self.refused(why, FakeIB([trade()], fail=fail)).calls[-1], ("disconnect",))
        self.refused("open_orders_not_a_list", FakeIB(None))

    def test_one_incomplete_order_refuses_the_whole_reading(self):
        for kw in (dict(permId=0), dict(action="?"), dict(action=""), dict(orderType=None), dict(symbol=""), dict(totalQuantity=0),
                   dict(totalQuantity="x"), dict(totalQuantity=float("nan"))):
            t = trade(5, **kw)
            t.orderStatus.permId = 0
            self.refused("order_fields_incomplete", FakeIB([trade(1), t]))
        for done in (None, "x", float("nan"), -1, 11):
            self.refused("order_fields_incomplete", FakeIB([trade(1), trade(5, filled=done)]))
        t = trade(5)
        del t.orderStatus.filled
        self.refused("order_fields_incomplete", FakeIB([t]))
        for acct in ("", None, "DU7654321"):
            self.refused("order_of_unknown_account", FakeIB([trade(1), trade(2, account=acct)]))

    def test_configuration(self):
        for kw in (dict(expected_account="U1234567"), dict(expected_account=None), dict(expected_account=ACCT, port=4001)):
            with self.assertRaises(ValueError):
                BrokerOrdersReader(**kw)

    def test_the_real_ib_insync_request(self):
        """ib_insync's own code: the list arrives only at openOrderEnd; silence is a timeout."""
        from ib_insync import IB, Contract, Order, OrderState
        for finish in (True, False):
            ib = IB()

            def answer():
                for perm, kind, side in ((1, "LMT", "BUY"), (2, "LMT", "SELL"), (3, "STP", "SELL")):
                    ib.wrapper.openOrder(perm, Contract(symbol="AAA", conId=111, secType="STK"),
                                         Order(orderId=perm, clientId=18, permId=perm, action=side, orderType=kind,
                                               totalQuantity=10, orderRef=REF, account=ACCT), OrderState(status="Submitted"))
                if finish:
                    ib.wrapper.openOrderEnd()
            with mock.patch.object(ib, "connect"), mock.patch.object(ib, "managedAccounts", lambda: [ACCT]), \
                    mock.patch.object(ib, "isConnected", lambda: True), mock.patch.object(ib, "disconnect"), \
                    mock.patch.object(ib.client, "reqAllOpenOrders", answer), \
                    mock.patch("tools.monitoring.broker_orders_reader.REQUEST_TIMEOUT_SEC", 0.2):
                if finish:
                    r = self.read(ib)
                    self.assertEqual(check_broker_orders([row("SUBMITTED")], r, now=NOW).status, OK)
                else:
                    self.refused("read_failed:TimeoutError", ib)

    def test_source_places_nothing(self):
        src = (REPO / "tools/monitoring/broker_orders_reader.py").read_text()
        called = {n.func.attr for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertEqual({c for c in called if c in ("placeOrder", "cancelOrder", "reqGlobalCancel", "exerciseOptions", "bracketOrder")}, set())
        self.assertIn("readonly=True", src)
        ids = {15, 16, 18, 11, 12}
        from tools.monitoring.broker_orders_reader import MONITOR_CLIENT_ID
        self.assertNotIn(MONITOR_CLIENT_ID, ids)


    def test_reader_alone_without_a_journal(self):
        """B6a: proves the connection only, prints no order, reference or account."""
        def fails():
            raise BrokerOrdersUnavailable("gateway_not_ready")
        for read, rc, text in ((lambda: reading(), 0, "OK, 0 working"), (lambda: reading(TP, SL), 0, "OK, 2 working"), (fails, 1, "UNAVAILABLE (gateway_not_ready)")):
            o = io.StringIO()
            with redirect_stdout(o):
                self.assertEqual(BR.main(read), rc)
            self.assertIn(text, o.getvalue())
            self.assertFalse("M21L" in o.getvalue() or "DU" in o.getvalue())

    def test_reader_and_journal_tools_start_as_programs(self):
        for f in ("tools/monitoring/broker_orders_reader.py", "tools/paper_loop/loop_journal_setup.py"):
            src = "import sys, runpy; sys.argv = ['x', '--help']; runpy.run_path(%r, run_name='loaded')" % str(REPO / f)
            r = subprocess.run([sys.executable, "-I", "-B", "-c", src], cwd="/", capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class JournalBeforeB6(unittest.TestCase):
    """Finding C: an absent or empty journal stays UNKNOWN; the setup tool makes B6b possible."""
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.db = os.path.join(t.name, "j.db")

    def tool(self, action):
        o = io.StringIO()
        with redirect_stdout(o):
            rc = JS.main([action, "--db", self.db])
        return rc, o.getvalue()

    def broker_check(self):
        rs = RC.collect(journal_db=self.db, now=NOW, interval=timedelta(minutes=15), market_open=True, gateway_health=None,
                        observations=None, read_broker=lambda: reading())
        return next((r.status, r.severity) for r in rs if r.check == "duplicate_orders_broker")

    def test_sequence(self):
        self.assertEqual(self.broker_check(), (UNKNOWN, CRITICAL))                    # no file
        self.assertEqual(self.tool("check"), (1, "JOURNAL NOT READY: missing %s\n" % ", ".join(JS.TABLES)))
        self.assertFalse(os.path.exists(self.db))                                     # check creates nothing
        with sqlite3.connect(self.db) as c:                                           # the VPS: a database without the tables
            c.execute("CREATE TABLE other (x)")
            c.execute("INSERT INTO other VALUES (1)")
        self.assertEqual(self.broker_check(), (UNKNOWN, CRITICAL))
        rc, out = self.tool("create")
        self.assertEqual(rc, 0, out)
        self.assertIn("loop_orders=0", out)
        self.assertEqual(self.broker_check(), (OK, CRITICAL))
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT x FROM other").fetchall(), [(1,)])

    def test_create_never_touches_an_existing_journal(self):
        LoopJournal(self.db)
        before = Path(self.db).read_bytes()
        rc, out = self.tool("create")
        self.assertEqual((rc, "REFUSED" in out), (2, True))
        self.assertEqual(Path(self.db).read_bytes(), before)
        self.assertEqual(self.tool("check")[0], 0)

    def test_partial_or_unreadable_journal_is_not_ready(self):
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE loop_cycles (x)")
        self.assertEqual(self.tool("check")[0], 1)
        self.assertEqual(self.tool("create")[0], 2)
        Path(self.db).write_bytes(b"not a database" * 100)
        for a in ("check", "create"):
            self.assertEqual(self.tool(a)[0], 2)

    def test_every_table_the_journal_creates_is_listed(self):
        LoopJournal(self.db)
        with sqlite3.connect(self.db) as c:
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        self.assertEqual(have, set(JS.TABLES))


# ─── data states ────────────────────────────────────────────────────────────
class DataStates(unittest.TestCase):
    AGE = timedelta(minutes=32)

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.db = os.path.join(t.name, "j#1?.db")
        self.j = LoopJournal(self.db)

    def read(self):
        return read_states(self.db, now=NOW, max_age=self.AGE)

    def test_newest_record_is_used(self):
        self.j.record_data_states(NOW - timedelta(minutes=20), {"AAA": {"1D": "STALE"}}, None, NOW)
        self.j.record_data_states(NOW - timedelta(minutes=5), {"AAA": {"1D": "VALID"}}, None, NOW)
        self.assertEqual(self.read(), ({"AAA": {"1D": "VALID"}}, ""))

    def test_a_newer_unusable_record_is_not_skipped(self):
        self.j.record_data_states(NOW - timedelta(minutes=20), {"AAA": {"1D": "VALID"}}, None, NOW)
        self.j.record_data_states(NOW - timedelta(minutes=5), None, "no_completed_bar_policy", NOW)
        s, why = self.read()
        self.assertIsNone(s)
        self.assertIn("no_completed_bar_policy", why)

    def test_missing_old_future_or_malformed(self):
        self.assertIn("no data record", self.read()[1])
        self.assertIn("no data record", read_states(self.db + "x", now=NOW, max_age=self.AGE)[1] + " no data record")
        for at, why in ((NOW - timedelta(minutes=33), "33 min old"), (NOW + timedelta(minutes=5), "unusable time")):
            self.j.record_data_states(at, {"AAA": {"1D": "VALID"}}, None, NOW)
            self.assertIn(why, self.read()[1])
        for bad in ('{"AAA": {"1D": "FRESH"}}', "{}", '{"AAA": {}}', "[]", "not json", '{"AAA": "VALID"}', "null"):
            with sqlite3.connect(self.db) as c:
                c.execute("INSERT INTO loop_data_states (decided_at_utc, states_json, saved_at_utc) VALUES (?,?,?)",
                          (NOW.isoformat(), bad, NOW.isoformat()))
            s, why = self.read()
            self.assertIsNone(s, bad)
            self.assertIn("malformed", why)
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO loop_data_states (decided_at_utc, states_json, saved_at_utc) VALUES ('2026-12-29', '{}', 'x')")
        self.assertIsNone(self.read()[0])

    def test_old_journal_without_the_table_and_unreadable_file(self):
        with sqlite3.connect(self.db) as c:
            c.execute("DROP TABLE loop_data_states")
        self.assertIn("no data record", self.read()[1])
        LoopJournal(self.db)                                    # opening it again adds the table
        self.assertIn("no data record", self.read()[1])
        Path(self.db).write_text("garbage " * 200)
        self.assertIn("unreadable", self.read()[1])

    def test_history_is_bounded(self):
        for i in range(12):
            self.j.record_data_states(NOW, {"A": {"1D": "VALID"}}, None, NOW, keep=5)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*), MAX(id) FROM loop_data_states").fetchone(), (5, 12))

    def test_an_unrecognised_state_never_counts_as_usable(self):
        r = check_data_freshness({"A": {"1D": "FRESH"}, "B": {"1D": "VALID"}}, market_open=True)
        self.assertEqual(r.status, ALARM)

    def test_states_from_a_scan(self):
        import test_m21_1_wp5_evidence as W5
        from bot.scoring_truth import TruthPolicy
        from bot.scoring_truth.evidence_records import session_calendar_from_rows
        now = datetime(2026, 11, 3, 16, 5, tzinfo=timezone.utc)
        cf = W5.stub_fetchers()[0](now.date() - timedelta(days=30), now.date() + timedelta(days=5), now_utc=now)
        cal = session_calendar_from_rows(cf.rows, coverage_start=cf.start, coverage_end=cf.end, source=cf.source,
                                         fetched_at_utc=cf.fetched_at_utc)
        pol = TruthPolicy(bar_basis="completed")
        meta = {"bar_asof": {"AAA": {"15m": "2026-11-03T15:45:00+00:00"}, "OLD": {"15m": "2026-10-30T15:45:00+00:00"}}}
        s, why = cycle_data_states(["AAA", "OLD", "NONE"], meta, now=now, policy=pol, calendar=cal)
        self.assertIsNone(why)
        self.assertEqual((s["AAA"]["15m"], s["OLD"]["15m"], s["NONE"]["15m"], s["AAA"]["1D"]), ("VALID", "STALE", "MISSING", "MISSING"))
        s, _ = cycle_data_states(["AAA"], {"tfs_available": 0}, now=now, policy=pol, calendar=cal)      # provider gave nothing
        self.assertEqual(set(s["AAA"].values()), {"MISSING"})
        for m, c, f in ((dict(meta, blocked_bar_basis=True), cal, ["AAA"]), (meta, None, ["AAA"]), (None, cal, ["AAA"]), (meta, cal, [])):
            s, why = cycle_data_states(f, m, now=now, policy=pol, calendar=c)
            self.assertIsNone(s)
            self.assertTrue(why)


class LoopSavesItsData(unittest.TestCase):
    """The production candidate provider saves the states of its own scan, and a failure to
    save never changes or stops the scan."""

    def scan(self, sink, cal_ok=True):
        import test_m21_1_wp5_evidence as W5
        import test_m21_1_wp6_completed_candles as W6
        from tools.paper_loop.m21_1extra_d2_3_scheduler import _scanner_provider
        fc, fa, fd = W5.stub_fetchers(cal_ok=cal_ok)
        now = datetime(2026, 11, 3, 16, 5, tzinfo=timezone.utc)
        probe = {"AAA": W6.provider_intraday(now, 60, days=3)}

        def fake_scan(focus, config, conn=None, cycle_id=0):
            if config["bar_completion"] is None:
                return [], {"blocked_bar_basis": True}
            return [], {"bar_asof": {"AAA": {"15m": "2026-11-03T15:45:00+00:00"}}}
        with mock.patch("bot.scanner.scan_cycle", side_effect=fake_scan), \
                mock.patch("bot.universe.active_selection.get_scan_ready_symbols", return_value=["AAA", "BBB"]), \
                mock.patch("bot.data.fetch_bars", side_effect=lambda s, p, i: probe if i == "1h" else fd(s)), \
                mock.patch("bot.market_clock.calendar_feed.fetch_calendar", side_effect=fc), \
                mock.patch("bot.providers.alpaca_corporate_actions.fetch_price_scale_actions", side_effect=fa), \
                mock.patch.dict(os.environ, {"DATA_PROVIDER": "alpaca"}):
            return _scanner_provider(5, data_states_sink=sink)(now), now

    def test_saved_through_the_journal(self):
        from tools.paper_loop.m21_1extra_d2_3_scheduler import _data_states_sink
        with tempfile.TemporaryDirectory() as t:
            j = LoopJournal(t + "/j.db")
            _, now = self.scan(_data_states_sink(j))
            s, why = read_states(t + "/j.db", now=now, max_age=timedelta(minutes=1))
            self.assertEqual((why, s["AAA"]["15m"], s["BBB"]["15m"]), ("", "VALID", "MISSING"))
            self.scan(_data_states_sink(j), cal_ok=False)
            self.assertIn("no_completed_bar_policy", read_states(t + "/j.db", now=now, max_age=timedelta(minutes=1))[1])

    def test_a_failing_sink_changes_nothing(self):
        def boom(*a):
            raise sqlite3.OperationalError("disk full")
        self.assertEqual(self.scan(boom)[0], self.scan(None)[0])

    def test_production_wiring(self):
        src = (REPO / "tools/paper_loop/m21_1extra_d2_3_scheduler.py").read_text()
        self.assertIn("parts = _ibkr_parts(args, journal)", src)
        self.assertIn("else _data_states_sink(journal)", src)


# ─── the runner ─────────────────────────────────────────────────────────────
class Runner(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = t.name
        self.db = self.t + "/j.db"
        import _test_operator
        from bot.paper_loop_d2.broker_port import AccountSnapshot
        _test_operator.starting_point(self, self.db, "DU0000001", 100_000.0)          # without it the permanent stop is UNKNOWN
        self.j = LoopJournal(self.db)
        self.j.record_equity(cycle_key="a", max_drawdown=0.1, now=NOW, snap=AccountSnapshot("DU0000001", 100_000.0, None, "USD", NOW.isoformat(), "ibkr_paper"))
        with sqlite3.connect(self.db) as c:
            for k, m in (("a", 20), ("b", 5)):
                c.execute("INSERT INTO loop_cycles (cycle_key, started_at_utc, finished_at_utc, state) VALUES (?,?,?,'DONE')",
                          (k, (NOW - timedelta(minutes=m)).isoformat(), (NOW - timedelta(minutes=m - 1)).isoformat()))
        self.j.record_data_states(NOW - timedelta(minutes=5), {"AAA": {"1D": "VALID"}}, None, NOW)

    def run_once(self, *extra, broker=None, market=True):
        buf = io.StringIO()
        Path(self.t + "/a.db").unlink(missing_ok=True)      # one alarm round per call (the test clock stands still)
        health = lambda: dict(HEALTH, service_active="active", checked_at_utc=NOW.isoformat())  # noqa: E731
        with redirect_stdout(buf), mock.patch.object(RC, "market_open_now", lambda now, ms=None: market), \
                mock.patch("bot.monitoring.probe.check_gateway", lambda h, n: __import__("bot.monitoring.checks", fromlist=["x"]).CheckResult(
                    "gateway", OK, CRITICAL, "stub")):
            rc = RC.main(["--journal", self.db, "--alarms-db", self.t + "/a.db", "--log", self.t + "/m.log", *extra],
                         now=NOW, health=health, read_broker=broker)
        out = json.loads(buf.getvalue().strip().splitlines()[-1])
        return rc, out, {c: s for c, s, _ in out["checks"]}

    def test_complete_and_healthy_only_with_both_sources(self):
        rc, out, st = self.run_once("--broker-orders", broker=lambda: reading())
        self.assertEqual((rc, out["coverage_complete"], out["healthy"], out["not_evaluated"]), (0, True, True, []), out)

    def test_without_the_flag_nothing_connects_and_it_is_not_evaluated(self):
        def never():
            raise AssertionError("connected")
        rc, out, st = self.run_once(broker=never)
        self.assertEqual((rc, out["healthy"], out["not_evaluated"]), (1, False, ["duplicate_orders_broker"]))
        self.assertIn("NOT_EVALUATED", Path(self.t + "/m.log").read_text())

    def test_broker_failures_are_unknown_and_unhealthy(self):
        def f(e):
            def g():
                raise e
            return g
        for e, why in ((BrokerOrdersUnavailable("gateway_not_paper"), "gateway_not_paper"), (RuntimeError("DU7654321 x"), "read_failed:RuntimeError")):
            rc, out, st = self.run_once("--broker-orders", broker=f(e))
            self.assertEqual((rc, st["duplicate_orders_broker"], out["coverage_complete"]), (1, "UNKNOWN", False))
            log = Path(self.t + "/m.log").read_text()
            self.assertIn(why, log)
            self.assertNotIn("DU7654321", log)

    def test_broker_duplicate_raises_the_alarm(self):
        rc, out, st = self.run_once("--broker-orders", broker=lambda: reading(TP))
        self.assertEqual((rc, st["duplicate_orders_broker"], st["duplicate_orders_journal"]), (1, "ALARM", "OK"))

    def test_the_broker_is_read_before_the_journal(self):
        """An order placed while the monitor runs has its journal row by the time the journal is read."""
        def placing():
            self.j.plan_order(client_ref="c", cycle_key="b", strategy_id="s", symbol="AAA", direction="long", qty=10,
                              entry_ref_price=1, stop_loss=1, take_profit=1, score=1, data_source="ibkr_paper",
                              risk_decision_id=None, equity_at_entry=None, now=NOW, order_ref=REF, account=ACCT)
            return reading(ENTRY, TP, SL)
        rc, out, st = self.run_once("--broker-orders", broker=placing)
        self.assertEqual(st["duplicate_orders_broker"], "OK")

    def test_no_journal_to_compare_with(self):
        self.db = self.t + "/absent.db"
        rc, out, st = self.run_once("--broker-orders", broker=lambda: reading())
        self.assertEqual((rc, st["duplicate_orders_broker"]), (1, "UNKNOWN"))
        Path(self.db).write_text("garbage " * 200)
        self.assertEqual(self.run_once("--broker-orders", broker=lambda: reading())[2]["duplicate_orders_broker"], "UNKNOWN")

    def test_freshness_reasons(self):
        self.j.record_data_states(NOW - timedelta(minutes=4), {"AAA": {"1D": "STALE", "4H": "VALID"}}, None, NOW)
        self.assertEqual(self.run_once()[2]["data_freshness"], "ALARM")
        self.j.record_data_states(NOW - timedelta(minutes=50), {"AAA": {"1D": "VALID"}}, None, NOW)
        rc, out, st = self.run_once()
        self.assertEqual(st["data_freshness"], "UNKNOWN")
        self.assertIn("data_freshness", out["not_evaluated"])
        self.assertIn("50 min old", Path(self.t + "/m.log").read_text())
        self.assertEqual(self.run_once(market=False)[2]["data_freshness"], "OK")
        self.assertEqual(self.run_once(market=None)[2]["data_freshness"], "UNKNOWN")

    def test_journal_is_only_read(self):
        before = Path(self.db).read_bytes()
        self.run_once("--broker-orders", broker=lambda: reading(TP))
        self.assertEqual(Path(self.db).read_bytes(), before)

    def test_unit_enables_the_broker_reading(self):
        u = (REPO / "infra/systemd/algo-paper-monitor.service").read_text()
        self.assertIn("run_checks.py --broker-orders --host-checks --m14-stop\n", u)
        self.assertIn("ALLOW_PAPER_MONITOR", u)


# ─── with the real loop ─────────────────────────────────────────────────────
class WithTheRealLoop(E2E._E2E):
    class IB(D23.FakeIB):
        """A read-only session on the simulated gateway the loop traded on."""
        def connect(self, *a, readonly=False, **k):
            assert readonly
            self.start()

        def isConnected(self):
            return True

        def reqAllOpenOrders(self):
            for t in self.openTrades():
                t.orderStatus.filled = getattr(t.orderStatus, "filled", 0.0)     # IB always sends it
            return self.openTrades()

        def placeOrder(self, *a):
            raise AssertionError("placed")
        cancelOrder = placeOrder

    def verdict(self, ch):
        r = BrokerOrdersReader(expected_account=E2E.SYN, health_checker=lambda: dict(HEALTH),
                               ib_factory=lambda: self.IB(ch.world), clock=ch.clock).read()
        return check_broker_orders(ch.orders(), r, now=ch.clock())

    def test_bracket_then_injected_duplicate_then_orphan(self):
        ch = E2E.Chain(self)
        self.assertEqual(self.verdict(ch).status, OK)
        self.assertEqual(ch.tick()["entry"]["state"], "SUBMITTED")
        v = self.verdict(ch)
        self.assertEqual(v.status, OK, v)
        self.assertIn("2 working order(s)", v.detail)              # entry filled; both exits work
        # a second stop-loss for the same trade appears at the broker
        sl = next(t for t in ch.world.trades if t.order.orderType == "STP")
        import copy
        dup = copy.deepcopy(sl)
        dup.order.permId = dup.orderStatus.permId = 999999
        ch.world.trades.append(dup)
        self.assertEqual(self.verdict(ch).status, ALARM)
        self.assertIn("claim leg stop_loss", self.verdict(ch).detail)
        ch.world.trades.remove(dup)
        # the journal is lost: the broker's orders are no longer known
        r = check_broker_orders([], BrokerOrdersReader(expected_account=E2E.SYN, health_checker=lambda: dict(HEALTH),
                                ib_factory=lambda: self.IB(ch.world), clock=ch.clock).read(), now=ch.clock())
        self.assertEqual(r.status, ALARM)


if __name__ == "__main__":
    unittest.main()

"""test_m22_c01_admission.py: M22 C01, the last step before an order leaves. NOT CONNECTED.

EVIDENCE CLASS: OFFLINE. The real M14 engine and tables on a temporary database, the real leg objects of ``ib_insync`` built by the real
``IBKRBroker._make_bracket``; the broker itself is a list in memory. No order, no broker, no network.
"""
from __future__ import annotations

import dataclasses
import json
import os
import random
import sqlite3
import subprocess
import sys
import textwrap
import threading
import unittest
import unittest.mock
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.broker_allocation import save_policy  # noqa: E402
from bot.paper_loop_d2.broker_port import FillView, OrderLookup, OrderView  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.snapshot import assemble_snapshot  # noqa: E402
from bot.scanner_risk import admission as A  # noqa: E402
from bot.scanner_risk import permits as P  # noqa: E402
import test_m22_c01_scanner_risk_gate as T  # noqa: E402

UTC, SEC, REPO = timezone.utc, timedelta(seconds=1), Path(__file__).resolve().parent
LEGS = "entry MKT DAY; target LMT GTC; stop STP GTC"
CONID = {"AAPL": 265598, "MSFT": 272093}
CAPS = {"ibkr.max_single_trade_amount": 1500.0, "ibkr.max_auto_trading_capital": 1500.0}


def legs(order, account="TESTACCOUNT", **kw):
    """Built exactly as the adapter of the paper loop builds them."""
    from ib_insync import Stock
    from bot.brokers.base import OrderIntent
    from bot.brokers.ibkr_broker import IBKRBroker
    c = Stock(order.symbol, "SMART", "USD", conId=int(order.contract.split(":")[1]), primaryExchange="NASDAQ")
    i = OrderIntent(signal_id=0, symbol=order.symbol, direction=order.side, route="IBKR", entry_price=order.entry, stop_loss=order.stop, target_price=order.target, valid_count=1, strategy_version=0,
                    position_size=float(order.quantity))
    parent, target, stop = IBKRBroker()._make_bracket(i, account)
    for o in (parent, target, stop):
        o.orderRef = order.order_ref
    parent.orderId = 41
    target.parentId = stop.parentId = 41
    out = A.Legs(c, parent, target, stop)
    for k, v in kw.items():
        leg, field = k.split("__")
        setattr(getattr(out, leg), field, v)
    return out


class Book:
    """The broker: what has reached it, by reference."""

    def __init__(self):
        self.placed, self.fills, self.status, self.readable = [], [], {}, True

    def place(self, x):
        self.placed.append(x.entry.orderRef)

    def fill(self, ref, side, qty, at, symbol="AAPL"):
        self.fills.append((ref, FillView("e%d" % len(self.fills), symbol, side, float(qty), 100.0, at.isoformat(), order_ref=ref)))

    def look(self, ref, side="BUY"):
        if not self.readable:
            return OrderLookup(ref, False, reasons=["executions_unavailable"])
        return OrderLookup(ref, True, [OrderView("41", "AAPL", side, 10.0, self.status.get(ref, "Submitted"), order_ref=ref)] if ref in self.placed else [], [f for r, f in self.fills if r == ref])


class Base(T.Base):
    def setUp(self):
        super().setUp()
        self.book = Book()

    def ready(self, symbol="AAPL", **kw):
        """An order with its own good decision."""
        i = self.intent(symbol=symbol, **kw)
        r = self.ask(intent=i, terms=dict(protection=LEGS, contract="ibkr_conid:%d" % CONID[symbol]))[2]
        self.assertTrue(r["allow"], r)
        return r["decision_id"], P.order_from(i, scope="ibkr_paper", order_ref=r["order_ref"], contract="ibkr_conid:%d" % CONID[symbol], protection=LEGS)

    def send(self, d, o, x=None, place=None, **kw):
        with closing(self.conn()) as c:
            return A.send_once(c, d, o, x or legs(o), **dict(dict(account="TESTACCOUNT", place=place or self.book.place, claimed_by="t"), **kw))

    def resolve(self, ref, after=0, seen=None):
        with closing(self.conn()) as c:
            return A.resolve(c, ref, seen or self.book.look(ref), looked_at=datetime.now(UTC) + after * SEC)

    def settle(self, ref, seen=None):
        with closing(self.conn()) as c:
            return A.settle(c, ref, seen or self.book.look(ref), now=datetime.now(UTC))

    def waiting(self):
        with closing(self.conn()) as c:
            return [o["order_ref"] for o in P.unsettled(c)]

    def limits(self, **kw):
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**(kw or CAPS)))

    def account(self, *positions, at=None):
        """The next reading of the account, as the ingestion stores it."""
        from bot.risk_authority.ingest_exposure import ingest_exposure_once
        from bot.risk_authority.ingest_ibkr_exposure import IBKRExposureAdapter
        rows = [dict(symbol=s, side=side, qty=float(q), currency="USD", mark_price=100.0) for s, side, q in positions]
        a = IBKRExposureAdapter("ibkr_paper", positions_reader=lambda: rows, account_reader=lambda: {"equity_usd": 100000.0})
        real = a.read
        a.read = lambda **k: dataclasses.replace(real(**k), fetched_at_utc=(at or datetime.now(UTC)).isoformat())
        with closing(self.conn()) as c:
            ingest_exposure_once(c, scope="ibkr_paper", adapter=a)


class Payload(Base):
    def test_the_real_legs_fit(self):
        d, o = self.ready()
        self.assertEqual((A.differences(o, legs(o), account="TESTACCOUNT"), A.protection_of(legs(o))), ([], LEGS))
        self.assertEqual(self.send(d, o), A.Sent("handed_over", "claimed"))
        self.assertEqual(self.book.placed, [o.order_ref])
        i = self.intent(direction="short", stop_loss=104.006, target_price=95.994, position_size=2.5)
        o = P.order_from(i, scope="ibkr_paper", order_ref="s", contract="ibkr_conid:265598", protection=LEGS)
        self.assertEqual(A.differences(o, legs(o), account="TESTACCOUNT"), [])
        self.assertEqual((legs(o).entry.action, legs(o).stop.auxPrice, legs(o).target.lmtPrice), ("SELL", 104.01, 95.99))

    def test_every_change_of_a_leg_is_refused_before_the_claim(self):
        d, o = self.ready()
        for kw in (dict(contract__conId=1), dict(contract__conId=0), dict(contract__symbol="MSFT"), dict(contract__currency="EUR"), dict(contract__secType="OPT"), dict(contract__multiplier="100"), dict(contract__comboLegs=[1]),
                   dict(entry__action="SELL"), dict(entry__totalQuantity=11), dict(entry__totalQuantity=0), dict(entry__orderType="LMT"), dict(entry__tif="GTC"), dict(entry__transmit=True), dict(entry__orderRef=""), dict(entry__account="OTHER"),
                   dict(entry__orderId=0), dict(entry__orderId=42), dict(entry__outsideRth=True), dict(entry__algoStrategy="Twap"), dict(entry__cashQty=5000.0), dict(entry__whatIf=True), dict(entry__parentId=7),
                   dict(target__action="BUY"), dict(target__totalQuantity=9), dict(target__lmtPrice=106.01), dict(target__tif="DAY"), dict(target__parentId=0), dict(target__orderRef="x"), dict(target__transmit=True), dict(target__goodAfterTime="x"),
                   dict(stop__action="BUY"), dict(stop__totalQuantity=9), dict(stop__auxPrice=95.0), dict(stop__orderType="STP LMT"), dict(stop__transmit=False), dict(stop__parentId=40), dict(stop__account=""), dict(stop__tif="DAY"), dict(stop__triggerMethod=4)):
            r = self.send(d, o, legs(o, **kw))
            self.assertEqual((r.state, r.reason.split(":")[0]), ("refused", "legs_differ_from_the_approved_order"), kw)
        for x in (A.Legs(legs(o).contract, None, legs(o).target, legs(o).stop), A.Legs(None, *[legs(o).entry] * 3), None):
            self.assertEqual(self.send(d, o, x or A.Legs(1, 2, 3, 4)).state, "refused")
        self.assertEqual(self.send(d, o, account="").state, "refused")
        self.assertEqual((self.book.placed, self.waiting()), ([], []))
        self.assertEqual(self.send(d, o).state, "handed_over")                                     # nothing of this has used up the permission

    def test_the_scanner_adapter_of_today_would_be_refused(self):
        """``IBKRBroker.submit`` writes no reference. Before the connection that has to change (protected file)."""
        d, o = self.ready()
        x = legs(o)
        for leg in (x.entry, x.target, x.stop):
            leg.orderRef = ""
        self.assertEqual(self.send(d, o, x).reason, "legs_differ_from_the_approved_order:entry.orderRef,target.orderRef,stop.orderRef")

    def test_other_words_for_the_protection(self):
        d = self.ask(terms=dict(protection="with stop"))[2]
        o = P.order_from(self.intent(), scope="ibkr_paper", order_ref=d["order_ref"], contract="ibkr_conid:265598", protection="with stop")
        self.assertEqual(self.send(d["decision_id"], o).reason, "legs_differ_from_the_approved_order:protection")


class Room(Base):
    """Two orders, each with its own good decision."""

    def two(self, second="MSFT"):
        a, b = self.ready(), self.ready(second)
        return self.send(*a), self.send(*b), a, b

    def test_every_limit_counts_the_orders_on_their_way(self):
        for caps, env, second, why in ((CAPS, {}, "MSFT", "broker_capital_cap_exceeded"), ({}, {"RISK_COMBINED_EXPOSURE_CAP_USD": "1500"}, "MSFT", "combined_exposure_cap_exceeded"), ({}, {"RISK_PER_SYMBOL_EXPOSURE_CAP_USD": "1500"}, "AAPL", "concentration_cap_exceeded"),
                                       ({"ibkr.max_open_positions": 1}, {}, "MSFT", "broker_open_positions_exceeded"), ({}, {"RISK_GLOBAL_MAX_OPEN_POSITIONS": "1"}, "MSFT", "global_open_positions_exceeded")):
            with self.subTest(why), unittest.mock.patch.dict(os.environ, env):
                self.setUp()
                with closing(self.conn()) as c:
                    save_policy(c, self.policy(**caps))
                first, other, a, b = self.two(second)
                self.assertEqual((first.state, other.state), ("handed_over", "refused"))
                self.assertIn("no_room_with_the_orders_on_their_way", other.reason)
                self.assertIn(why, other.reason)
                self.assertEqual(self.book.placed, [a[1].order_ref])

    def test_with_room_both_pass(self):
        self.assertEqual([r.state for r in self.two()[:2]], ["handed_over"] * 2)
        with unittest.mock.patch.dict(os.environ, {"RISK_PER_SYMBOL_EXPOSURE_CAP_USD": "1500"}):
            self.setUp()
            self.assertEqual([r.state for r in self.two()[:2]], ["handed_over"] * 2)               # two symbols, 1,000 each

    def test_eight_at_the_same_moment(self):
        self.limits(**{"ibkr.max_single_trade_amount": 1500.0, "ibkr.max_auto_trading_capital": 3500.0})
        ready, start, got = [self.ready("AAPL" if k % 2 else "MSFT") for k in range(8)], threading.Barrier(8), []

        def one(d, o, x):
            with closing(sqlite3.connect(self.path, timeout=30)) as c:
                start.wait()
                got.append(A.send_once(c, d, o, x, account="TESTACCOUNT", place=self.book.place, claimed_by="t").state)
        ts = [threading.Thread(target=one, args=(d, o, legs(o))) for d, o in ready]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual((sorted(got), len(self.book.placed)), (["handed_over"] * 3 + ["refused"] * 5, 3))

    def test_positions_and_orders_together(self):
        self.limits()
        self.account(("OLD", "long", 6))
        d, o = self.ready(position_size=5.0)
        self.assertEqual(self.send(d, o).state, "handed_over")                                     # 600 + 500 < 1,500
        with closing(self.conn()) as c:
            snap = assemble_snapshot(c)
            v = P.with_reservations(snap, P.unsettled(c))
            self.assertEqual((v.scopes["ibkr_paper"].capital_deployed, v.scopes["ibkr_paper"].open_positions), (600.0 + 5 * 100.02, 2))
            self.assertEqual(v.global_view.per_symbol_exposure, {"OLD": 600.0, "AAPL": 5 * 100.02})
            self.assertEqual((snap.scopes["ibkr_paper"].open_positions, v.scopes["ibkr_live"]), (1, snap.scopes["ibkr_live"]))

    def test_an_unknown_account_leaves_no_room(self):
        d, o = self.ready()
        with closing(self.conn()) as c, c:
            c.execute("DELETE FROM daily_state_per_broker WHERE broker_scope='ibkr_paper'")
        self.assertIn("no_room", self.send(d, o).reason)


class Recovery(Base):
    """What broke off must never be sent a second time, and its room stays reserved until the broker proves its end."""

    def blocked(self):
        """Is the room of the first order still taken?"""
        d, o = self.ready("MSFT")
        return self.send(d, o).state == "refused"

    def crash(self, d, o, where):
        def place(x):
            if where == "after":
                self.book.place(x)
            raise ConnectionError("gone")
        return self.send(d, o, place=place)

    def test_an_error_while_sending_is_unknown_and_never_repeated(self):
        self.limits()
        for where in ("before", "after"):
            self.setUp()
            self.limits()
            d, o = self.ready()
            self.assertEqual(self.crash(d, o, where), A.Sent("unknown", "broke_off_while_sending:ConnectionError"))
            n = len(self.book.placed)
            for _ in range(3):
                r = self.send(d, o)
                self.assertEqual((r.state, "look_for_it" in r.reason), ("unknown", True))
            self.assertEqual(len(self.book.placed), n)
            self.assertTrue(self.blocked())

    def test_the_broker_cannot_be_read(self):
        self.limits()
        d, o = self.ready()
        self.crash(d, o, "before")
        self.book.readable = False
        for after in (0, 61, 86400):
            self.assertEqual(self.resolve(o.order_ref, after), "unknown")
        self.assertEqual((self.waiting(), self.rows("risk_order_events")), ([o.order_ref], []))
        self.assertTrue(self.blocked())
        self.assertEqual(self.send(d, o).state, "unknown")
        self.assertEqual(self.book.placed, [])

    def test_it_never_arrived(self):
        self.limits()
        d, o = self.ready()
        self.crash(d, o, "before")
        self.assertEqual(self.resolve(o.order_ref, 59), "unknown")                                 # it could still be on its way
        self.assertTrue(self.blocked())
        self.assertEqual(self.resolve(o.order_ref, 61), "not_arrived")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.send(d, o).state, "unknown")                                         # this order is over, for ever
        self.assertEqual(self.book.placed, [])
        self.assertFalse(self.blocked())                                                           # a new one with its own decision has room
        self.assertGreater(A.NOT_ARRIVED_AFTER_SEC, 3 * A.SEND_WITHIN_SEC)

    def test_it_turns_up_after_all(self):
        self.limits()
        d, o = self.ready()
        self.crash(d, o, "before")
        self.resolve(o.order_ref, 61)
        self.book.placed.append(o.order_ref)
        self.assertEqual(self.resolve(o.order_ref, 90), "arrived")
        self.assertEqual(self.waiting(), [o.order_ref])
        self.assertTrue(self.blocked())
        self.assertEqual([e["kind"] for e in self.rows("risk_order_events")], ["not_arrived", "arrived"])

    def test_rejected_and_closed(self):
        self.limits()
        now = datetime.now(UTC)
        d, o = self.ready()
        self.send(d, o)
        ref = o.order_ref
        self.assertEqual((self.resolve(ref), self.resolve(ref), len(self.rows("risk_order_events"))), ("arrived", "arrived", 1))
        self.book.status[ref] = "Cancelled"
        half = OrderLookup(ref, False, self.book.look(ref).orders)
        self.assertEqual(self.resolve(ref, seen=half), "arrived")                                  # one source is missing: a fill could be there
        self.book.fill(ref, "BUY", 4, now)
        self.assertEqual(self.resolve(ref), "arrived")                                             # four shares are bought
        self.book.fill(ref, "SELL", 4, now)
        self.assertEqual((self.resolve(ref), self.waiting()), ("closed", []))
        self.assertFalse(self.blocked())
        self.setUp()
        self.limits()
        d, o = self.ready()
        self.send(d, o)
        self.book.status[o.order_ref] = "Inactive"
        self.assertEqual((self.resolve(o.order_ref), self.waiting()), ("rejected", []))
        self.setUp()
        d, o = self.ready()
        self.send(d, o)
        self.book.status[o.order_ref] = "Filled"
        self.book.fill(o.order_ref, "BUY", 10, now)
        self.assertEqual(self.resolve(o.order_ref), "arrived")
        self.book.fill(o.order_ref, "SELL", 6, now)
        self.assertEqual(self.resolve(o.order_ref), "arrived")
        self.book.fill(o.order_ref, "SELL", 4, now)
        self.assertEqual(self.resolve(o.order_ref, seen=dataclasses.replace(self.book.look(o.order_ref), complete=False)), "arrived")
        self.assertEqual(self.resolve(o.order_ref), "closed")

    def test_the_reservation_ends_when_the_account_shows_the_position(self):
        d, o = self.ready()
        self.send(d, o)
        ref, now = o.order_ref, datetime.now(UTC)
        self.book.fill(ref, "BUY", 10, now - 10 * SEC)
        self.account(("AAPL", "long", 10))
        self.assertFalse(self.settle(ref))                                                         # nobody has looked for the order yet
        self.assertEqual(self.resolve(ref), "arrived")
        self.account(("AAPL", "long", 10), at=now - 6 * SEC)
        self.assertFalse(self.settle(ref))                                                         # read too soon after the fill
        for pos in ((), (("AAPL", "short", 10),), (("AAPL", "long", 9),), (("MSFT", "long", 10),)):
            self.account(*pos)
            self.assertFalse(self.settle(ref), pos)
        self.account(("AAPL", "long", 10))
        full = self.book.look(ref)
        self.assertFalse(self.settle(ref, dataclasses.replace(full, complete=False)))
        self.assertFalse(self.settle(ref, dataclasses.replace(full, fills=[])))
        self.assertFalse(self.settle(ref, dataclasses.replace(full, fills=full.fills + [FillView("x", "AAPL", "SELL", 1.0, 1.0, now.isoformat())])))
        self.assertTrue(self.settle(ref))
        self.assertEqual((self.waiting(), self.settle(ref), self.resolve(ref)), ([], False, "counted"))
        self.book.fill(ref, "SELL", 10, now)
        self.assertEqual(self.resolve(ref), "closed")

    def test_the_same_shares_do_not_settle_two_orders(self):
        refs = []
        for _ in range(2):
            d, o = self.ready()
            self.send(d, o)
            refs.append(o.order_ref)
            self.book.fill(o.order_ref, "BUY", 10, datetime.now(UTC) - 10 * SEC)
            self.resolve(o.order_ref)
        self.account(("AAPL", "long", 10))
        self.assertEqual([self.settle(r) for r in refs], [False, False])
        self.account(("AAPL", "long", 20))
        self.assertEqual([self.settle(r) for r in refs], [True, True])

    def test_a_process_that_stood_still_does_not_send(self):
        d, o = self.ready()
        t = datetime.now(UTC)
        for wake, want in ((11, "refused"), (-1, "refused")):
            self.setUp()
            d, o = self.ready()
            t = datetime.now(UTC)
            times = iter((t, t + wake * SEC))
            self.assertEqual(self.send(d, o, clock=lambda: next(times)), A.Sent(want, "too_late_after_the_claim"))
            self.assertEqual((self.book.placed, self.waiting()), ([], [o.order_ref]))
        self.setUp()
        d, o = self.ready()
        t = datetime.now(UTC)
        times = iter((t, t + 9 * SEC))
        self.assertEqual(self.send(d, o, clock=lambda: next(times)).state, "handed_over")

    def test_wrong_questions(self):
        d, o = self.ready()
        with self.assertRaisesRegex(ValueError, "never claimed"):
            self.resolve(o.order_ref)
        self.assertFalse(self.settle(o.order_ref))
        self.send(d, o)
        for seen in (OrderLookup("other", True), None):
            with closing(self.conn()) as c, self.assertRaisesRegex(ValueError, "another reference"):
                A.resolve(c, o.order_ref, seen, looked_at=datetime.now(UTC))
        with closing(self.conn()) as c:
            c.execute("UPDATE risk_governor_state SET updated_by=updated_by")
            for f in (lambda: A.resolve(c, o.order_ref, self.book.look(o.order_ref), looked_at=datetime.now(UTC)), lambda: A.settle(c, o.order_ref, self.book.look(o.order_ref), now=datetime.now(UTC))):
                with self.assertRaisesRegex(ValueError, "another transaction"):
                    f()

    def test_a_killed_process(self):
        """The process really dies (``os._exit``), before the claim, between claim and sending, and right after sending. A new process then finds the truth."""
        code = textwrap.dedent("""
            import json, os, sqlite3, sys
            import _test_isolation; _test_isolation.install()
            import test_m22_c01_admission as X
            path, d, o, where, sent = sys.argv[1:]
            o = X.P.Order(**json.loads(o)); c = sqlite3.connect(path)
            def place(x):
                if where == "between": os._exit(9)
                open(sent, "a").write(x.entry.orderRef + chr(10)); os._exit(9)
            if where == "before":
                X.P.policy_digest = lambda conn: os._exit(9)
            X.A.send_once(c, d, o, X.legs(o), account="TESTACCOUNT", place=place, claimed_by="child")
            """)
        for where, claimed, arrived in (("before", False, False), ("between", True, False), ("after", True, True)):
            with self.subTest(where):
                self.setUp()
                self.limits()
                d, o = self.ready()
                out = self.path + ".sent"
                self.addCleanup(lambda p=out: Path(p).unlink(missing_ok=True))
                r = subprocess.run([sys.executable, "-c", code, self.path, d, json.dumps(dataclasses.asdict(o)), where, out], cwd=REPO, capture_output=True, text=True)
                self.assertEqual(r.returncode, 9, r.stderr[-800:])
                self.book.placed = Path(out).read_text().split() if Path(out).exists() else []
                self.assertEqual((self.waiting() == [o.order_ref], self.book.placed == [o.order_ref]), (claimed, arrived))
                again = self.send(d, o)
                if claimed:
                    self.assertEqual((again.state, len(self.book.placed)), ("unknown", int(arrived)))
                    self.assertTrue(self.blocked())
                    self.assertEqual(self.resolve(o.order_ref, 61), "arrived" if arrived else "not_arrived")
                    self.assertEqual(self.blocked(), arrived)
                else:
                    self.assertEqual((again.state, len(self.book.placed)), ("handed_over", 1))


class ThirdReview(Recovery):
    """Two findings of the independent review of 31 December."""

    def test_room_is_not_given_away_before_a_late_order_arrives(self):
        """The first order breaks off and is not to be seen after 61 seconds. A second one takes the room. Then the first turns up."""
        self.limits()
        d, first = self.ready()
        self.crash(d, first, "before")
        self.resolve(first.order_ref, 61)
        d, second = self.ready("MSFT")
        self.send(d, second)
        self.book.placed.append(first.order_ref)                                                   # late, but it is there
        self.resolve(first.order_ref, 90)
        at_stake = sum(o.quantity * 100.0 for o in (first, second) if o.order_ref in self.book.placed)
        self.assertLessEqual(at_stake, 1500.0)

    def test_shares_that_were_there_before_prove_nothing(self):
        """Ten shares are in the account already. The order buys ten more, but the reading still shows the old ten."""
        self.account(("AAPL", "long", 10))
        d, o = self.ready()
        self.send(d, o)
        self.book.fill(o.order_ref, "BUY", 10, datetime.now(UTC) - 10 * SEC)
        self.resolve(o.order_ref)
        self.account(("AAPL", "long", 10))
        self.assertFalse(self.settle(o.order_ref))
        self.assertEqual(self.waiting(), [o.order_ref])


class Random(Base):
    def test_whatever_happens_no_order_is_sent_twice_and_no_limit_is_broken(self):
        """Orders, crashes, blind and clear looks, fills, exits and account readings in random order. The broker keeps the truth."""
        self.limits(**{"ibkr.max_single_trade_amount": 1500.0, "ibkr.max_auto_trading_capital": 3200.0})
        g, orders, sent = random.Random(8), [], 0
        for step in range(600):
            what = g.choice(["new", "new", "again", "look", "look", "fill", "exit", "account"])
            pick = g.choice(orders[-5:]) if orders else None
            if what == "new":
                i = self.intent(symbol=g.choice(["AAPL", "MSFT"]), position_size=float(g.randint(3, 10)))
                r = self.ask(intent=i, terms=dict(protection=LEGS, contract="ibkr_conid:%d" % CONID[i.symbol]))[2]
                if not r["allow"]:
                    continue
                o = P.order_from(i, scope="ibkr_paper", order_ref=r["order_ref"], contract="ibkr_conid:%d" % CONID[i.symbol], protection=LEGS)
                s = self.crash(r["decision_id"], o, g.choice(["before", "after"])) if g.random() < 0.4 else self.send(r["decision_id"], o)
                if s.state != "refused":
                    orders.append((r["decision_id"], o))
                sent += s.state != "refused"
            elif pick is None:
                continue
            elif what == "again":
                self.assertEqual(self.send(*pick).state, "unknown")
            elif what == "look":
                self.book.readable = g.random() < 0.7
                self.resolve(pick[1].order_ref, g.choice([0, 61]))
                self.book.readable = True
            else:
                ref, q = pick[1].order_ref, pick[1].quantity
                held = {s: sum(f.qty if f.side == "BUY" else -f.qty for _, f in self.book.fills if f.symbol == s) for s in ("AAPL", "MSFT")}
                mine = [f.side for r, f in self.book.fills if r == ref]
                if what == "fill" and ref in self.book.placed and not mine:
                    self.book.fill(ref, "BUY", q, datetime.now(UTC) - 10 * SEC, pick[1].symbol)
                    self.book.status[ref] = "Filled"
                elif what == "exit" and mine == ["BUY"]:
                    self.book.fill(ref, "SELL", q, datetime.now(UTC) - 10 * SEC, pick[1].symbol)
                elif what == "account":
                    self.account(*[(s, "long", n) for s, n in held.items() if n])
                    for _, o in orders:
                        self.settle(o.order_ref)
            self.assertEqual(len(self.book.placed), len(set(self.book.placed)))
            gone = {r for r, f in self.book.fills if f.side == "SELL"}
            at_stake = sum(o.quantity * 100.0 for _, o in orders if o.order_ref in self.book.placed and o.order_ref not in gone)
            self.assertLessEqual(at_stake, 3200.0, step)
        self.assertGreater(sent, 25)
        self.assertGreater(len(gone), 5)
        self.assertTrue({"arrived", "not_arrived", "counted", "closed"} <= {e["kind"] for e in self.rows("risk_order_events")})

    crash = Recovery.crash


if __name__ == "__main__":
    unittest.main()

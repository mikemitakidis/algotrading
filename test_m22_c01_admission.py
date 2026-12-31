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
import tempfile
import textwrap
import threading
import time
import unittest
import unittest.mock
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as N

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.broker_allocation import save_policy  # noqa: E402
from bot.paper_loop_d2.broker_port import FillView, OrderLookup, OrderView  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.snapshot import assemble_snapshot  # noqa: E402
from bot.scanner_risk import admission as A  # noqa: E402
from bot.scanner_risk import operator_approval as O  # noqa: E402
from bot.scanner_risk import permits as P  # noqa: E402
from bot.scanner_risk import session_proof as S  # noqa: E402
from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT, IbkrLoopBroker  # noqa: E402
import test_m22_c01_scanner_risk_gate as T  # noqa: E402

UTC, SEC, REPO = timezone.utc, timedelta(seconds=1), Path(__file__).resolve().parent
LEGS = "entry MKT DAY; target LMT GTC; stop STP GTC"
CONID = {"AAPL": 265598, "MSFT": 272093}
SEED = 2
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
        self.fills.append((ref, FillView("0000e0d5.%04d.01.01" % len(self.fills), symbol, side, float(qty), 100.0, at.isoformat(), order_ref=ref, con_id=str(CONID[symbol]))))

    def look(self, ref, side="BUY", symbol=None):
        symbol = symbol or next((f.symbol for r, f in self.fills if r == ref), "AAPL")
        if not self.readable:
            return OrderLookup(ref, False, reasons=["executions_unavailable"])
        return OrderLookup(ref, True, [OrderView("41", symbol, side, 10.0, self.status.get(ref, "Submitted"), order_ref=ref, con_id=str(CONID[symbol]))] if ref in self.placed else [], [f for r, f in self.fills if r == ref])


class Broker:
    """What the broker library shows to the REAL adapter: the orders and shares of ``book``, plus ``old`` shares. Executions of another day are not listed."""

    def __init__(self, book, old=0.0, number=CONID["AAPL"]):
        self.book, self.old, self.number, self.fail, self.accounts, self.extra, self.asked = book, old, number, (), [EXPECTED_PAPER_ACCOUNT], [], []

    def managedAccounts(self):
        return self.accounts

    def _ask(self, name, answer):
        self.asked.append(name)
        if name in self.fail:
            raise TimeoutError(name)
        return answer

    def reqAllOpenOrders(self):
        return self._ask("open", [])

    def openTrades(self):
        return [N(order=N(orderId=41, permId=9, action="BUY", totalQuantity=10.0, orderRef=r, orderType="MKT", account=EXPECTED_PAPER_ACCOUNT, parentId=0), orderStatus=N(status="Submitted", permId=9), contract=N(symbol="AAPL", conId=self.number))
                for r in self.book.placed if not any(x == r for x, _ in self.book.fills)]

    def reqCompletedOrders(self, api_only):
        return self._ask("completed", [])

    def reqExecutions(self, f):
        return self._ask("executions", [])

    def positions(self, account=""):
        self._ask("positions", None)
        n = self.old + sum(f.qty if f.side == "BUY" else -f.qty for _, f in self.book.fills if f.con_id == str(self.number))
        return [N(account=EXPECTED_PAPER_ACCOUNT, contract=N(symbol="AAPL", conId=self.number), position=n, avgCost=1.0)] * (n != 0) + self.extra

    def disconnect(self):
        pass


def key(who="operator", made={}):                                          # noqa: B006
    """A real key, made once per test run. The private half never leaves the temporary folder."""
    if not made:
        made["folder"] = tempfile.TemporaryDirectory()
    if who not in made:
        made[who] = Path(made["folder"].name) / who
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(made[who])], check=True, stdin=subprocess.DEVNULL)
    return made[who], " ".join(Path(str(made[who]) + ".pub").read_text().split()[:2])


class Base(T.Base):
    def setUp(self):
        super().setUp()
        self.book = Book()
        self.later = timedelta(0)                                          # how far the clock of the module is ahead
        real = A._now
        for patch in (unittest.mock.patch.object(A, "_now", side_effect=lambda: real() + self.later), unittest.mock.patch.object(O, "OPERATOR_KEY", key()[1])):
            patch.start()
            self.addCleanup(patch.stop)

    def signed(self, subject, who="operator", step="release_missing_order", number="release-0001", now=None):
        now = now or datetime.now(UTC) + self.later
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = Path(d.name) / "approval.txt"
        p.write_text(O.text(step, number, *((now + m * 60 * SEC).strftime("%Y-%m-%dT%H:%M:%SZ") for m in (-5, 60)), subject))
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key(who)[0]), "-n", O.NAMESPACE, str(p)], check=True, stdin=subprocess.DEVNULL, capture_output=True)
        return str(p)

    def adapter(self, ib=None, **kw):
        return IbkrLoopBroker(**dict(dict(ib_factory=lambda: ib or Broker(self.book), get_params=lambda: ("127.0.0.1", 4002, EXPECTED_PAPER_ACCOUNT, 18), is_live=lambda: False, clock=A._now), **kw))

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
            self.later, old = max(self.later, after * SEC), self.later
            try:
                return A.resolve(c, ref, seen or self.book.look(ref), looked_at=datetime.now(UTC) + after * SEC)
            finally:
                self.later = old

    def trades(self, symbol="AAPL", **kw):
        """Everything that was executed in the contract, by whomever."""
        now = datetime.now(UTC)
        d = dict(scope="ibkr_paper", contract="ibkr_conid:%d" % CONID[symbol], since=now - 3600 * SEC, until=now + SEC, complete=True, fills=tuple(f for _, f in self.book.fills if f.symbol == symbol))
        return A.Executions(**dict(d, **kw))

    def settle(self, ref, trades=None, **kw):
        with closing(self.conn()) as c:
            return A.settle(c, ref, trades or self.trades(**kw), now=datetime.now(UTC))

    def release(self, ref, days=1.0, gone=True, gateway=("b" * 32, 3600.0), broker=None, approval=None, ib=None, subject=None, **kw):
        """As the operator does it: ``days`` later, after the sending program (this one, in the tests) and the gateway of then have ended."""
        self.later, self.gateway, old = timedelta(days=days), gateway, (self.later, self.gateway)
        try:
            with closing(self.conn()) as c, unittest.mock.patch.object(S, "_started", side_effect=FileNotFoundError if gone else S._started):
                return A.release(c, ref, broker=broker or self.adapter(ib), approval=approval or self.signed(dict(A.release_subject(c, ref), **(subject or {})), **kw))
        finally:
            self.later, self.gateway = old

    def late_reading(self):
        """The first reading of the account lies well before everything that follows."""
        self.account(*getattr(self, "old", ()), at=datetime.now(UTC) - 60 * SEC)

    def waiting(self):
        with closing(self.conn()) as c:
            return [o["order_ref"] for o in P.unsettled(c)]

    def limits(self, **kw):
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**(kw or CAPS)))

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

    def account(self, *positions, at=None, numbers=True):
        """The next reading of the account, as the ingestion stores it. ``numbers=False``: as the IBKR reader of today delivers it."""
        from bot.risk_authority.ingest_exposure import ingest_exposure_once
        from bot.risk_authority.ingest_ibkr_exposure import IBKRExposureAdapter
        rows = [dict(dict(symbol=p[0], side=p[1], qty=float(p[2]), currency="USD", mark_price=100.0), **(dict(instrument_id=p[3] if len(p) > 3 else CONID.get(p[0], 1)) if numbers else {})) for p in positions]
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

    def test_not_seen_is_no_proof_however_long_it_lasts(self):
        self.limits()
        d, o = self.ready()
        self.crash(d, o, "before")
        self.assertEqual(self.resolve(o.order_ref, 59), "unknown")
        for after in (61, 3600, 86400 * 30):
            self.assertEqual(self.resolve(o.order_ref, after), "missing")
            self.assertEqual(self.waiting(), [o.order_ref])
        self.assertTrue(self.blocked())
        self.assertEqual((self.send(d, o).state, self.book.placed), ("unknown", []))
        self.assertEqual([e["kind"] for e in self.rows("risk_order_events")], ["missing"])
        self.assertGreater(A.MISSING_AFTER_SEC, 3 * A.SEND_WITHIN_SEC)

    def test_it_turns_up_after_all(self):
        self.limits()
        d, o = self.ready()
        self.crash(d, o, "before")
        self.resolve(o.order_ref, 61)
        self.book.placed.append(o.order_ref)
        self.assertEqual(self.resolve(o.order_ref, 90), "arrived")
        self.assertEqual(self.waiting(), [o.order_ref])
        self.assertTrue(self.blocked())
        self.book.placed.clear()
        self.assertEqual(self.resolve(o.order_ref, 99), "arrived")                                 # not seen any more: that undoes nothing
        self.assertEqual([e["kind"] for e in self.rows("risk_order_events")], ["missing", "arrived"])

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
        self.assertEqual((self.resolve(o.order_ref), self.waiting()), ("arrived", [o.order_ref]))  # it can become active again
        self.book.status[o.order_ref] = "ApiCancelled"
        self.assertEqual((self.resolve(o.order_ref), self.waiting()), ("rejected", []))
        self.assertEqual(self.resolve(o.order_ref, seen=dataclasses.replace(self.book.look(o.order_ref), complete=False)), "rejected")
        self.book.fill(o.order_ref, "BUY", 3, now)
        self.assertEqual((self.resolve(o.order_ref), self.waiting()), ("arrived", [o.order_ref]))  # a fill comes to light: open again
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
        with closing(self.conn()) as c, self.assertRaisesRegex(ValueError, "executions of the contract"):
            A.settle(c, o.order_ref, self.book.look(o.order_ref), now=datetime.now(UTC))
        with closing(self.conn()) as c:
            c.execute("UPDATE risk_governor_state SET updated_by=updated_by")
            for f in (lambda: A.resolve(c, o.order_ref, self.book.look(o.order_ref), looked_at=datetime.now(UTC)), lambda: A.settle(c, o.order_ref, self.trades(), now=datetime.now(UTC))):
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
            X.S._gateway = lambda scope: ('a' * 32, 3600.0)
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
                    self.assertEqual(self.resolve(o.order_ref, 61), "arrived" if arrived else "missing")
                    self.assertTrue(self.blocked())
                else:
                    self.assertEqual((again.state, len(self.book.placed)), ("handed_over", 1))


class ThirdReview(Base):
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

    def missing(self, read=True):
        self.limits()
        if read and hasattr(self, "old"):
            self.account(*self.old, at=datetime.now(UTC) - 60 * SEC)
        d, o = self.ready()
        self.crash(d, o, "before")
        self.assertEqual(self.resolve(o.order_ref, 61), "missing")
        return d, o

    def no_release(self, ref, why, **kw):
        with self.assertRaisesRegex(ValueError, why, msg=str(kw)):
            self.release(ref, **kw)
        self.assertEqual(self.waiting(), [ref])

    def test_only_the_operator_releases_a_missing_order(self):
        d, o = self.missing()
        ref = o.order_ref
        self.assertEqual(self.release(ref), "released")
        self.assertEqual((self.waiting(), self.resolve(ref, 2 * 86400)), ([], "released"))         # another look that finds nothing changes nothing
        e = json.loads(self.rows("risk_order_events")[-1]["evidence"])
        self.assertEqual(e, dict(approval="release-0001", gateway_session="b" * 32, held=0.0))
        self.assertEqual(self.send(d, o).state, "unknown")                                         # and still it is never sent
        self.assertFalse(self.blocked())
        with self.assertRaisesRegex(ValueError, "has not found"):
            self.release(ref)
        d, o = self.ready("MSFT", position_size=3.0)
        with self.assertRaisesRegex(ValueError, "has not found"):
            self.release(o.order_ref)                                                              # never claimed

    def test_a_release_needs_the_signature_for_this_very_order(self):
        d, o = self.missing()
        ref = o.order_ref
        claim = self.rows("risk_order_claims")[-1]
        with closing(self.conn()) as c:
            self.assertEqual(A.release_subject(c, ref), {"order": o.digest(), "claimed-at": claim["claimed_at_utc"], "scope": "ibkr_paper"})
        for kw in (dict(subject=dict(order="0" * 64)), dict(subject={"claimed-at": "2026-12-30T10:00:00+00:00"}), dict(subject=dict(scope="ibkr_live")), dict(step="paper_short_check")):
            self.no_release(ref, "for something else", **kw)
        self.no_release(ref, "not the operator's", who="assistant")
        self.no_release(ref, "not valid now", now=datetime.now(UTC))                               # signed for another day
        self.no_release(ref, "missing", approval="https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-1")
        with unittest.mock.patch.object(O, "OPERATOR_KEY", ""):
            self.no_release(ref, "no key of the operator")
        self.assertEqual(self.release(ref), "released")

    def test_nothing_is_released_while_the_sender_or_its_gateway_lives(self):
        d, o = self.missing()
        ref = o.order_ref
        self.no_release(ref, "program that sent the order is still running", gone=False)
        self.no_release(ref, "gateway session that carried the order is still running", gateway=("a" * 32, 90000.0))
        self.no_release(ref, "too young", gateway=("b" * 32, 59.9))
        self.no_release(ref, "too young", gateway=("b" * 32, float("nan")))
        calls = iter([("b" * 32, 3600.0), ("c" * 32, 3600.0)])
        with unittest.mock.patch.object(S, "_gateway", side_effect=lambda scope: next(calls)):     # it is started again during the look
            self.no_release(ref, "started again meanwhile")
        self.assertEqual(self.release(ref), "released")

    def test_the_broker_is_asked_by_the_release_itself(self):
        """Through the real adapter. The gateway does not list executions of yesterday: a filled order shows only in the shares."""
        d, o = self.missing()
        ref = o.order_ref
        for name in ("open", "completed", "executions", "positions"):
            ib = Broker(self.book)
            ib.fail = (name,)
            with self.assertRaises(Exception):
                self.release(ref, ib=ib)
            self.assertEqual(self.waiting(), [ref], name)
        two = Broker(self.book)
        two.accounts = [EXPECTED_PAPER_ACCOUNT, "U1"]
        with self.assertRaisesRegex(Exception, "not for the paper account alone"):
            self.release(ref, ib=two)
        self.no_release(ref, "does not hold what it held", ib=Broker(self.book, old=10.0))         # filled yesterday
        self.no_release(ref, "does not hold what it held", ib=Broker(self.book, old=-1.0))
        nameless = Broker(self.book)
        nameless.extra = [N(account=EXPECTED_PAPER_ACCOUNT, contract=N(symbol="AAPL", conId=0), position=10.0, avgCost=1.0)]
        self.no_release(ref, "without its contract number", ib=nameless)
        self.book.placed.append(ref)
        self.no_release(ref, "shows this order")
        self.book.placed.remove(ref)
        good = Broker(self.book, old=77.0, number=999)                                             # shares of another company do not matter
        self.assertEqual(self.release(ref, ib=good), "released")
        self.assertEqual(good.asked, ["open", "completed", "executions", "positions"] * 2)

    def test_an_order_that_shows_only_at_the_second_look(self):
        d, o = self.missing()
        ib = Broker(self.book)
        real, n = ib.openTrades, []
        ib.openTrades = lambda: n.append(1) or (self.book.placed.append(o.order_ref) if len(n) == 2 else None) or real()
        self.no_release(o.order_ref, "shows this order", ib=ib)

    def test_shares_that_were_there_before_must_be_there_still(self):
        self.old = (("AAPL", "long", 4),)
        d, o = self.missing()
        self.no_release(o.order_ref, "does not hold what it held")
        self.no_release(o.order_ref, "does not hold what it held", ib=Broker(self.book, old=14.0))
        self.assertEqual(self.release(o.order_ref, ib=Broker(self.book, old=4.0)), "released")

    def test_without_the_number_of_shares_before_only_an_empty_account_is_proof(self):
        """This is the state of today: the IBKR reader delivers no contract number."""
        self.account(("MSFT", "long", 1), at=datetime.now(UTC) - 60 * SEC, numbers=False)
        d, o = self.missing(read=False)
        self.assertIsNone(self.rows("risk_order_claims")[-1]["before_qty"])
        self.no_release(o.order_ref, "does not hold what it held", ib=Broker(self.book, old=1.0))
        self.assertEqual(self.release(o.order_ref), "released")

    def test_only_the_reviewed_adapter_of_the_paper_account(self):
        d, o = self.missing()

        class Friendly(IbkrLoopBroker):
            pass
        other = self.adapter(get_params=lambda: ("127.0.0.1", 4002, "DU1", 18), expected_account=None)
        for b in (unittest.mock.Mock(), other, Friendly(ib_factory=lambda: Broker(self.book), get_params=lambda: ("127.0.0.1", 4002, EXPECTED_PAPER_ACCOUNT, 18), is_live=lambda: False)):
            self.no_release(o.order_ref, "only the reviewed adapter", broker=b)

    def test_what_the_adapter_says_must_be_an_answer(self):
        d, o = self.missing()
        ref = o.order_ref
        for seen, why in ((None, "shows this order"), (OrderLookup("other", True), "shows this order"), (OrderLookup(ref, False), "completely"), (OrderLookup(ref, None), "completely"),
                          (OrderLookup(ref, False, reasons=[A.TOO_LONG_AGO, "executions_unavailable:x"]), "completely")):
            with unittest.mock.patch.object(IbkrLoopBroker, "lookup_order_ref", return_value=seen):
                self.no_release(ref, why)
        fill = FillView("x", "AAPL", "BUY", 1.0, 1.0, "t")
        with unittest.mock.patch.object(IbkrLoopBroker, "lookup_order_ref", return_value=OrderLookup(ref, True, [], [fill])) as look:
            self.no_release(ref, "shows this order")
        look.assert_called_once_with(ref, self.rows("risk_order_claims")[-1]["claimed_at_utc"])   # asked for the whole time since the claim

    def test_nobody_can_have_looked_in_the_future(self):
        d, o = self.ready()
        self.crash(d, o, "before")
        with closing(self.conn()) as c, self.assertRaisesRegex(ValueError, "in the future"):
            A.resolve(c, o.order_ref, OrderLookup(o.order_ref, True), looked_at=datetime.now(UTC) + 61 * SEC)
        self.assertEqual(self.rows("risk_order_events"), [])
        self.assertEqual(self.waiting(), [o.order_ref])

    def test_a_turn_during_the_release_is_noticed(self):
        d, o = self.missing()
        ib = Broker(self.book)
        real = ib.positions

        def positions(account=""):
            if ib.asked.count("positions") == 1:                                                   # another program finds the order at this moment
                seen = OrderLookup(o.order_ref, True, [OrderView("41", "AAPL", "BUY", 10.0, "Submitted", order_ref=o.order_ref, con_id=str(CONID["AAPL"]))])
                self.resolve(o.order_ref, seen=seen)
            return real(account)
        ib.positions = positions
        self.no_release(o.order_ref, "turned up meanwhile", ib=ib)

    def test_statements_of_the_caller_release_nothing(self):
        """The program that sent the order is this one, and it is running. The caller says that it has ended, and that it is tomorrow."""
        d, o = self.missing()
        future = datetime.now(UTC) + timedelta(days=1)
        with closing(self.conn()) as c:
            try:
                A.release(c, o.order_ref, OrderLookup(o.order_ref, True), looked_at=future, sender_ended_at=future - 3600 * SEC, operator="anybody", reason="it has ended, believe me")
            except (TypeError, ValueError):
                pass
        self.assertEqual(self.waiting(), [o.order_ref])

    def test_the_day_is_the_day_in_new_york(self):
        d, o = self.missing()
        claimed = datetime.fromisoformat(self.rows("risk_order_claims")[-1]["claimed_at_utc"]).astimezone(A.NEW_YORK)
        midnight = (claimed + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        left = (midnight - datetime.now(UTC)).total_seconds()
        if left > 120:
            self.no_release(o.order_ref, "could still arrive today", days=(left - 60) / 86400)
        self.assertEqual(self.release(o.order_ref, days=(left + 60) / 86400), "released")

    def test_a_released_order_that_turns_up_stops_everything(self):
        """The operator was wrong. The limit may be broken now, and no program can undo that; but nothing is added to it."""
        d, first = self.missing()
        self.release(first.order_ref)
        d, second = self.ready("MSFT")
        self.assertEqual(self.send(d, second).state, "handed_over")
        self.book.placed.append(first.order_ref)
        self.assertEqual(self.resolve(first.order_ref, 2 * 86400), "arrived")
        self.assertEqual(self.waiting(), [first.order_ref, second.order_ref])
        self.limits(**{"ibkr.max_single_trade_amount": 5000.0, "ibkr.max_auto_trading_capital": 50000.0})                # plenty of room, but
        d, third = self.ready("MSFT", position_size=3.0)
        self.assertEqual(self.send(d, third), A.Sent("refused", "an_order_turned_up_after_its_room_was_released"))
        self.book.status[first.order_ref] = "Cancelled"
        self.assertEqual(self.resolve(first.order_ref, 2 * 86400), "rejected")
        self.assertEqual(self.send(d, third).state, "handed_over")                                 # its end is proven: normal again

    def filled(self, *old, symbol="AAPL", qty=10):
        """An order that is bought in full 20 seconds ago, in an account that held ``old`` a minute ago."""
        self.account(*old, at=datetime.now(UTC) - 60 * SEC)
        d, o = self.ready(symbol, position_size=float(qty))
        self.assertEqual(self.send(d, o).state, "handed_over")
        self.book.fill(o.order_ref, "BUY", qty, datetime.now(UTC) - 20 * SEC, symbol)
        self.assertEqual(self.resolve(o.order_ref), "arrived")
        return o.order_ref

    def test_shares_that_were_there_before_prove_nothing(self):
        """Ten shares are in the account already. The order buys ten more, but the reading still shows the old ten."""
        ref = self.filled(("AAPL", "long", 10))
        for now in ((("AAPL", "long", 10),), (("AAPL", "long", 19),), (("AAPL", "long", 21),), (), (("AAPL", "short", 20),)):
            self.account(*now)
            self.assertFalse(self.settle(ref), now)
        self.assertEqual(self.waiting(), [ref])
        self.account(("AAPL", "long", 20))
        self.assertTrue(self.settle(ref))
        self.assertEqual((self.waiting(), self.settle(ref), self.resolve(ref)), ([], False, "counted"))
        e = json.loads(self.rows("risk_order_events")[-1]["evidence"])
        self.assertEqual((e["before"], e["executed"], e["after"], e["own"]), (10.0, 10.0, 20.0, 10.0))

    def test_the_same_ticker_is_not_the_same_contract(self):
        ref = self.filled()
        self.account(("AAPL", "long", 10, 999))                                                    # another paper with these letters
        self.assertFalse(self.settle(ref))
        self.account(("AAPL", "long", 10, 999), ("APPLE", "long", 10, CONID["AAPL"]))              # the letters do not matter, the number does
        self.assertTrue(self.settle(ref))
        ref = self.filled(("AAPL", "long", 7, 999))
        self.account(("AAPL", "long", 17, 999))
        self.assertFalse(self.settle(ref))

    def test_without_contract_numbers_nothing_is_settled(self):
        """That is how the IBKR reader delivers positions today."""
        ref = self.filled()
        self.account(("AAPL", "long", 10), numbers=False)
        self.assertFalse(self.settle(ref))
        self.account(("AAPL", "long", 10))
        self.assertTrue(self.settle(ref))
        self.account(("MSFT", "long", 1), at=datetime.now(UTC) - 60 * SEC, numbers=False)          # one position without a number could be this one
        d, o = self.ready()
        self.send(d, o)
        self.book.fill(o.order_ref, "BUY", 10, datetime.now(UTC) - 20 * SEC)
        self.resolve(o.order_ref)
        self.account(("MSFT", "long", 1), ("AAPL", "long", 10))
        self.assertFalse(self.settle(o.order_ref))
        self.assertEqual([r["before_qty"] for r in self.rows("risk_order_claims")], [0.0, None])

    def test_trades_of_others_are_part_of_the_sum(self):
        now = datetime.now(UTC)
        ref = self.filled(("AAPL", "long", 5))
        self.book.fill("by hand", "BUY", 4, now - 30 * SEC)
        self.book.fill("by hand", "SELL", 7, now - 15 * SEC)
        self.account(("AAPL", "long", 15))
        self.assertFalse(self.settle(ref))                                                         # 5 + 10 looks right, but 3 were sold by hand
        self.account(("AAPL", "long", 12))
        self.assertTrue(self.settle(ref))

    def test_every_doubt_about_the_executions(self):
        now = datetime.now(UTC)
        ref = self.filled()
        self.account(("AAPL", "long", 10))
        f = self.trades().fills[0]
        with_ = lambda **kw: dict(fills=(dataclasses.replace(f, **kw),))                           # noqa: E731
        for kw in (dict(complete=False), dict(complete=None), dict(scope="ibkr_live"), dict(contract="ibkr_conid:999"), dict(since=now - 30 * SEC), dict(until=now - SEC), dict(fills=()), with_(con_id=None), with_(con_id="999"), with_(side="B"),
                   with_(qty=0.0), with_(qty=float("nan")), with_(order_ref="other"), with_(qty=9.0), with_(side="SELL"), with_(time_utc=(now - 58 * SEC).isoformat()), with_(time_utc=(now - 2 * SEC).isoformat()), with_(time_utc=(now - 300 * SEC).isoformat()),
                   dict(fills=(f, f)), dict(fills=(f, dataclasses.replace(f, exec_id=f.exec_id[:-2] + "02")))):
            self.assertFalse(self.settle(ref, **kw), kw)
        with self.assertRaisesRegex(ValueError, "without zone"):
            self.settle(ref, **with_(time_utc=now.replace(tzinfo=None).isoformat()))
        half = tuple(dataclasses.replace(f, exec_id="0000e0d5.9%d.01.01" % k, qty=q) for k, q in enumerate((4.0, 6.0)))
        self.assertTrue(self.settle(ref, fills=half))                                              # two parts are fine

    def test_a_sum_that_is_right_by_chance(self):
        """In every case the numbers fit. One line of the list cannot be right, so the list proves nothing."""
        now = datetime.now(UTC)
        ref = self.filled(("AAPL", "long", 5))
        own = self.trades().fills[0]
        other = dataclasses.replace(own, exec_id="0000e0d5.7777.01.01", order_ref="by hand", qty=4.0)
        change = lambda f, **kw: dataclasses.replace(f, **kw)                                      # noqa: E731
        for why, after, fills in (("one trade twice", 23, (own, other, other)),
                                  ("a trade and its correction", 23, (own, other, change(other, exec_id="0000e0d5.7777.01.02"))),
                                  ("neither bought nor sold", 11, (own, change(other, side="B"))),
                                  ("a trade of nothing", 15, (own, change(other, qty=0.0))),
                                  ("more of this order after the reading", 15, (own, change(own, exec_id="0000e0d5.8888.01.01", qty=2.0, time_utc=(now + 20 * SEC).isoformat()))),
                                  ("this order sells already", 3, (change(own, qty=4.0), change(own, exec_id="0000e0d5.8888.01.01", side="SELL", qty=6.0)))):
            self.account(("AAPL", "long", after), at=now)
            self.assertFalse(self.settle(ref, fills=fills, until=now + 60 * SEC), why)
        self.account(("AAPL", "long", 15), at=now + 60 * SEC)
        self.assertFalse(self.settle(ref, until=now + 90 * SEC), "a reading from the future")
        self.account(("AAPL", "long", 19), at=now)
        self.assertTrue(self.settle(ref, fills=(own, other), until=now + 60 * SEC))

    def test_half_an_order_or_one_being_closed_is_not_settled(self):
        now = datetime.now(UTC)
        self.account(at=now - 60 * SEC)
        d, o = self.ready()
        self.send(d, o)
        self.book.fill(o.order_ref, "BUY", 6, now - 20 * SEC)
        self.account(("AAPL", "long", 6))
        self.assertFalse(self.settle(o.order_ref))                                                 # nobody has looked for it yet
        self.resolve(o.order_ref)
        self.assertFalse(self.settle(o.order_ref))
        self.book.fill(o.order_ref, "BUY", 4, now - 18 * SEC)
        self.book.fill(o.order_ref, "SELL", 10, now - 12 * SEC)
        self.account()
        self.assertFalse(self.settle(o.order_ref))
        self.assertEqual(self.resolve(o.order_ref), "closed")

    def test_two_orders_in_one_contract_each_need_their_own_shares(self):
        now = datetime.now(UTC)
        self.account(("AAPL", "long", 3), at=now - 60 * SEC)
        refs = []
        for k in range(2):
            d, o = self.ready()
            self.send(d, o)
            refs.append(o.order_ref)
            self.book.fill(o.order_ref, "BUY", 10, now - (20 + k) * SEC)
            self.resolve(o.order_ref)
        for q in (3, 10, 13, 20):
            self.account(("AAPL", "long", q))
            self.assertEqual([self.settle(x) for x in refs], [False, False], q)
        self.account(("AAPL", "long", 23))
        self.assertEqual([self.settle(x) for x in refs], [True, True])

    def test_an_end_is_only_proven_in_the_right_contract(self):
        d, o = self.ready()
        self.send(d, o)
        ref = o.order_ref
        for number in (None, "999"):
            wrong = [OrderView("41", "AAPL", "BUY", 10.0, "Cancelled", order_ref=ref, con_id=number)]
            self.assertEqual(self.resolve(ref, seen=OrderLookup(ref, True, wrong)), "arrived")
            both = [FillView("a%d" % k, "AAPL", side, 10.0, 1.0, "t", order_ref=ref, con_id=number) for k, side in enumerate(("BUY", "SELL"))]
            self.assertEqual(self.resolve(ref, seen=OrderLookup(ref, True, [], both)), "arrived")
        two = [OrderView(str(k), "AAPL", "BUY", 10.0, status, order_ref=ref, con_id=str(CONID["AAPL"])) for k, status in enumerate(("Cancelled", "Submitted"))]
        self.assertEqual(self.resolve(ref, seen=OrderLookup(ref, True, two)), "arrived")           # one of two entries is still working
        self.assertEqual(self.waiting(), [ref])

    def test_an_account_that_is_not_known_any_more(self):
        """Ten short before, ten bought: nothing is left. An unknown account also shows nothing, and that is something else."""
        ref = self.filled(("AAPL", "short", 10))
        self.account()
        with closing(self.conn()) as c, c:
            old = c.execute("SELECT lifecycle_json FROM daily_state_per_broker WHERE broker_scope='ibkr_paper'").fetchone()[0]
            c.execute("UPDATE daily_state_per_broker SET lifecycle_json=? WHERE broker_scope='ibkr_paper'", (json.dumps(dict(json.loads(old), exposure_status="exposure_unknown")),))
        self.assertFalse(self.settle(ref))
        with closing(self.conn()) as c, c:
            c.execute("UPDATE daily_state_per_broker SET lifecycle_json=? WHERE broker_scope='ibkr_paper'", (old,))
        self.assertTrue(self.settle(ref))


class SenderAndGateway(unittest.TestCase):
    """The measurements themselves, with real processes of this machine. Only the answer of systemd is given."""

    def setUp(self):
        self.gateway("a" * 32)

    def gateway(self, number, started_ago=3600.0, state="active", rc=0, text=None):
        since = int((time.clock_gettime(time.CLOCK_MONOTONIC) - started_ago) * 1e6)
        out = text if text is not None else "InvocationID=%s\nActiveState=%s\nActiveEnterTimestampMonotonic=%s\n" % (number, state, max(since, 1))
        real = subprocess.run
        self.enterContext(unittest.mock.patch.object(S.subprocess, "run", side_effect=lambda argv, **k: N(returncode=rc, stdout=out) if argv[0] == "systemctl" else real(argv, **k)))

    def no(self, why, sender, scope="ibkr_paper"):
        with self.assertRaisesRegex(S.NotProven, why):
            S.ended(sender, scope)

    def test_a_real_program_that_lives_and_then_ends(self):
        """The sender identifies itself in its own process. Then it is asked for from here."""
        code = ("import json, sys\nfrom bot.scanner_risk import session_proof as S\nS._gateway = lambda scope: ('a' * 32, 1.0)\nprint(S.identify('ibkr_paper'), flush=True)\nsys.stdin.read()\n")
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=REPO)
        self.addCleanup(p.stdout.close)
        try:
            sender = p.stdout.readline()
            self.assertEqual(json.loads(sender)["pid"], p.pid)
            self.assertGreater(int(json.loads(sender)["started"]), int(S._started(os.getpid())))   # started after this program
            self.assertNotIn(Path("/etc/machine-id").read_text().strip(), sender)                  # the machine's own number is not passed on
            with unittest.mock.patch.object(S, "SETTLED_SEC", 0.0):
                self.gateway("b" * 32)
                self.no("program that sent the order is still running", sender)
                p.stdin.close()
                p.wait(30)
                self.assertEqual(S.ended(sender, "ibkr_paper"), "b" * 32)
                self.gateway("a" * 32)
                self.no("gateway session that carried the order", sender)
        finally:
            p.kill()
            p.wait()

    def test_a_number_used_again_by_another_program(self):
        """Same process number, another start: that is another program."""
        s = json.loads(S.identify("ibkr_paper"))
        self.gateway("b" * 32, 61)
        self.no("still running", json.dumps(s))
        self.assertEqual(S.ended(json.dumps(dict(s, started="1")), "ibkr_paper"), "b" * 32)
        self.assertEqual(S.ended(json.dumps(dict(s, boot="0" * 36)), "ibkr_paper"), "b" * 32)      # the machine was started again since

    def test_what_cannot_be_measured_is_still_running(self):
        s = json.loads(S.identify("ibkr_paper"))
        gone = dict(s, started="1")
        self.gateway("b" * 32, 61)
        self.no("another machine", json.dumps(dict(gone, machine="x")))
        self.no("cannot be looked for from here", json.dumps(dict(gone, space="pid:[1]")))
        for k in s:
            self.no("not written down", json.dumps({x: v for x, v in gone.items() if x != k}))
            self.no("not written down", json.dumps(dict(gone, **{k: None})))
        for bad in (None, "", "[]", "x", json.dumps(dict(gone, pid="1")), json.dumps(dict(gone, pid=True)), json.dumps(dict(gone, pid=0))):
            self.no("not written down", bad)
        for scope in ("ibkr_live", "etoro_real", "etoro_demo", ""):
            self.no("no rule for this broker", json.dumps(gone), scope)
        with unittest.mock.patch("builtins.open", side_effect=PermissionError):
            self.no("does not answer", json.dumps(gone))
        self.gateway("b" * 32, 59)
        self.no("too young", json.dumps(gone))

    def test_what_systemd_must_say(self):
        gone = json.dumps(dict(json.loads(S.identify("ibkr_paper")), started="1"))
        good = "InvocationID=%s\nActiveState=active\nActiveEnterTimestampMonotonic=5\n" % ("b" * 32)
        for text, rc in ((good, 1), (good.replace("=active", "=activating"), 0), (good.replace("=active", "=inactive"), 0), (good.replace("b" * 32, ""), 0), (good.replace("=5", "=0"), 0), (good.replace("=5", "="), 0), ("", 0)):
            self.gateway(None, rc=rc, text=text)
            self.no("not running as a service", gone)
            with self.assertRaises(S.NotProven):
                S.identify("ibkr_paper")
        self.gateway(None, text=good)
        self.assertEqual(S.ended(gone, "ibkr_paper"), "b" * 32)
        with unittest.mock.patch.object(S.subprocess, "run", side_effect=FileNotFoundError):
            self.no("systemd does not answer", gone)

    def test_a_broker_without_a_gateway_of_its_own(self):
        self.assertIsNone(json.loads(S.identify("etoro_demo"))["gateway"])


class UnidentifiedSender(Base):
    def test_who_cannot_be_identified_may_not_send(self):
        d, o = self.ready()
        for name, error in (("_gateway", S.NotProven("x")), ("_machine", S.NotProven("x")), ("_started", FileNotFoundError())):
            with unittest.mock.patch.object(S, name, side_effect=error):
                self.assertEqual(self.send(d, o), A.Sent("refused", "sender_not_identified"))
        self.assertEqual((self.book.placed, self.rows("risk_order_claims")), ([], []))
        self.assertEqual(self.send(d, o).state, "handed_over")
        sender = json.loads(self.rows("risk_order_claims")[0]["sender"])
        self.assertEqual((sender["pid"], sender["gateway"], sender["started"]), (os.getpid(), "a" * 32, S._started(os.getpid())))


class Random(Base):
    def test_whatever_happens_no_order_is_sent_twice_and_no_limit_is_broken(self):
        """Orders, breakdowns, orders that arrive late, blind and clear looks, fills, exits and account readings in random order. The broker keeps the truth."""
        self.limits(**{"ibkr.max_single_trade_amount": 1500.0, "ibkr.max_auto_trading_capital": 3200.0})
        self.enterContext(unittest.mock.patch.object(A, "CLEAR_OF_READING_SEC", 0.0))               # here a second is a microsecond
        self.account()
        g, orders, sent, fate, refused = random.Random(SEED), [], 0, {}, 0
        for step in range(900):
            what = g.choice(["new", "new", "again", "look", "look", "fill", "fill", "exit", "account", "late", "operator"])
            pick = g.choice(orders[-6:]) if orders else None
            if what == "new":
                i = self.intent(symbol=g.choice(["AAPL", "MSFT"]), position_size=float(g.randint(3, 10)))
                r = self.ask(intent=i, terms=dict(protection=LEGS, contract="ibkr_conid:%d" % CONID[i.symbol]))[2]
                if not r["allow"]:
                    continue
                o = P.order_from(i, scope="ibkr_paper", order_ref=r["order_ref"], contract="ibkr_conid:%d" % CONID[i.symbol], protection=LEGS)
                s = self.crash(r["decision_id"], o, g.choice(["before", "after"])) if g.random() < 0.5 else self.send(r["decision_id"], o)
                if s.state != "refused":
                    orders.append((r["decision_id"], o))
                    if o.order_ref not in self.book.placed:
                        fate[o.order_ref] = g.choice(["late", "late", "never"])
                sent += s.state != "refused"
            elif pick is None:
                continue
            elif what == "again":
                self.assertEqual(self.send(*pick).state, "unknown")
            elif what == "look":
                self.book.readable = g.random() < 0.7
                self.resolve(pick[1].order_ref, g.choice([0, 61]), self.book.look(pick[1].order_ref, symbol=pick[1].symbol))
                self.book.readable = True
            elif what == "late":
                late = [r for r, f in fate.items() if f == "late" and r not in self.book.placed]
                if late:
                    self.book.placed.append(g.choice(late))
            elif what == "operator":
                for _, o in orders:                                                                # he has made sure that these can never arrive
                    if fate.get(o.order_ref) == "never" and self.rows("risk_order_events") and [e["kind"] for e in self.rows("risk_order_events") if e["order_ref"] == o.order_ref][-1:] == ["missing"]:
                        try:
                            self.release(o.order_ref)
                        except ValueError as e:                                                    # other orders have changed the shares meanwhile: no proof, no room
                            self.assertRegex(str(e), "does not hold what it held")
                            refused += 1
            else:
                ref, q, symbol = pick[1].order_ref, pick[1].quantity, pick[1].symbol
                mine = [f.side for r, f in self.book.fills if r == ref]
                if what == "fill" and ref in self.book.placed and not mine:
                    self.book.fill(ref, "BUY", q, datetime.now(UTC), symbol)
                    self.book.status[ref] = "Filled"
                elif what == "exit" and mine == ["BUY"]:
                    self.book.fill(ref, "SELL", q, datetime.now(UTC), symbol)
                elif what == "account":
                    held = {s: sum(f.qty if f.side == "BUY" else -f.qty for _, f in self.book.fills if f.symbol == s) for s in ("AAPL", "MSFT")}
                    self.account(*[(s, "long", n) for s, n in held.items() if n])
                    for _, o in orders:
                        self.settle(o.order_ref, symbol=o.symbol)
            self.assertEqual(len(self.book.placed), len(set(self.book.placed)))
            gone = {r for r, f in self.book.fills if f.side == "SELL"}
            at_stake = sum(o.quantity * 100.0 for _, o in orders if o.order_ref in self.book.placed and o.order_ref not in gone)
            self.assertLessEqual(at_stake, 3200.0, step)
        kinds = {e["kind"] for e in self.rows("risk_order_events")}
        self.assertEqual({"arrived", "missing", "released", "counted", "closed"} - kinds, set())
        turned_up = [r for r, f in fate.items() if f == "late" and r in self.book.placed]
        self.assertTrue(sent > 25 and len(gone) > 5 and len(turned_up) > 2 and refused, (sent, len(gone), len(turned_up), refused))


if __name__ == "__main__":
    unittest.main()

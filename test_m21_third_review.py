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

from bot.monitoring.checks import ALARM, CRITICAL, OK, check_unresolved_execution  # noqa: E402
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
        h.candidates = []                                                           # nobody else asks M14 in this run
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


class TheWaitingOrder(unittest.TestCase):
    """R56-9: an order may wait only as long as the same order would still be sent."""

    def row(self, h):
        return h.orders()[0]

    def test_while_everything_is_allowed_it_waits_and_m14_is_asked_each_time(self):
        h = waiting_entry(self)
        n = h.calls["risk"]
        h.tick(15)
        self.assertEqual((len(working(h, "entry")), h.calls["risk"] - n), (1, 1))
        o = self.row(h)
        self.assertEqual(h.last_risk_kw, dict(symbol="AAA", side="long", notional_usd=o["max_entry_price"], stop_loss=o["stop_loss"], take_profit=o["take_profit"]))

    def test_the_reason_is_kept_and_trading_goes_on_when_it_is_over(self):
        for change, undo, reason in ((dict(kill=True), dict(kill=False), "kill_switch"), (dict(d0=(False, "x")), dict(d0=(True, "")), "not_authorised"),
                                     (dict(risk=(False, "risk_authority_block:exposure_stale", None)), dict(risk=(True, "allow", "d")), "risk:risk_authority_block:exposure_stale")):
            s, h = loop_for(self)
            h = waiting_entry(self)
            for k, v in change.items():
                setattr(h, k, v)
            r = h.tick(15)
            o = self.row(h)
            self.assertEqual((o["state"], o["withdraw_reason"], r["withdrawn"], s.kinds(h)), ("REJECTED", reason, [o["client_ref"]], ["BASELINE"]))
            self.assertIn("withdrawn (%s)" % reason, o["note"])
            for k, v in undo.items():
                setattr(h, k, v)
            h.prices["AAA"] = 100.0
            del h.loop._quote_block
            self.assertTrue(h.tick(15)["entry"], change)                                # no permanent stop: it was only unknown for a while

    def test_what_cannot_be_asked_counts_as_no(self):
        for name in ("d0_gate", "risk_gate", "kill_switch_active"):
            h = waiting_entry(self)
            with mock.patch.object(h.loop, name, lambda *a, **k: 1 / 0):
                h.tick(15)
            self.assertEqual(working(h, "entry"), [], name)

    def test_nothing_new_before_the_old_order_is_settled(self):
        import dataclasses
        h = waiting_entry(self)
        h.loop.config = dataclasses.replace(h.loop.config, max_open_trades=5)
        h.broker.ignore_withdrawal = True
        no = h.broker.account_snapshot
        no_reading(h)
        h.tick(15)
        h.broker.account_snapshot = no
        self.assertEqual(h.tick(15)["entry_block"], "withdrawal_pending")
        self.assertEqual(h.submits(), 1)

    def test_not_filled_in_time(self):
        """It stayed at the broker until somebody looked, and every such order cost a day."""
        h = waiting_entry(self)
        h.candidates = []
        h.tick(15)
        self.assertEqual(len(working(h, "entry")), 1)
        h.tick(15), h.tick(15)
        o = self.row(h)
        self.assertEqual((o["state"], o["withdraw_reason"], working(h, "entry"), position(h)), ("REJECTED", "not_filled_in_time", [], 0.0))
        h = waiting_entry(self, fill=0.4)
        h.candidates = []
        for _ in range(3):
            h.tick(15)
        self.assertEqual((self.row(h)["state"], h.outcomes()[0]["exit_reason"], position(h)), ("CLOSED", "stopped_part_fill", 0.0))

    def test_a_crash_between_the_wish_and_the_broker(self):
        h = waiting_entry(self)
        no_reading(h)
        h.broker.fail_once["withdraw_entry"] = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            h.tick(15)
        self.assertEqual((self.row(h)["withdraw_reason"], len(working(h, "entry"))), ("no_account_value_of_now", 1))
        h.loop = h.make_loop()
        h.loop.pid_alive = lambda pid: False
        h.tick(15)
        self.assertEqual(working(h, "entry"), [])


class TheExits(unittest.TestCase):
    """An open trade is protected only by exits that the broker shows as working."""

    def row(self, h):
        return h.orders()[0]

    def open_trade(self):
        s, h = loop_for(self)
        s.tick(h)
        h.tick(15)
        self.assertEqual((self.row(h)["state"], self.row(h)["exits_unproven_since_utc"]), ("OPEN", None))
        return s, h

    def lose(self, h, *kinds, status="Cancelled"):
        for o in h.broker._s["orders"]:
            if o["kind"] in kinds:
                o["status"] = status

    def test_a_missing_exit_is_a_critical_alarm_at_once_and_nothing_new(self):
        for kinds in (("stop_loss",), ("take_profit",), ("stop_loss", "take_profit")):
            s, h = self.open_trade()
            self.lose(h, *kinds)
            r = h.tick(15)
            self.assertEqual((r["entry_block"], self.row(h)["state"], position(h)), ("exits_not_proven", "OPEN", 1.0))        # not sold: a person decides
            self.assertEqual(r["errors"], ["exits_not_proven:AAA:" + ",".join(k for k in ("take_profit", "stop_loss") if k in kinds)])
            c = check_unresolved_execution(h.orders(), h.clock())
            self.assertEqual((c.status, c.severity, "no proven take-profit and stop-loss" in c.detail), (ALARM, CRITICAL, True))
            first = self.row(h)["exits_unproven_since_utc"]
            h.tick(15)
            self.assertEqual(self.row(h)["exits_unproven_since_utc"], first)
            self.lose(h, *kinds, status="Submitted")
            self.assertEqual(h.tick(15)["entry_block"], "max_open_trades")
            self.assertEqual((self.row(h)["exits_unproven_since_utc"], check_unresolved_execution(h.orders(), h.clock()).status), (None, OK))

    def test_every_state_that_is_no_protection(self):
        for status in ("PendingCancel", "PendingSubmit", "Inactive", "ApiPending", "Filled"):
            s, h = self.open_trade()
            self.lose(h, "stop_loss", status=status)
            h.loop._maintenance(h.clock(), "slot:x", {k: [] for k in ("recovered", "opened", "closed", "review", "fees_finalized", "errors")})
            self.assertTrue(self.row(h)["exits_unproven_since_utc"], status)
        s, h = self.open_trade()
        next(o for o in h.broker._s["orders"] if o["kind"] == "stop_loss")["qty"] = 0.5                                       # too small
        self.assertEqual(h.tick(15)["entry_block"], "exits_not_proven")

    def test_an_incomplete_view_sells_nothing_even_after_a_stop(self):
        s, h = self.open_trade()
        self.lose(h, "stop_loss", "take_profit")
        real = h.broker.lookup_order_ref
        import dataclasses
        h.broker.lookup_order_ref = lambda *a: dataclasses.replace(real(*a), complete=False, reasons=["x"])
        S2.stop(self, h)
        self.assertEqual((position(h), self.row(h)["state"]), (1.0, "OPEN"))
        self.assertTrue(self.row(h)["exits_unproven_since_utc"])
        h.broker.lookup_order_ref = real
        h.tick(15)
        self.assertEqual((position(h), h.outcomes()[0]["exit_reason"]), (0.0, "stopped_without_exits"))

    def test_after_the_stop_an_open_trade_with_exits_goes_on(self):
        s, h = self.open_trade()
        S2.stop(self, h)
        h.tick(15)
        self.assertEqual((position(h), self.row(h)["state"]), (1.0, "OPEN"))
        h.prices["AAA"] = 94.0
        self.assertEqual(h.tick(15)["closed"][0]["exit_reason"], "stop_loss")

    def test_bought_completely_while_withdrawn_and_the_kill_switch_is_on(self):
        h = waiting_entry(self)
        lost_exits(h)
        h.kill = True
        h.broker.fail_always["flatten_owned"] = RuntimeError("kill switch")
        h.tick(15)
        self.assertEqual(check_unresolved_execution(h.orders(), h.clock()).status, ALARM)                                    # cannot be sold: called at once
        self.assertTrue(self.row(h)["exits_unproven_since_utc"])

    def test_bought_completely_while_withdrawn_for_a_passing_reason(self):
        s, _ = loop_for(self)
        h = waiting_entry(self)
        h.candidates = []
        lost_exits(h)
        h.d0 = (False, "expired")
        h.tick(15)
        self.assertEqual((position(h), h.outcomes()[0]["exit_reason"], s.kinds(h)), (0.0, "stopped_without_exits", ["BASELINE"]))

    def test_bought_completely_while_a_person_was_to_look_at_it(self):
        h = waiting_entry(self)
        h.candidates = []
        h.broker.ignore_withdrawal = True
        for _ in range(6):
            h.tick(15)
        self.assertEqual(self.row(h)["state"], "NEEDS_REVIEW")
        h.broker.ignore_withdrawal = False
        lost_exits(h)
        h.tick(15)
        self.assertEqual((self.row(h)["state"], position(h)), ("CLOSED", 0.0))                                               # not left bare until he comes

    def test_an_exit_that_is_filled_during_the_look_is_a_normal_end(self):
        s, h = self.open_trade()
        real = h.broker.lookup_order_ref

        def look(*a):
            h.prices["AAA"] = 94.0
            return real(*a)
        h.broker.lookup_order_ref = look
        r = h.tick(15)
        self.assertEqual((r["closed"][0]["exit_reason"], self.row(h)["exits_unproven_since_utc"]), ("stop_loss", None))

    def test_a_withdrawal_that_hangs_is_an_alarm_at_once(self):
        h = waiting_entry(self)
        self.assertEqual(check_unresolved_execution(h.orders(), h.clock()).status, OK)
        h.broker.ignore_withdrawal = True
        no_reading(h)
        h.tick(15)
        c = check_unresolved_execution(h.orders(), h.clock())
        self.assertEqual((c.status, c.severity), (ALARM, CRITICAL))
        self.assertIn("waits at the broker although it is withdrawn", c.detail)


class TheCentre(unittest.TestCase):
    """R56-9: M14's state of the whole account is heard without a candidate."""

    def test_m14s_stop_without_a_candidate(self):
        s, h = loop_for(self)
        h.candidates = []
        h.central = ("stopped", "risk_halt:drawdown_0.1000:since_event_2")
        self.assertTrue(s.tick(h).startswith("risk_halt:m14:drawdown_throttle_hit"))
        s.tick(h)
        self.assertEqual((s.kinds(h), h.calls["risk"]), (["BASELINE", "HALT"], 0))                                           # written once
        h.central = ("ready", "")
        self.assertTrue(s.tick(h).startswith("risk_halt:"))

    def test_also_when_nothing_may_be_traded_and_before_an_order_is_looked_at(self):
        s, _ = loop_for(self)
        h = waiting_entry(self)
        h.d0, h.central = (False, "x"), ("stopped", "x")
        h.tick(15)
        self.assertEqual((s.kinds(h), working(h, "entry"), h.orders()[0]["withdraw_reason"][:24]), (["BASELINE", "HALT"], [], "risk_halt:m14:drawdown_t"))

    def test_unknown_is_no_new_trade(self):
        for state, want in ((("unknown", "refresh:pnl"), "central_unknown:refresh:pnl"), (("fine", ""), "central_unknown:invalid_result"), (None, "central_unknown:TypeError")):
            s, h = loop_for(self)
            h.central = state
            self.assertEqual((s.tick(h), h.submits(), s.kinds(h)), (want, 0, ["BASELINE"]))

    def test_without_it_only_a_simulation_trades(self):
        s, h = loop_for(self)
        h.loop.central = None
        self.assertEqual(s.tick(h), "central_unknown:not_wired")
        import test_m21_1extra_d2_3_learning_loop as D23
        h = D23.LoopHarness(self)
        h.loop.central = None
        self.assertTrue(h.tick()["entry"])

    def test_every_answer_of_m14s_record(self):
        import tempfile
        from bot.paper_loop_d2 import central_risk as Z, risk_halt as R, stop_witness as W
        O.install(self)
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        db, now = d + "/signals.db", [datetime(2027, 1, 19, 15, tzinfo=UTC)]

        def read(value=100_000.0, seconds=0):
            at = (now[0] + timedelta(seconds=seconds)).isoformat()
            with contextlib.closing(sqlite3.connect(db)) as c, c:
                c.execute("INSERT OR IGNORE INTO m14_equity_readings VALUES (?,?,'DU1',?,'USD','ibkr_paper')", (at + str(value), at, value))
                R.write_down(c, at_utc=at, account="DU1", data_source="ibkr_paper", limit=0.1, store=R.M14)
                c.commit()
                W.save(c, W.place(db), stopped=False, peak=1e5, store=R.M14, checked=True)
            return True, "read"
        answer = [read]
        central = Z.make_central(db_path=db, refresher=lambda: answer[0](), clock=lambda: now[0])
        self.assertEqual(central(False), ("unknown", "the record of permanent stops cannot be read: OperationalError"))        # no database
        with contextlib.closing(sqlite3.connect(db)) as c:
            O.m14_starting_point(c, "DU1", 100_000.0)
        read()
        self.assertEqual((central(False), central(True)), (("ready", "ready"), ("ready", "ready")))
        for bad, why in ((lambda: (False, "rc_1"), "refresh:rc_1"), (lambda: None, "refresh:invalid_result"), (lambda: 1 / 0, "refresh:ZeroDivisionError")):
            answer[0] = bad
            self.assertEqual(central(True), ("unknown", why))
        answer[0] = lambda: (True, "read")                                                                                    # says so, and wrote nothing
        now[0] += timedelta(minutes=15)
        self.assertEqual((central(True), central(False)), (("unknown", "no_account_value_of_now"), ("ready", "ready")))
        answer[0] = lambda: read(seconds=60)                                                                                  # from the future
        self.assertEqual(central(True)[1], "no_account_value_of_now")
        now[0] += timedelta(minutes=15)
        answer[0] = lambda: (read(80_000.0), (False, "x"))[1]
        self.assertEqual(central(True)[0], "stopped")                                                                         # a stop is heard whatever else fails
        self.assertEqual(central(False)[0], "stopped")

    def test_when_the_data_are_read_anew(self):
        s, h = loop_for(self)
        s.tick(h)
        self.assertEqual(h.central_asked, [False, True])                                                                     # every run; anew before a trade
        h.tick(15)
        self.assertEqual(h.central_asked[2:], [False, True])                                                                 # also with an open trade: M14's evidence for the day
        h.prices["AAA"], h.candidates = 94.0, []
        h.tick(15)
        self.assertEqual(h.central_asked[4:], [False, True, True])                                                           # and after a closed trade
        h.d1 = (False, "market_closed")
        h.tick(15)
        self.assertEqual(h.central_asked[7:], [False])

    def test_one_reading_for_both_questions(self):
        from bot.paper_loop_d2.central_risk import Reread
        t, got, n = [0.0], [(True, "x")], []
        r = Reread(lambda: (n.append(1), got[0])[1], reuse_sec=60.0, monotonic=lambda: t[0])
        r.now()
        t[0] = 60.0
        self.assertEqual((r(), len(n)), ((True, "read_in_this_run"), 1))
        t[0] = 60.1
        r()
        self.assertEqual(len(n), 2)
        r.now()
        self.assertEqual(len(n), 3)                                                                                          # the centre always reads
        got[0] = (False, "gone")
        r.now()
        self.assertEqual((r(), len(n)), ((False, "gone"), 5))                                                                # a failure is never kept

    def test_the_program_wires_it(self):
        src = (Path(__file__).parent / "tools/paper_loop/m21_1extra_d2_3_scheduler.py").read_text()
        self.assertIn("central=make_central(db_path=signals_db, refresher=refresher.now)", src)
        self.assertIn("central_unknown:", (Path(__file__).parent / "bot/monitoring/risk_data.py").read_text())


class TheLossOfTheDay(unittest.TestCase):
    """R56-10."""
    DAY = datetime(2027, 1, 19, tzinfo=UTC)
    trade = TheFindings.trade

    def at(self, text):
        return datetime.fromisoformat("2027-01-20T%s:00+00:00" % text)

    def test_the_order_of_the_day(self):
        L = [(self.DAY, 10.0)]
        t, f = self.trade, H.R.loss_limit
        for orders, limits, account, want in (
                ([], L, 0.0, False), ([], L, 10.0, True), ([], L, 9.99, False), ([], L, None, None), ([], [], 0.0, None),
                ([t(92.0, "16:00")], L, 0.0, True), ([t(92.01, "16:00")], L, 0.0, False), ([t(92.01, "16:00")], L, None, None), ([t(92.0, "16:00")], L, None, True),
                ([t(120.0, "16:00"), t(85.0, "17:00")], L, 0.0, False),                                       # the gain came first
                ([t(85.0, "16:00"), t(120.0, "17:00")], L, 0.0, True),
                ([t(95.0, "16:00"), t(95.0, "17:00"), t(150.0, "18:00")], L, 0.0, True),                       # two small ones together
                ([t(108.0, "16:00", direction="short")], L, 0.0, True),
                ([t(50.0, "16:00", state="OPEN", exit_filled_at_utc=None)], L, 0.0, False),
                ([t(50.0, "16:00", state="OPEN", exit_filled_at_utc=None, entry_fees=10.0)], L, 0.0, True),    # the commission of a purchase counts on its day
                ([t(92.5, "16:00", entry_filled_at_utc="2027-01-19T15:00:00+00:00")], L, 0.0, False), ([t(91.0, "16:00", entry_filled_at_utc="2027-01-19T15:00:00+00:00")], [(self.DAY, 11.0)], 0.0, True),
                ([t(99.0, "16:00", exit_fees=None)], L, 0.0, None), ([t(99.0, "16:00", entry_fees=float("nan"))], L, 0.0, None), ([t(None, "16:00")], L, 0.0, None)):
            self.assertIs(f(orders, limits, ROW, account), want, (orders, limits, account))

    def test_the_limit_in_force(self):
        f, t = H.R.loss_limit, self.trade
        loss = [t(70.0, "16:00")]                                                                            # 32 with commissions
        for limits, want in (([(self.DAY, 50.0), (self.at("15:30"), 20.0)], True), ([(self.DAY, 50.0), (self.at("17:00"), 20.0)], True),       # lowered after the loss: reached at that moment
                             ([(self.DAY, 20.0), (self.at("15:30"), 50.0)], False), ([(self.DAY, 20.0), (self.at("16:30"), 50.0)], True), ([(self.DAY, None), (self.at("15:30"), 50.0)], None),
                             ([(self.DAY, 50.0), (self.at("15:00"), None), (self.at("15:30"), 50.0)], None), ([(self.DAY, None), (self.at("14:00"), 50.0)], False)):
            self.assertIs(f(loss, limits, ROW), want, limits)
        self.assertIs(f([], [(self.DAY, 20.0), (self.at("16:30"), 50.0)], ROW, 30.0), True)                   # when M14 saw it is not known: the lowest limit of the day

    def test_signed_and_stored(self):
        rec = lambda at, v, service=True: dict(at=self.at(at), by_service=service, operation={"loss_limit": v})                       # noqa: E731
        signed = [(self.DAY, 100.0), (self.at("16:00"), 300.0)]
        got = H.R.in_force(signed, [rec("14:00", 100.0), rec("15:00", 60.0), rec("15:30", 1.0, False), rec("17:00", 300.0), rec("18:00", None), rec("18:30", 0.0), rec("19:00", 500.0)])
        self.assertEqual(got, [(self.DAY, None), (self.at("14:00"), 100.0), (self.at("15:00"), 60.0), (self.at("17:00"), 300.0), (self.at("18:00"), None), (self.at("19:00"), 300.0)])
        self.assertEqual([v for _, v in H.R.in_force([], [rec("14:00", 100.0)])], [None])
        self.assertEqual([v for _, v in H.R.in_force(signed, None)], [None])

    def verdict(self, t, day=20):
        import re
        return re.search(r"2027-01-%d  (QUALIFIES|DOES NOT QUALIFY|UNKNOWN) *(.*)" % day, t.go("judge")[1]).groups()

    def program(self):
        t = S2.TheFindings.program(self)
        self.assertEqual(self.verdict(t)[0], "QUALIFIES")
        return t

    def test_a_loss_that_is_not_of_this_loop(self):
        t = self.program()
        t.account_loss("2027-01-20", worst=1000.0)
        self.assertEqual(self.verdict(t), ("DOES NOT QUALIFY", "the daily loss limit was reached"))
        o = t.go("judge")[1]
        self.assertIn("qualifying days: 2 of 20; unattended days in a row: 1 now, longest 1 of 10", o)                       # decided by the owner: the days before it stay, the row begins again

    def test_m14s_record_must_reach_to_the_end_of_the_day(self):
        for at, want in (("20:00", "QUALIFIES"), ("19:59", "UNKNOWN")):
            t = self.program()
            t.account_loss("2027-01-20", at=at)
            self.assertEqual(self.verdict(t)[0], want, at)
        for worst in (None, "0", True, -1.0, float("nan")):
            t.account_loss("2027-01-20", worst=worst)
            self.assertEqual(self.verdict(t)[0], "UNKNOWN", worst)
        t = self.program()
        with contextlib.closing(sqlite3.connect(t.data / "signals.db")) as c, c:
            c.execute("UPDATE daily_state_per_broker SET broker_scope='ibkr_live' WHERE date='2027-01-20'")          # another account is no evidence
        self.assertEqual(self.verdict(t), ("UNKNOWN", "the loss of the day cannot be proven"))

    def test_a_damaged_record_of_m14s_stops_alone_is_no_qualifying_day(self):
        t = self.program()
        with contextlib.closing(sqlite3.connect(t.data / "signals.db")) as c, c:
            c.execute("CREATE TABLE m14_risk_events (n INTEGER)")                                            # everything else can be read
        self.assertEqual(self.verdict(t), ("UNKNOWN", "the record of permanent stops cannot be read"))

    def test_the_lower_limit_of_the_page_counts(self):
        t = S2.H.TheProgram("test_three_days")
        t.setUp()
        self.addCleanup(t.doCleanups)
        t.m.policy["ibkr"]["max_daily_loss"] = 40.0                                                           # stored lower than signed (1000), before day 1
        t.m.save()
        t.register()
        t.live()
        t.account_loss("2027-01-20", worst=40.0)
        self.assertEqual(self.verdict(t)[0], "DOES NOT QUALIFY")


class TheCheckpoint(unittest.TestCase):
    """The whole server put back: only a file that was kept elsewhere shows it."""

    def files(self, h):
        return [Path(h.db), h.loop.journal.witness]

    def test_the_whole_server_put_back(self):
        s, h = loop_for(self)
        candidates, h.candidates = h.candidates, []
        s.tick(h, 100_000.0)
        for f in self.files(h):
            shutil.copy(f, str(f) + ".old")
        s.tick(h, 104_000.0)
        away = h.db + ".checkpoint"
        self.assertEqual(s.tool(h, "--checkpoint", away)[0], 0)
        self.assertEqual(s.tool(h, "--checkpoint", away)[0], 2)                                               # never over an older one
        self.assertNotIn(h.broker.account, Path(away).read_text())
        self.assertEqual(s.tool(h, "--compare", away)[0], 0)
        s.tick(h, 103_000.0)
        self.assertEqual(s.tool(h, "--compare", away)[0], 0)                                                  # newer is fine
        for f in self.files(h):
            shutil.copy(str(f) + ".old", f)
        h.candidates = candidates
        s.restart(h)
        self.assertEqual(s.tool(h)[0], 0)                                                                     # the program itself sees nothing
        newer = Path(str(h.loop.journal.witness) + ".keep")
        shutil.copy(h.loop.journal.witness, newer)
        shutil.copy(away, h.loop.journal.witness)                                                             # only the database is old: no checkpoint of that
        self.assertEqual(s.tool(h, "--checkpoint", h.db + ".wrong")[0], 2)
        shutil.copy(newer, h.loop.journal.witness)
        rc, out = s.tool(h, "--compare", away)
        self.assertEqual((rc, "NOT THE LATEST: older" in out, s.kinds(h)), (1, True, ["BASELINE"]))
        self.assertEqual(s.tool(h, "--compare", away, "--write")[0], 1)
        self.assertEqual(s.kinds(h), ["BASELINE", "HALT"])
        self.assertTrue(s.tick(h, 100_000.0).startswith("risk_halt:journal_not_the_latest:older:it_was_running"))
        self.assertEqual(s.approve(h, "--peak", "100000"), (2, "no text"))                                    # the highest value known then is kept
        self.assertEqual(s.approve(h)[0], 0)
        self.assertEqual(s.tick(h), "entered")

    def test_a_checkpoint_that_cannot_be_used(self):
        s, h = loop_for(self)
        s.tick(h, 100_000.0)
        bad = Path(h.db + ".bad")
        bad.write_text("{}")
        for f in (bad, h.db + ".none"):
            self.assertEqual(s.tool(h, "--compare", str(f), "--write")[0], 2)
        h.loop.journal.witness.unlink()
        self.assertEqual(s.tool(h, "--checkpoint", h.db + ".c")[0], 2)
        self.assertEqual(s.kinds(h), ["BASELINE"])

    def test_every_damaged_witness_is_unreadable(self):
        from bot.paper_loop_d2 import stop_witness as W
        s, h = loop_for(self)
        s.tick(h, 100_000.0)
        w = h.loop.journal.witness
        good = json.loads(w.read_text())
        for change in (dict(stopped="no"), dict(stopped=0), dict(peak="100000"), dict(peak=True), dict(peak=float("inf")), dict(events=-1), dict(reading=1.0), dict(id=None), dict(events_sha256=5), dict(orders_until=None), dict(more=1)):
            w.write_text(json.dumps(dict(good, **change)))
            with contextlib.closing(sqlite3.connect(h.db)) as c:
                self.assertEqual(W.why_not_latest(c, w), "unreadable", change)
        s.tick(h, 100_000.0)
        self.assertEqual(s.kinds(h), ["BASELINE", "HALT"])

    def test_before_he_signs_he_is_told_to_compare(self):
        import io
        from tools.paper_loop import permanent_stop as T
        s, h = loop_for(self)
        s.tick(h, 100_000.0)
        from bot.paper_loop_d2 import risk_halt as R
        when = ("n-00000001", "2027-01-19T12:00:00Z", "2027-01-19T13:00:00Z")
        for why, told in (("drawdown_0.1", False), ("restored_from_backup:x", True)):
            with contextlib.closing(sqlite3.connect(h.db)) as c, c:
                R.add(c, R.HALT, at_utc="t", account=h.broker.account, data_source="ibkr_paper", why=why)
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                self.assertEqual(T.main(["--db", h.db, "--text", *when]), 0)
            self.assertEqual(("compare the broker's own statement" in err.getvalue(), "compare" in out.getvalue()), (told, False))


class TheValue(unittest.TestCase):
    """R56-11."""

    def test_nothing_left_before_the_first_signature(self):
        s, h = loop_for(self, start=None)
        for v in (-1.0, 100_000.0):
            self.assertTrue(s.tick(h, v).startswith("risk_halt:nothing_left"), v)
        self.assertEqual(s.kinds(h), ["HALT"])
        self.assertEqual(s.approve(h)[0], 0)
        self.assertEqual((s.kinds(h), s.tick(h)), (["HALT", "RESET"], "entered"))

    def test_the_numbers_beside_a_stop(self):
        from bot.paper_loop_d2 import risk_halt as R
        s, h = loop_for(self)
        for v in (104_000.0, -3.0, 95_000.0):
            s.tick(h, v)
        with contextlib.closing(sqlite3.connect(h.db)) as c:
            got = R.look(c, account=h.broker.account, data_source="ibkr_paper", limit=0.1)
        self.assertEqual((got["top"], got["last"], got["stopped"]), (104_000.0, 95_000.0, True))

    def test_the_simulation_too(self):
        import test_m21_1extra_d2_3_learning_loop as D23
        import test_m21_a50_corrections as A50
        h = D23.LoopHarness(self)
        A50.TheLoop.snapshot(self, h, 0.0, "USD")
        self.assertTrue(h.tick()["entry_block"].startswith("risk_halt:drawdown_1.0000"))

    def test_a_simulated_reading_beside_a_real_account(self):
        """Survivor "J: simulated witnessed": a simulated reading neither asks nor changes the witness of the real one."""
        from bot.paper_loop_d2 import stop_witness as W
        from bot.paper_loop_d2.broker_port import AccountSnapshot
        s, h = loop_for(self)
        s.tick(h, 100_000.0)
        before = h.loop.journal.witness.read_text()
        with mock.patch.object(W, "why_not_latest", side_effect=AssertionError("asked")):
            h.loop.journal.record_equity(cycle_key="k", now=h.clock(), max_drawdown=0.1, snap=AccountSnapshot(account="SIM", net_liquidation=5.0, cash=5.0, currency="USD", as_of_utc=h.clock().isoformat(), data_source="simulated"))
        self.assertEqual(h.loop.journal.witness.read_text(), before)


if __name__ == "__main__":
    unittest.main()

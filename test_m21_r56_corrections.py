"""test_m21_r56_corrections.py: the eight findings of the review of #56 at 024f8af (31 December 2026, R56-1 to R56-8).

The first class shows each finding through interfaces that existed at 024f8af; there every one of these tests fails. The rest tests the
corrections. EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS. Keys and signatures are made here and belong to nobody.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator as O  # noqa: E402
import test_m14_f_preflight as F  # noqa: E402
import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
import test_m21_a50_corrections as A50  # noqa: E402
import test_m21_a50_protected_proposals as P  # noqa: E402
import test_m21_paper_h_day_rule as H  # noqa: E402

from bot import operator_approval as A  # noqa: E402
from bot.paper_loop_d2 import limits as L, risk_halt as R  # noqa: E402
from bot.paper_loop_d2.broker_port import AccountSnapshot  # noqa: E402
from bot.paper_loop_d2.journal import LoopJournal  # noqa: E402
from bot.paper_loop_d2.scheduler import max_entry_price  # noqa: E402

UTC = timezone.utc


class TheFindings(unittest.TestCase):
    def test_r56_1_trading_stays_stopped_after_a_recovery(self):
        h = D23.LoopHarness(self)
        candidates, h.candidates = h.candidates, []
        for value in (100_000.0, 60_000.0):
            A50.TheLoop.snapshot(self, h, value)
            h.tick(15)
        h.candidates = candidates
        for value in (95_000.0, 100_000.0, 250_000.0):                            # a recovery, a full one, a deposit
            A50.TheLoop.snapshot(self, h, value)
            h.loop = h.make_loop()                                                # and a restart each time
            r = h.tick(15)
            self.assertEqual((h.submits(), r["entry"]), (0, None), value)

    def test_r56_2_a_daily_loss_limit_of_zero_allows_no_trade(self):
        class Q(P._Engine):
            patched = True
            addClassCleanup = classmethod(lambda cls, *a: self.addCleanup(*a))
        Q.setUpClass()
        self.assertEqual(Q().ask(Q.SET)[0], "allow")
        self.assertEqual(Q().ask(dict(Q.SET, **{"ibkr.max_daily_loss": 0.0}), realised_daily_loss=0.0)[0], "block")

    def test_r56_3_without_a_known_gateway_zone_no_look_is_complete(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        noon = datetime(2027, 1, 20, 14, 45, tzinfo=UTC)                          # 23:45 in Tokyo; the next minutes cross midnight there only
        with mock.patch.dict(os.environ):
            os.environ.pop("IBKR_GATEWAY_TZ", None)
            self.assertFalse(a.lookup(noon, noon + timedelta(minutes=30)).complete)

    def test_r56_4_a_damaged_policy_is_not_replaced_by_the_page(self):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        q = Q()
        q.setUp()
        self.addCleanup(q.doCleanups)
        db = q.root / "data" / "signals.db"
        for broken in ("{not json", "[1]", "null"):
            db.unlink(missing_ok=True)
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
                c.execute("INSERT INTO portfolio_risk_state VALUES ('broker_allocation_policy', ?, '')", (broken,))
            with mock.patch.object(q.D, "DB_PATH", db):
                code, _ = q.post("/api/broker-allocation", dict(q.FORM))
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("SELECT value FROM portfolio_risk_state").fetchone()[0], broken)
            self.assertNotEqual(code, 200, broken)

    def test_r56_5_symbols_and_times_are_text_too(self):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        for raw in ("'+r.symbol+'", "' + s.symbol + '", "+ fir[k] +", "+ las[k] +", "r.timestamp.substring(0,19)+'"):
            self.assertFalse(raw in Q.D.HTML, raw)

    def test_r56_6_the_entry_cannot_be_filled_above_the_approved_amount(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        b = a.adapter()
        b.submit_bracket(a.REQ)
        parent = a.w.placed[0] if a.w.placed else None
        self.assertTrue(parent is None or parent.orderType == "LMT", parent)

    def test_r56_7_limits_need_the_operators_signature(self):
        s = A50.SetLimits("test_only_the_five_numbers_change")
        s.setUp()
        self.addCleanup(s.doCleanups)
        try:
            rc = s.run_it("--write", sign=None)[0]
        except SystemExit as exc:
            rc = exc.code
        self.assertEqual((rc, s.stored()), (2, None))

    def test_r56_7_absurd_limits_are_refused(self):
        g = A50.Limits("test_every_limit_must_be_there")
        self.addCleanup(g.doCleanups)
        g.setUp()
        ok, why, _ = g.ask(g.gate({"ibkr.max_auto_trading_capital": 9e8, "global.max_auto_trading_capital": 9e9}))
        self.assertFalse(ok, why)

    def test_r56_8_a_day_with_a_drawdown_stop_does_not_qualify(self):
        for reason in ("drawdown_limit:0.1000", "risk:risk_authority_block:drawdown_throttle_hit"):
            self.assertNotEqual(H.judge(cycles=H.cycles(reason=reason))["verdict"], H.R.QUALIFIES, reason)


class PaperSim(D23.SimulatedPaperBroker):
    """The simulated broker under the name of the paper account: the loop then asks for the operator's starting point."""
    data_source = "ibkr_paper"

    def account_snapshot(self):
        return dataclasses.replace(super().account_snapshot(), data_source=self.data_source)


class TheStop(unittest.TestCase):
    """R56-1."""

    def harness(self, start=100_000.0):
        h = D23.LoopHarness.__new__(D23.LoopHarness)
        with mock.patch.object(D23.LoopHarness, "make_loop", lambda self, **kw: None):
            h.__init__(self)
        h.broker = PaperSim(price_fn=lambda s, now: h.prices[s], clock=h.clock)
        if start:
            O.starting_point(self, h.db, h.broker.account, start)
        else:
            O.install(self)
        self.restart(h)
        return h

    def restart(self, h):
        h.loop = D23.PaperLearningLoop(**h._loop_args())

    def value(self, h, v, currency="USD"):
        h.broker.account_snapshot = lambda: AccountSnapshot(account=h.broker.account, net_liquidation=v, cash=v, currency=currency, as_of_utc=h.clock().isoformat(), data_source="ibkr_paper")

    def tick(self, h, v=None, **kw):
        if v is not None:
            self.value(h, v, **kw)
        r = h.tick(15)
        return r["entry_block"] or ("entered" if r["entry"] else "")

    def tool(self, h, *args):
        from tools.paper_loop import permanent_stop as T
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = T.main(["--db", h.db, *args])
        return rc, out.getvalue() + err.getvalue()

    def approve(self, h, *more, write=True, **sign):
        """The whole way of the operator: the tool prints the text, he signs it, the tool checks it."""
        def printed(*t):
            rc, out = self.tool(h, *more, "--text", *t)
            return out if rc == 0 else None
        f = O.approval_file(self, printed, **sign)
        self.last_file = f
        return (2, "no text") if f is None else self.tool(h, *more, "--approval", f, *(["--write"] if write else []))

    def kinds(self, h):
        return D23.risk_halt_events(h.db)

    def test_a_new_journal_trades_only_after_the_operator_has_signed(self):
        h = self.harness(start=None)
        self.assertEqual((self.tick(h, 100_000.0), self.kinds(h)), ("risk_halt_unknown:no_signed_starting_point", []))
        self.assertEqual(self.tool(h)[0], 1)
        self.assertEqual((self.approve(h, write=False)[0], self.kinds(h)), (3, []))
        self.assertEqual((self.approve(h)[0], self.kinds(h)), (0, ["BASELINE"]))
        self.assertEqual((self.tool(h)[0], self.tick(h), h.submits()), (0, "entered", 1))

    def test_nothing_but_the_operator_ends_a_stop(self):
        h = self.harness()
        self.assertEqual(self.tick(h, 90_000.0), "risk_halt:drawdown_0.1000:since_event_2")
        self.assertEqual(self.kinds(h), ["BASELINE", "HALT"])
        for v in (90_001.0, 99_999.0, 100_000.0, 1_000_000.0):
            self.restart(h)
            h.clock.advance(60 * 24)
            self.assertEqual(self.tick(h, v), "risk_halt:drawdown_0.1000:since_event_2", v)
        self.assertEqual((h.submits(), self.kinds(h)), (0, ["BASELINE", "HALT"]))                 # written once
        self.assertEqual(self.approve(h)[0], 0)
        self.assertEqual((self.tick(h), h.submits()), ("entered", 1))
        self.assertEqual(self.tick(h, 899_999.0).split(":")[1], "drawdown_0.1000")                # and the new starting point counts

    def test_just_above_the_limit_is_no_stop(self):
        h = self.harness()
        self.assertEqual((self.tick(h, 90_000.02), self.kinds(h)), ("entered", ["BASELINE"]))

    def test_the_stop_comes_from_the_highest_value_and_from_the_starting_point(self):
        h = self.harness(start=100_000.0)
        for v in (104_000.0, 109_000.0, 98_200.0):
            block = self.tick(h, v)
        self.assertTrue(block.startswith("risk_halt:drawdown_0.099") is False and h.submits() == 1, block)
        self.assertEqual(self.tick(h, 98_100.0), "risk_halt:drawdown_0.1000:since_event_2")
        h = self.harness(start=120_000.0)                                                       # the first reading already is too low
        self.assertEqual(self.tick(h, 100_000.0).split(":")[:2], ["risk_halt", "drawdown_0.1667"])

    def test_a_deposit_is_a_stop_too(self):
        """It would hide a later loss: 90,000 of 100,000 looks like a gain after 50,000 more."""
        h = self.harness()
        self.assertEqual(self.tick(h, 105_000.0), "entered")
        self.assertEqual(self.tick(h, 110_250.1).split(":")[:2], ["risk_halt", "rise_0.0500"])
        h = self.harness()
        self.tick(h, 92_000.0)
        self.assertEqual(self.tick(h, 97_000.0).split(":")[:2], ["risk_halt", "rise_0.0543"])     # also below the highest value
        h = self.harness()
        self.assertEqual(self.tick(h, 105_001.0).split(":")[:2], ["risk_halt", "rise_0.0500"])    # also between the signature and the first reading

    def test_a_stop_that_was_never_written_down_is_still_a_stop(self):
        """A crash between reading and writing, an older program, or a hand that left the row out."""
        h = self.harness()
        with mock.patch.object(R, "write_down", lambda *a, **k: None):
            self.assertEqual(self.tick(h, 80_000.0), "risk_halt:drawdown_0.2000:since_event_new")
        self.assertEqual(self.kinds(h), ["BASELINE"])
        self.restart(h)
        self.assertEqual(self.tick(h, 100_000.0), "risk_halt:drawdown_0.2000:since_event_2")       # and now it is written down

    def test_reading_and_stop_are_one_transaction(self):
        h = self.harness()
        with mock.patch.object(R, "add", side_effect=sqlite3.OperationalError("disk full")):
            self.assertNotEqual(self.tick(h, 80_000.0), "entered")
        with sqlite3.connect(h.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM paper_equity_snapshots").fetchone()[0], 0)
        self.assertEqual(h.submits(), 0)

    def test_the_stop_is_seen_on_cycles_that_fail_for_another_reason_too(self):
        h = self.harness()
        self.tick(h, 80_000.0)
        h.kill = True
        self.assertTrue(self.tick(h).startswith("risk_halt:"))
        h.broker.account_snapshot = lambda: 1 / 0
        self.assertTrue(self.tick(h).startswith("risk_halt:"))
        from bot.monitoring.probe import read_journal
        self.assertTrue(all(str(c["reason"]).startswith("risk_halt:") for c in read_journal(h.db)["cycles"]))

    def test_an_open_trade_keeps_its_exits_during_a_stop(self):
        h = self.harness()
        self.assertEqual(self.tick(h), "entered")
        h.tick(15)
        with sqlite3.connect(h.db) as c:
            R.add(c, R.HALT, at_utc="t", account=h.broker.account, data_source="ibkr_paper", why="test")
        h.prices["AAA"] = 111.0
        r = h.tick(15)
        self.assertEqual((r["closed"][0]["exit_reason"], r["entry"]), ("take_profit", None))

    def test_unusable_readings_are_unknown_and_need_the_operator(self):
        for v, cur, why in ((float("nan"), "USD", "value"), (0.0, "USD", "value"), (-5.0, "USD", "value"), (100_000.0, "GBP", "currency"), (100_000.0, "", "currency")):
            h = self.harness()
            self.tick(h, v, currency=cur)
            self.assertEqual((self.tick(h, 100_000.0), h.submits()), ("risk_halt_unknown:" + why, 0), (v, cur))
        self.assertEqual(self.approve(h)[0], 0)                                                 # after a look at it he starts anew
        self.assertEqual(self.tick(h), "entered")

    def test_an_empty_currency_is_unknown_also_for_the_simulation(self):
        h = D23.LoopHarness(self)
        A50.TheLoop.snapshot(self, h, 100_000.0, "")
        self.assertEqual((h.tick()["entry_block"], h.submits()), ("risk_halt_unknown:currency", 0))

    def test_the_journal_refuses_to_forget(self):
        h = self.harness()
        self.tick(h, 80_000.0)
        with sqlite3.connect(h.db) as c:
            for sql in ("DELETE FROM loop_risk_events", "UPDATE loop_risk_events SET why='nothing happened'", "INSERT INTO loop_risk_events (at_utc, kind, account, data_source, why, after_snapshot) VALUES ('t','RESET','a','b','c',1)"):
                with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                    c.execute(sql)

    def forge(self, h, kind, *, who="operator", before=None, account=None, currency="USD", peak=100_000.0, signed_peak=None, journal=None, step=None, change=None):
        j = LoopJournal(h.db)
        with j._tx() as c:
            last = c.execute("SELECT COALESCE(MAX(n),0) FROM loop_risk_events").fetchone()[0]
            sub = R.subject(journal_id=journal or j.journal_id, account=account or h.broker.account, data_source="ibkr_paper", currency=currency, peak=signed_peak or peak, before=last if before is None else before)
            n, text, sig = O.sign(step or R.STEP[kind], sub, who=who)
            R.add(c, kind, at_utc="t", account=h.broker.account, data_source="ibkr_paper", currency="USD", peak=peak, why="x", number=n, text=text if not change else change(text), signature=sig)

    def test_a_row_without_his_signature_for_exactly_this_ends_nothing(self):
        cases = [dict(who="somebody"), dict(before=1), dict(account="DU0000000"), dict(currency="EUR"), dict(signed_peak=50_000.0), dict(journal="other"), dict(step=R.STEP[R.BASELINE]), dict(change=lambda t: t.replace(b"100000.00", b"200000.00"))]
        for bad in cases:
            h = self.harness()
            self.tick(h, 80_000.0)
            self.forge(h, R.RESET, **bad)
            self.assertEqual((self.tick(h, 100_000.0), h.submits()), ("risk_halt_unknown:starting_point_not_signed", 0), bad)
        h = self.harness()
        self.tick(h, 80_000.0)
        self.forge(h, R.RESET)
        self.assertEqual(self.tick(h, 100_000.0), "entered")                                      # the same without a fault
        h = self.harness()
        self.tick(h, 80_000.0)
        self.forge(h, R.BASELINE)                                                               # a starting point does not end a stop
        self.assertTrue(self.tick(h, 100_000.0).startswith("risk_halt:drawdown"))

    def test_without_the_operators_key_in_the_program_nothing_trades(self):
        h = self.harness()
        with mock.patch.object(A, "OPERATOR_KEY", ""):
            self.assertEqual(self.tick(h), "risk_halt_unknown:starting_point_not_signed")

    def test_the_tool_refuses_everything_that_does_not_fit(self):
        from tools.paper_loop import permanent_stop as T
        h = self.harness()
        self.assertEqual(self.tool(h)[0], 2)                                                    # no reading yet
        self.tick(h, 100_000.0)
        self.assertEqual(self.approve(h), (2, "no text"))                                       # nothing is stopped
        self.tick(h, 80_000.0)
        for more, sign in (((), dict(who="somebody")), ((), dict(start=10, end=20)), ((), dict(start=-20, end=-10)), ((), dict(change=lambda t: t + "x"))):
            self.assertEqual(self.approve(h, *more, **sign)[0], 2, (more, sign))
        for peak in ("79999.99", "nan", "inf", "80000.001"):
            self.assertEqual(self.approve(h, "--peak", peak), (2, "no text"), peak)
        self.assertEqual(self.kinds(h), ["BASELINE", "HALT"])
        self.assertEqual(self.approve(h, "--peak", "85000")[0], 0)
        self.tick(h, 70_000.0)
        self.assertEqual(self.tool(h, "--peak", "85000", "--approval", self.last_file, "--write")[0], 2)      # the old signature again: other event before it
        self.assertEqual(self.tool(h, "--approval", self.last_file + "x")[0], 2)
        self.assertEqual(self.kinds(h), ["BASELINE", "HALT", "RESET", "HALT"])
        with sqlite3.connect(h.db) as c:
            c.execute("INSERT INTO paper_equity_snapshots SELECT snapshot_id||'x', cycle_key, as_of_utc, 'DU999', net_liquidation, cash, currency, data_source FROM paper_equity_snapshots LIMIT 1")
        self.assertIn("exactly one account", self.tool(h)[1])
        with self.assertRaises(SystemExit):
            T.main(["--nonsense"])
        missing = h.db + ".none"
        self.assertEqual((T.main(["--db", missing]), T.main(["--db", missing, "--approval", "x", "--write"]), os.path.exists(missing)), (2, 2, False))

    def test_the_first_starting_point_is_never_below_an_earlier_reading(self):
        h = self.harness(start=None)
        for v in (100_000.0, 60_000.0):
            self.tick(h, v)
        self.assertEqual(self.approve(h, "--peak", "60000"), (2, "no text"))
        self.assertEqual(self.approve(h)[0], 0)                                                 # 100,000, whatever the account has now
        self.assertEqual(self.tick(h).split(":")[:2], ["risk_halt", "drawdown_0.4000"])
        self.assertEqual((self.kinds(h), h.submits()), (["BASELINE", "HALT"], 0))

    def test_the_tool_prints_no_account(self):
        h = self.harness(start=None)
        self.tick(h, 100_000.0)
        texts = self.tool(h)[1] + self.tool(h, "--text", "number-1", "2027-01-19T12:00:00Z", "2027-01-19T13:00:00Z")[1] + self.approve(h)[1]
        self.assertNotIn(h.broker.account, texts)

    def test_the_monitor_raises_a_critical_alarm(self):
        from bot.monitoring.probe import read_journal
        from bot.monitoring.risk_data import check_permanent_stop
        h = self.harness()
        self.tick(h)
        self.assertEqual(check_permanent_stop(read_journal(h.db)["cycles"]).status, "OK")
        self.tick(h, 80_000.0)
        c = check_permanent_stop(read_journal(h.db)["cycles"])
        self.assertEqual((c.status, c.severity), ("ALARM", "CRITICAL"))
        one = lambda at, reason, state="DONE": dict(started_at_utc=at, reason=reason, state=state)                  # noqa: E731
        for cycles, want in (([], "OK"), ([one(None, "risk_halt:x")], "OK"), ([one("1", None)], "OK"), ([one("2", "risk_halt_unknown:x"), one("1", None)], "ALARM"), ([one("2", None), one("1", "risk_halt:x")], "OK"),
                             ([one("2", None, "RUNNING"), one("1", "risk_halt:x")], "ALARM"), ([one("2", None, "INTERRUPTED"), one("1", "risk_halt:x")], "ALARM")):
            self.assertEqual(check_permanent_stop(cycles).status, want, cycles)
        from tools.monitoring.run_checks import collect
        got = collect(journal_db=h.db, now=h.clock(), interval=timedelta(minutes=15), market_open=False, gateway_health=None, observations={})
        self.assertEqual([(r.status, r.severity) for r in got if r.check == "permanent_stop"], [("ALARM", "CRITICAL")])      # also while the market is closed


class TheEntryOrder(unittest.TestCase):
    """R56-6: what M14 allows, what is written down and what the broker is told are one number."""

    def test_the_highest_price(self):
        for ref, tp, want in ((100.0, 110.0, 102.0), (33.33, 40.0, 33.99), (0.5, 0.9, 0.51), (0.12345, 0.2, 0.1259), (100.0, 101.0, 101.0), (1.0, 2.0, 1.02), (10.0, 12.0, 10.2)):
            got = max_entry_price(ref, tp, 0.02)
            self.assertAlmostEqual(got, want, 9)
            self.assertLessEqual(got, min(ref * 1.02, tp) + 1e-9)

    def test_one_number_everywhere(self):
        h = D23.LoopHarness(self)
        sent = []
        real = h.broker.submit_bracket
        h.broker.submit_bracket = lambda q: (sent.append(q), real(q))[1]
        h.tick()
        self.assertEqual((h.last_risk_kw["notional_usd"], h.orders()[0]["max_entry_price"], sent[0].max_entry_price), (102.0, 102.0, 102.0))

    def test_a_price_between_the_rounded_limit_and_two_percent(self):
        """33.33 + 2 percent is 33.9966, the order's limit 33.99. At 33.995 it would only wait: it is not sent."""
        h = D23.LoopHarness(self, candidates=[D23.cand(entry=33.33, sl=30.0, tp=40.0)], prices={"AAA": 33.33})

        def risk(**kw):
            h.prices["AAA"] = 33.995
            return True, "allow", "dec-1"
        h.loop = h.make_loop(risk_gate=risk)
        self.assertEqual((h.tick()["entry_block"], h.submits()), ("entry_drift:AAA:above_the_limit", 0))

    def test_midnight_in_new_york_counts_whatever_the_gateway_follows(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        late = datetime(2027, 1, 21, 4, 30, tzinfo=UTC)                                          # 23:30 in New York
        for zone in ("UTC", "Europe/Athens"):
            with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": zone}):
                self.assertTrue(a.lookup(late, late + timedelta(minutes=20)).complete, zone)
                self.assertFalse(a.lookup(late, late + timedelta(minutes=40)).complete, zone)

    def test_a_jump_after_the_last_look_is_not_bought(self):
        h = D23.LoopHarness(self)
        h.broker.slip_next_entry = 5.0
        r = h.tick()
        self.assertEqual((r["entry"]["state"], h.broker._s["positions"]), ("SUBMITTED", {}))
        h.tick(15)
        self.assertEqual(h.broker._s["positions"]["AAA"]["qty"], 1.0)                             # back at 100: now it may be filled
        self.assertEqual(h.tick(15)["entry_block"], "max_open_trades")

    def test_a_fill_above_the_limit_stops_the_loop_for_good(self):
        h = D23.LoopHarness(self, once=False)
        h.broker.slip_next_entry, h.broker.ignore_entry_limit = 5.0, True
        h.tick()
        r = h.tick(15)
        self.assertEqual((h.orders()[0]["state"], D23.risk_halt_events(h.db)), ("OPEN", ["HALT"]))
        self.assertEqual(r["entry_block"], "risk_halt:fill_105.0000_above_limit_102.0000:since_event_1")
        h.prices["AAA"] = 111.0
        self.assertEqual(h.tick(15)["closed"][0]["exit_reason"], "take_profit")                   # the trade itself is brought to its end
        self.assertTrue(h.tick(15)["entry_block"].startswith("risk_halt:fill_"))

    def test_an_order_whose_limit_was_never_recorded(self):
        h = D23.LoopHarness(self)
        h.tick()
        with sqlite3.connect(h.db) as c:
            c.execute("UPDATE loop_orders SET max_entry_price=NULL")
        self.assertEqual(h.tick(15)["entry_block"], "risk_halt:fill_without_a_limit:since_event_1")

    def test_the_adapter_sends_nothing_without_a_limit_or_a_zone(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        a.setUp()
        self.addCleanup(a.doCleanups)
        for bad in (dict(max_entry_price=None), dict(max_entry_price=0.0), dict(max_entry_price=-1.0), dict(max_entry_price=float("nan")), dict(max_entry_price=float("inf")), dict(max_entry_price=True), dict(max_entry_price="102"), dict(direction="short")):
            b = a.adapter()
            self.assertEqual((b.submit_bracket(dataclasses.replace(a.REQ, **bad)).status, a.w.placed), ("rejected", []), bad)
        for zone in ("", "  ", "Nowhere/City", None):
            with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": zone or ""}):
                if zone is None:
                    os.environ.pop("IBKR_GATEWAY_TZ")
                b = a.adapter()
                self.assertEqual((b.submit_bracket(a.REQ).status, a.w.placed), ("gateway_zone_unknown", []), zone)
        b = a.adapter()
        self.assertTrue(b.submit_bracket(a.REQ).accepted)
        self.assertEqual([(o.orderType, o.tif) for o in a.w.placed], [("LMT", "DAY"), ("LMT", "GTC"), ("STP", "GTC")])
        self.assertEqual((a.w.placed[0].lmtPrice, a.w.placed[0].parentId), (102.0, 0))


class TheLimits(unittest.TestCase):
    """R56-7."""

    def gate(self, change=None):
        g = A50.Limits("test_every_limit_must_be_there")
        self.addCleanup(g.doCleanups)
        g.setUp()
        gate = g.gate(change)
        return g, gate

    def test_only_what_the_operator_signed_or_less(self):
        import json
        for key, v, want in (("max_daily_loss", 1000.0, "risk_authority_allow"), ("max_daily_loss", 900.0, "risk_authority_allow"), ("max_daily_loss", 1000.01, "risk_limits_not_signed:above_the_signed:ibkr.max_daily_loss"),
                             ("max_open_positions", 6, "risk_limits_not_signed:above_the_signed:ibkr.max_open_positions"), ("max_open_positions", 11, "risk_limits_too_high:ibkr.max_open_positions")):
            g, gate = self.gate()
            with sqlite3.connect(g.db) as c:
                p = json.loads(c.execute("SELECT value FROM portfolio_risk_state WHERE key='broker_allocation_policy'").fetchone()[0])
                p["ibkr"][key] = v
                c.execute("UPDATE portfolio_risk_state SET value=? WHERE key='broker_allocation_policy'", (json.dumps(p),))
            self.assertEqual(g.ask(gate)[1], want)

    def test_a_signature_for_something_else_does_not_count(self):
        ok = L.values(F._valid_policy(**{"global.max_auto_trading_capital": 50_000.0}))
        import json
        for name, make in (("nobody", lambda: O.sign(L.STEP, L.subject(database="/d", before="none", wanted=ok), who="somebody")), ("step", lambda: O.sign("other", L.subject(database="/d", before="none", wanted=ok))),
                           ("values", lambda: O.sign(L.STEP, L.subject(database="/d", before="none", wanted=dict(ok, **{"ibkr.max_daily_loss": 1.0})))), ("database", lambda: O.sign(L.STEP, L.subject(database="/e", before="none", wanted=ok))),
                           ("policy", lambda: O.sign(L.STEP, L.subject(database="/d", before="a" * 64, wanted=ok)))):
            g, gate = self.gate()
            n, text, sig = make()
            with sqlite3.connect(g.db) as c:
                c.execute("INSERT INTO risk_limit_changes (changed_at_utc, database, policy_before_sha256, before_json, after_json, approval_number, approval_text, approval_signature) VALUES ('t','/d','none','{}',?,?,?,?)", (json.dumps(ok), n, text, sig))
            self.assertEqual(g.ask(gate)[1], "risk_limits_not_signed:signature", name)
        g, gate = self.gate()
        with sqlite3.connect(g.db) as c:
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("DELETE FROM risk_limit_changes")
            with self.assertRaises(sqlite3.IntegrityError):
                c.execute("UPDATE risk_limit_changes SET after_json='{}'")
            c.execute("DROP TABLE risk_limit_changes")
        self.assertEqual(g.ask(gate)[1], "risk_limits_not_signed:no_signed_limits")
        with sqlite3.connect(g.db) as c:
            c.executescript(L.SCHEMA)                                                           # the table alone is no signature
        self.assertEqual(g.ask(gate)[1], "risk_limits_not_signed:no_signed_limits")

    def tool(self):
        s = A50.SetLimits("test_only_the_five_numbers_change")
        self.addCleanup(s.doCleanups)
        s.setUp()
        return s

    def test_an_approval_is_for_this_policy_these_numbers_and_once(self):
        from tools.paper_loop import set_limits as S
        s = self.tool()
        O.install(self)
        args = [x for kv in s.GOOD.items() for x in kv] + ["--db", s.db]

        def run(*a):
            with contextlib.redirect_stdout(io.StringIO()):
                return S.main([*a])
        f = O.approval_file(self, lambda *t: s.printed(S, args + ["--text", *t]))
        self.assertEqual((run(*args, "--approval", f), s.stored()), (3, None))                    # checked, not written
        other = [x if x != "100" else "101" for x in args]
        self.assertEqual((run(*other, "--approval", f, "--write"), s.stored()), (2, None))
        s.put(F._valid_policy(**{"global.auto_trading_enabled": False, "global.auto_trading_enabled_until_utc": None}))
        before = s.stored()
        self.assertEqual((run(*args, "--approval", f, "--write"), s.stored()), (2, before))       # the policy was changed after he signed
        f = O.approval_file(self, lambda *t: s.printed(S, args + ["--text", *t]))
        self.assertEqual(run(*args, "--approval", f, "--write"), 0)
        after = s.stored()
        s.put(before)                                                                           # even with the old policy back
        self.assertEqual((run(*args, "--approval", f, "--write"), s.stored()), (2, before))
        self.assertNotEqual(after, before)
        for sign in (dict(who="somebody"), dict(start=5, end=10), dict(start=-10, end=-5), dict(change=lambda t: t.replace("ibkr_live", "ibkr_none"))):
            f = O.approval_file(self, lambda *t: s.printed(S, args + ["--text", *t]), **sign)
            self.assertEqual((run(*args, "--approval", f, "--write"), s.stored()), (2, before), sign)

    def test_nobody_is_asked_to_sign_absurd_numbers(self):
        from tools.paper_loop import set_limits as S
        s = self.tool()
        for change in ({"--daily-loss": "3001"}, {"--positions": "11"}, {"--capital": "50001", "--global-capital": "60000"}, {"--positions": "0"}):
            args = [x for kv in dict(s.GOOD, **change).items() for x in kv] + ["--db", s.db]
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertIsNone(s.printed(S, args + ["--text", "number-1", "2027-01-19T12:00:00Z", "2027-01-19T13:00:00Z"]), change)

    def test_the_operator_reads_that_live_is_meant_too(self):
        from tools.paper_loop import set_limits as S
        s = self.tool()
        O.install(self)
        text = s.printed(S, [x for kv in s.GOOD.items() for x in kv] + ["--db", s.db, "--text", "number-1", "2027-01-19T12:00:00Z", "2027-01-19T13:00:00Z"])
        for line in ("applies-to: ibkr_paper+ibkr_live", "ibkr.max_daily_loss: 100.0", "ibkr.max_open_positions: 1", "stored-policy-sha256: none", "database: " + os.path.realpath(s.db)):
            self.assertIn(line, text.splitlines())
        self.assertIn("For ibkr_paper AND ibkr_live", s.run_it()[1])

    def test_the_text_is_fixed_to_the_character(self):
        """What the operator signs must not change unnoticed: an older signature would then be worth nothing, or something else."""
        t = A.text(L.STEP, "number-1", "2027-01-19T12:00:00Z", "2027-01-19T13:00:00Z", L.subject(database="/srv/x.db", before="none", wanted={k: 1 for k in L.CEILINGS}))
        self.assertEqual(t, "I approve ONE execution of this step of the algo-trader project, and nothing else.\nstep: set_limits_of_the_ibkr_block\nnumber: number-1\nvalid-from: 2027-01-19T12:00:00Z\nvalid-until: 2027-01-19T13:00:00Z\n"
                         "applies-to: ibkr_paper+ibkr_live\ndatabase: /srv/x.db\nglobal.max_auto_trading_capital: 1.0\nibkr.max_auto_trading_capital: 1.0\nibkr.max_daily_loss: 1.0\nibkr.max_open_positions: 1\nibkr.max_single_trade_amount: 1.0\n"
                         "stored-policy-sha256: none\n")


class TheDay(unittest.TestCase):
    """R56-8."""

    def test_one_stopped_scan_is_enough_and_the_journal_alone_too(self):
        for reason in ("risk_halt:drawdown_0.1000:since_event_2", "risk_halt:rise_0.0600:since_event_2", "risk:risk_authority_block:drawdown_throttle_hit", "risk:risk_authority_block:spread_too_wide,drawdown_throttle_hit"):
            c = H.cycles()
            c[7] = dict(c[7], reason=reason)
            d = H.judge(cycles=c)
            self.assertEqual((d["verdict"], d["halted"], d["reasons"]), (H.R.FAILS, True, ["trading was stopped by a permanent risk limit"]), reason)
        for at, hit in ((H.PREV, False), (H.PREV + H.MIN, True), (H.Z, True), (H.Z + H.MIN, False)):
            self.assertEqual(H.judge(stops=[at.isoformat()])["halted"], hit, at)
        self.assertEqual(H.judge(stops=None)["verdict"], H.R.UNKNOWN)

    def test_other_reasons_are_no_stop(self):
        for reason in ("risk_halt_unknown:currency", "no_candidate", "risk:risk_authority_block:broker_daily_loss_exceeded", "risk:drawdown_throttle_hit", None):
            self.assertFalse(H.R.stopped(reason), reason)

    def test_a_scan_in_the_night_counts_for_the_next_day(self):
        night = dict(H.cycles()[0], cycle_key="slot:" + (H.PREV + 60 * H.MIN).strftime("%Y-%m-%dT%H:%MZ"), reason="risk_halt:x:y")
        self.assertTrue(H.judge(cycles=H.cycles() + [night])["halted"])
        late = dict(night, cycle_key="slot:" + H.Z.strftime("%Y-%m-%dT%H:%MZ"))
        self.assertFalse(H.judge(cycles=H.cycles() + [late])["halted"])


class TheAlarms(unittest.TestCase):
    """A50-10, found on 1 January 2027 while reading bot/monitoring/alarms.py."""

    def test_a_warning_that_becomes_critical_is_critical(self):
        import tempfile
        from bot.monitoring.alarms import MemorySink, Monitor
        from bot.monitoring.host import GIB, check_disk
        now = [datetime(2027, 1, 20, 15, 0, tzinfo=UTC)]
        with tempfile.TemporaryDirectory() as d:
            sink = MemorySink()
            m = Monitor(os.path.join(d, "a.db"), sinks=(sink,), clock=lambda: now[0])

            def run(free):
                now[0] += timedelta(minutes=5)
                m.evaluate([check_disk(int(free * GIB))])
                return [(a.severity, a.state) for a in m.open_alarms()]
            self.assertEqual(run(4), [("WARN", "ACTIVE")])
            self.assertEqual(run(1), [("CRITICAL", "ACTIVE")])
            self.assertEqual([(e["kind"], e["severity"]) for e in sink.events], [("RAISED", "WARN"), ("ESCALATED", "CRITICAL")])      # the operator is told
            self.assertEqual(run(1), [("CRITICAL", "ACTIVE")])
            self.assertEqual(run(4), [("CRITICAL", "ACTIVE")])                                     # never back to a warning by itself
            self.assertEqual(len(sink.events), 2)
            self.assertEqual(run(50), [("CRITICAL", "CLEARED_PENDING_ACK")])                       # and it waits for the operator
            self.assertEqual(run(4), [("CRITICAL", "ACTIVE")])
            self.assertEqual([e["kind"] for e in m.events()], ["RAISED", "ESCALATED", "CLEARED_PENDING_ACK", "REOPENED"])


if __name__ == "__main__":
    unittest.main()

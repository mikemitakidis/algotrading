"""test_m21_a50_corrections.py: findings A50-1 to A50-4 in the paper loop (31 December 2026).

Each test names the case that went wrong on 2b8b31a. The real risk gate, M14 engine, adapter, journal and scheduler run here; the
broker, the market clock's answer and the time are given.

EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS.
"""
from __future__ import annotations

import dataclasses
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import _test_operator  # noqa: E402
import test_m14_f_preflight as F  # noqa: E402
import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
import test_m21_paper_e2e_ibkr_paper as E2E  # noqa: E402
from bot.broker_allocation import DEFAULT_POLICY, save_policy  # noqa: E402
from bot.paper_loop_d2.broker_port import AccountSnapshot  # noqa: E402
from bot.paper_loop_d2.risk_gate import make_risk_authority_gate  # noqa: E402
from bot.paper_loop_d2.scheduler import LoopConfig  # noqa: E402

UTC = timezone.utc
CLOSE = datetime(2026, 10, 27, 20, 0, tzinfo=UTC)


class Limits(D23._AlpacaCreds):
    """A50-1: a limit of 0, or none at all, is not 'without limit'."""

    def gate(self, change=None, policy=None):
        fx = F._DB()
        self.addCleanup(fx.cleanup)
        lane = {"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": F._future_utc_iso(), "global.max_auto_trading_capital": 50_000.0}
        with fx.conn() as c:
            p = policy if policy is not None else F._valid_policy(**dict(lane, **(change or {})))
            if policy is None:
                save_policy(c, p)
            _test_operator.signed_limits(self, c)
            F._seed_fresh_all_scopes(c)
        self.db = fx.path
        return make_risk_authority_gate(conn_factory=lambda: sqlite3.connect(fx.path), market_state=D23.market_state(), clock=lambda: D23.MS_NOW)

    def ask(self, g):
        return g(symbol="AAA", side="long", notional_usd=100.0, stop_loss=95.0, take_profit=110.0)

    def test_every_limit_must_be_there(self):
        self.assertEqual(self.ask(self.gate())[:2], (True, "risk_authority_allow"))
        for key, zero in (("ibkr.max_auto_trading_capital", 0.0), ("ibkr.max_single_trade_amount", 0.0), ("ibkr.max_daily_loss", 0.0), ("ibkr.max_open_positions", 0), ("global.max_auto_trading_capital", 0.0)):
            change = {key: zero}
            if key == "ibkr.max_auto_trading_capital":
                change["ibkr.max_single_trade_amount"] = 0.0                       # the policy's own rule: a trade is not larger than the capital
            ok, why, did = self.ask(self.gate(change))
            self.assertEqual((ok, did), (False, None), key)
            self.assertTrue(why.startswith("risk_limits_not_set:"), why)
            self.assertIn(key, why)

    def test_the_policy_of_a_new_database_allows_nothing(self):
        ok, why, _ = self.ask(self.gate(policy=DEFAULT_POLICY))
        self.assertEqual((ok, why.split(":")[0]), (False, "risk_limits_not_set"))
        self.assertEqual(why.count("max_"), 5)

    def test_a_stored_value_that_is_no_number_is_no_limit(self):
        import json
        for bad in (float("inf"), float("nan"), True, "1500", None, -1.0, [1]):
            g = self.gate()
            with sqlite3.connect(self.db) as c:
                p = json.loads(c.execute("SELECT value FROM portfolio_risk_state WHERE key='broker_allocation_policy'").fetchone()[0])
                p["ibkr"]["max_daily_loss"] = bad
                c.execute("UPDATE portfolio_risk_state SET value=? WHERE key='broker_allocation_policy'", (json.dumps(p),))
            ok, why, _ = self.ask(g)
            self.assertEqual((ok, why), (False, "risk_limits_not_set:ibkr.max_daily_loss"), bad)
        g = self.gate()
        with sqlite3.connect(self.db) as c:
            p["ibkr"] = None
            c.execute("UPDATE portfolio_risk_state SET value=? WHERE key='broker_allocation_policy'", (json.dumps(p),))
        self.assertFalse(self.ask(g)[0])


class SessionEnd(D23._AlpacaCreds):
    """A50-3: the market is asked again after the refresh, and once more right before the order leaves."""

    def gate(self, takes, state=None):
        self.t = [CLOSE - timedelta(seconds=60)]
        fx = F._DB()
        self.addCleanup(fx.cleanup)
        with fx.conn() as c:
            save_policy(c, F._valid_policy(**{"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": F._future_utc_iso(), "global.max_auto_trading_capital": 50_000.0}))
            _test_operator.signed_limits(self, c)
            F._seed_fresh_all_scopes(c)

        def slow():
            self.t[0] += timedelta(seconds=takes)
            return True, "refreshed"
        return make_risk_authority_gate(conn_factory=lambda: sqlite3.connect(fx.path), clock=lambda: self.t[0], refresher=slow, market_state=state or self.clock_answer())

    def clock_answer(self):
        """The real provider over the real Alpaca source: its (given) HTTP answer follows the clock."""
        from bot.paper_loop_d2.risk_gate import TrustedMarketStateProvider
        outer, real = self, TrustedMarketStateProvider.__call__

        def answer(provider):
            now = outer.t[0]
            z = lambda d: d.isoformat().replace("+00:00", "Z")  # noqa: E731
            return real(D23.market_state(now=now, ts=z(now), is_open=now < CLOSE, next_close=z(CLOSE if now < CLOSE else CLOSE + timedelta(days=1))))
        p = mock.patch.object(TrustedMarketStateProvider, "__call__", answer)
        p.start()
        self.addCleanup(p.stop)
        return D23.market_state()

    def ask(self, g):
        return g(symbol="AAA", side="long", notional_usd=100.0, stop_loss=95.0, take_profit=110.0)

    def test_the_session_ends_while_the_risk_data_are_read(self):
        self.assertTrue(self.ask(self.gate(takes=20))[0])
        ok, why, did = self.ask(self.gate(takes=200))
        self.assertEqual((ok, did), (False, None))
        self.assertTrue(why.startswith("market_state_block_after_refresh:"), why)

    def test_an_answer_from_before_the_refresh_is_too_old(self):
        self.t = [CLOSE - timedelta(hours=1)]
        g = self.gate(takes=100, state=D23.market_state(now=CLOSE - timedelta(seconds=60), ts=(CLOSE - timedelta(seconds=60)).isoformat().replace("+00:00", "Z")))
        ok, why, _ = self.ask(g)
        self.assertEqual((ok, why), (False, "market_state_block_after_refresh:market_state_stale"))


class Adapter(D23.D23IbkrAdapter):
    """The adapter's own tests run in their file; here only the new ones."""
    def test_the_market_is_checked_right_before_the_order(self):
        asked = []

        def closed():
            asked.append([len(self.w.placed), "qualified"])
            return False, "market_session_ended"
        b = self.adapter(market_open=closed)
        ack = b.submit_bracket(self.REQ)
        self.assertEqual((ack.accepted, ack.status, ack.reason), (False, "market_not_open", "market_not_open:market_session_ended"))
        self.assertEqual((self.w.placed, len(asked)), ([], 1))
        for bad in (lambda: 1 / 0, lambda: None, lambda: ("yes", ""), lambda: (1, "")):
            b = self.adapter(market_open=bad)
            self.assertFalse(b.submit_bracket(self.REQ).accepted)
            self.assertEqual(self.w.placed, [])

    def test_without_a_market_clock_nothing_is_sent(self):
        """The default is the real clock. Without credentials it knows nothing, so nothing leaves."""
        with mock.patch.dict(os.environ):
            for k in ("ALPACA_KEY", "ALPACA_SECRET", "ALPACA_API_KEY", "ALPACA_API_SECRET"):
                os.environ.pop(k, None)
            args = dict(ib_factory=lambda: D23.FakeIB(self.w), get_params=self.PARAMS, is_live=lambda: False, kill_switch_active=lambda: False, runtime_policy=lambda: (False, "ok"), gateway_available=lambda h, p: True,
                        clock=lambda: D23.T0, ack_wait_seconds=0)
            self.w = D23.FakeWorld()
            ack = D23.IbkrLoopBroker(**args).submit_bracket(self.REQ)
        self.assertEqual((ack.accepted, ack.status, self.w.placed), (False, "market_not_open", []))

    def test_the_kill_switch_is_asked_again_after_the_connection(self):
        b = self.adapter()
        real = D23.FakeIB.qualifyContracts

        def slow(ib, *cs):
            self.state["kill"] = True                                             # pressed while the contract was looked up
            return real(ib, *cs)
        with mock.patch.object(D23.FakeIB, "qualifyContracts", slow):
            ack = b.submit_bracket(self.REQ)
        self.assertEqual((ack.accepted, ack.status, self.w.placed), (False, "kill_switch_active", []))

    # A50-4
    def lookup(self, sent, now, **kw):
        b = self.adapter(clock=lambda: now, **kw)
        return b.lookup_order_ref("r", sent.isoformat())

    def test_a_look_across_midnight_is_never_complete(self):
        sent = datetime(2027, 1, 20, 20, 0, tzinfo=UTC)                           # 15:00 in New York
        same = self.lookup(sent, sent + timedelta(hours=3, minutes=59))
        self.assertEqual((same.complete, same.reasons), (True, []))
        for hours in (4, 4.01, 5, 9, 11.9, 12.1, 40):                             # 4 h: midnight UTC. 9 h: midnight in New York
            lk = self.lookup(sent, sent + timedelta(hours=hours))
            self.assertEqual((lk.complete, lk.reasons), (False, ["outside_execution_history_window"]), hours)

    def test_midnight_in_new_york_and_at_the_gateway_count_too(self):
        late = datetime(2027, 1, 21, 4, 30, tzinfo=UTC)                           # 23:30 in New York, the same day in UTC
        self.assertTrue(self.lookup(late, late + timedelta(minutes=20)).complete)
        self.assertFalse(self.lookup(late, late + timedelta(minutes=40)).complete)
        noon = datetime(2027, 1, 20, 14, 45, tzinfo=UTC)                          # 23:45 in Tokyo
        with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": "Asia/Tokyo"}):
            self.assertFalse(self.lookup(noon, noon + timedelta(minutes=30)).complete)
        evening = datetime(2027, 1, 20, 20, 0, tzinfo=UTC)
        with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": "America/New_York"}):         # a zone that is set does not replace the others
            self.assertFalse(self.lookup(evening, evening + timedelta(hours=4, minutes=30)).complete)
        self.assertTrue(self.lookup(noon, noon + timedelta(minutes=30)).complete)
        with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": "Nowhere/City"}):
            self.assertFalse(self.lookup(noon, noon + timedelta(minutes=1)).complete)
        with mock.patch.dict(os.environ, {"IBKR_GATEWAY_TZ": ""}):                       # R56-3: not known
            self.assertFalse(self.lookup(noon, noon + timedelta(minutes=30)).complete)

    def test_twelve_hours_stay_the_longest_look_even_within_one_day(self):
        early = datetime(2027, 1, 20, 5, 30, tzinfo=UTC)                          # 00:30 in New York
        self.assertTrue(self.lookup(early, early + timedelta(hours=11)).complete)
        self.assertFalse(self.lookup(early, early + timedelta(hours=12, minutes=30)).complete)

    def test_a_question_from_the_future_or_without_zone_is_not_complete(self):
        now = datetime(2027, 1, 20, 15, 0, tzinfo=UTC)
        self.assertFalse(self.lookup(now + timedelta(minutes=5), now).complete)


for _n in [n for n in dir(D23.D23IbkrAdapter) if n.startswith("test_")]:
    setattr(Adapter, _n, None)                                                    # do not run the other file's tests twice


class TheLoop(unittest.TestCase):
    """The same findings through the whole loop, and A50-2."""

    def snapshot(self, h, value, currency="USD"):
        h.broker.account_snapshot = lambda: AccountSnapshot(account=h.broker.account, net_liquidation=value, cash=value, currency=currency, as_of_utc=h.clock().isoformat(), data_source=h.broker.data_source)

    def test_a_loss_of_ten_percent_from_the_peak_stops_new_entries(self):
        """What happens AFTER such a stop is in test_m21_r56_corrections.py."""
        for value, blocked in ((90_100.0, False), (90_000.0, True), (50_000.0, True)):
            h = D23.LoopHarness(self)
            candidates, h.candidates = h.candidates, []
            self.snapshot(h, 100_000.0)
            h.tick()
            h.candidates = candidates
            self.snapshot(h, value)
            h.loop = h.make_loop()                                                # a restart forgets nothing
            r = h.tick(15)
            self.assertEqual((r["entry"] is None, h.submits()), (blocked, 0 if blocked else 1), r["entry_block"])
            if blocked:
                self.assertTrue(r["entry_block"].startswith("risk_halt:drawdown_"), r["entry_block"])

    def test_another_currency_or_an_unreadable_history_is_unknown(self):
        h = D23.LoopHarness(self)
        candidates, h.candidates = h.candidates, []
        self.snapshot(h, 100_000.0, "GBP")
        h.tick()
        h.candidates = candidates
        self.snapshot(h, 100_000.0, "USD")
        self.assertEqual((h.tick(15)["entry_block"], h.submits()), ("risk_halt_unknown:currency", 0))
        h = D23.LoopHarness(self)
        with mock.patch.object(type(h.loop.journal), "risk_block", side_effect=sqlite3.OperationalError("locked")):
            r = h.tick()
        self.assertEqual((r["entry"], h.submits()), (None, 0), r)

    def test_the_limit_can_only_be_made_tighter(self):
        for bad in (0.0, -0.1, 0.11, 1.0, float("nan"), True, None):
            with self.assertRaises(ValueError):
                LoopConfig(max_drawdown_from_peak=bad).validate()
        LoopConfig(max_drawdown_from_peak=0.05).validate()

    def test_everything_is_asked_again_after_the_slow_part(self):
        """The refresh inside the risk gate can take minutes. What was true before it must still be true after it."""
        for name, change, expect in (("kill", lambda h: setattr(h, "kill", True), "kill_switch_active_after_risk"), ("d0", lambda h: setattr(h, "d0", (False, "expired")), "d0_blocked_after_risk:expired"),
                                     ("d1", lambda h: setattr(h, "d1", (False, "market_closed")), "d1_blocked_after_risk:market_closed"), ("price", lambda h: h.prices.update(AAA=103.0), "entry_drift:AAA:0.0300"),
                                     ("stop", lambda h: h.prices.update(AAA=94.0), "price_outside_bracket:AAA")):
            h = D23.LoopHarness(self)

            def risk(change=change, h=h, **kw):
                h.clock.advance(3)
                change(h)
                return True, "allow", "dec-1"
            h.loop = h.make_loop(risk_gate=risk)
            r = h.tick()
            self.assertEqual((r["entry_block"], r["entry"], h.submits(), h.orders()), (expect, None, 0, []), name)

    def second_look(self, change):
        h = D23.LoopHarness(self)

        def risk(**kw):
            change(h)
            return True, "allow", "dec-1"
        h.loop = h.make_loop(risk_gate=risk)
        return h.tick()["entry_block"], h.submits()

    def test_only_a_real_yes_opens_a_gate(self):
        for name in ("d0", "d1"):
            for no in ("yes", 1, None):
                h = D23.LoopHarness(self)
                setattr(h, name, (no, "unclear"))
                self.assertEqual((h.tick()["entry_block"], h.submits()), ("%s_blocked:unclear" % name, 0))
                self.assertEqual(self.second_look(lambda h: setattr(h, name, (no, "unclear"))), ("%s_blocked_after_risk:unclear" % name, 0))
            self.assertEqual(self.second_look(lambda h: setattr(h, name, None)), ("%s_error_after_risk:TypeError" % name, 0))
        for unclear in (None, 0, "off"):
            self.assertEqual(self.second_look(lambda h: setattr(h, "kill", unclear)), ("kill_switch_active_after_risk", 0))
        self.assertEqual(self.second_look(lambda h: setattr(h.loop, "kill_switch_active", lambda: 1 / 0)), ("kill_switch_error_after_risk:ZeroDivisionError", 0))

    def test_a_quote_from_before_the_refresh_is_not_enough(self):
        from bot.paper_loop_d2.broker_port import Quote
        h = D23.LoopHarness(self)
        first = h.clock()
        h.broker.quote_override = lambda s, now: Quote(symbol=s, price=100.0, as_of_utc=first.isoformat(), delayed=False, source="t")

        def risk(**kw):
            h.clock.advance(3)
            return True, "allow", "dec-1"
        h.loop = h.make_loop(risk_gate=risk)
        r = h.tick()
        self.assertEqual((r["entry_block"], h.submits()), ("quote_stale:180s", 0))

    def test_m14_is_asked_for_the_largest_amount_that_may_be_sent(self):
        """The price may still move inside the allowed distance. M14 must have allowed that amount."""
        h = D23.LoopHarness(self)
        h.tick()
        c = h.candidates[0]
        self.assertAlmostEqual(h.last_risk_kw["notional_usd"], c.entry_ref_price * (1 + h.config.max_entry_drift_pct))
        self.assertEqual(h.orders()[0]["max_entry_price"], h.last_risk_kw["notional_usd"])            # R56-6: and that is the limit price of the order

    def test_an_order_from_before_midnight_is_not_written_down_as_never_sent(self):
        """Crash after sending; the order was filled and closed before midnight; the loop is back in the night."""
        loop = D23.LoopHarness(self)
        sent = datetime(2027, 1, 20, 20, 30, tzinfo=UTC)
        loop.clock.t = sent
        world = D23.FakeWorld()
        a = Adapter("test_a_look_across_midnight_is_never_complete")
        broker = a.adapter(world, clock=loop.clock)
        a.setUp()
        self.addCleanup(a.doCleanups)
        loop.loop = loop.make_loop(broker=broker, candidate_provider=lambda now: [])
        loop.loop.journal.begin_cycle("k", 1, sent)
        loop.loop.journal.plan_order(client_ref="k|AAA", cycle_key="k", strategy_id="s", symbol="AAA", direction="long", qty=1, entry_ref_price=100.0, stop_loss=95.0, take_profit=110.0, score=80.0,
                                     data_source=broker.data_source, risk_decision_id="d", equity_at_entry=1e6, now=sent, order_ref="M21L:x:k|AAA", account=broker.account)
        for minutes in (240, 15, 15, 15):
            loop.clock.advance(minutes)
            loop.loop.tick()
        self.assertEqual(loop.orders()[0]["state"], "NEEDS_REVIEW")
        self.assertEqual(loop.loop.tick()["entry_block"] or "journal_needs_review", "journal_needs_review")


class WholeChain(E2E._E2E):
    def test_limits_through_the_real_chain(self):
        for change, sent in (({}, 1), ({"ibkr.max_open_positions": 0}, 0), ({"ibkr.max_daily_loss": 0.0}, 0)):
            h = E2E.Chain(self, policy_overrides=change)
            r = h.tick()
            self.assertEqual(len(h.parents()), sent, r["entry_block"])
            if not sent:
                self.assertTrue(r["entry_block"].startswith("risk:risk_limits_not_set:"), r["entry_block"])


class CheckLimits(unittest.TestCase):
    """tools/paper_loop/check_limits.py: read the stored limits before the first supervised trade."""

    def run_it(self, policy=None, path=None, signed=True):
        import contextlib
        import io
        from tools.paper_loop import check_limits as C
        if path is None:
            path = os.path.join(tempfile.mkdtemp(), "signals.db")
            with sqlite3.connect(path) as c:
                c.execute("CREATE TABLE portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
                if policy:
                    save_policy(c, policy)
                    if signed:
                        _test_operator.signed_limits(self, c)
        content = lambda: Path(path).read_bytes() if os.path.exists(path) else None  # noqa: E731
        before = content()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = C.main(["--db", path])
        self.assertEqual(content(), before)      # it only reads
        return rc, out.getvalue()

    def test_only_a_complete_and_signed_set_is_ok(self):
        ok = {"global.max_auto_trading_capital": 50_000.0}
        self.assertEqual(self.run_it(F._valid_policy(**ok))[0], 0)
        rc, out = self.run_it(F._valid_policy(**ok), signed=False)
        self.assertEqual((rc, "risk_limits_not_signed:no_signed_limits" in out), (1, True))
        rc, out = self.run_it(F._valid_policy(**ok, **{"ibkr.max_daily_loss": 0.0}))
        self.assertEqual(rc, 1)
        self.assertIn("ibkr.max_daily_loss", out)
        self.assertIn("NOT SET", out)
        self.assertIn("risk_limits_too_high:global.max_auto_trading_capital", self.run_it(F._valid_policy(**{"global.max_auto_trading_capital": 100_000.0}))[1])

    def test_nothing_stored_or_no_database_is_not_ok(self):
        self.assertEqual(self.run_it()[0], 1)
        missing = os.path.join(tempfile.mkdtemp(), "none.db")
        self.assertEqual(self.run_it(path=missing)[0], 2)
        self.assertFalse(os.path.exists(missing))


class SetLimits(unittest.TestCase):
    """tools/paper_loop/set_limits.py: the only supported way to store the limits (A50-8: the page cannot)."""
    GOOD = {"--capital": "1500", "--single": "1500", "--daily-loss": "100", "--positions": "1", "--global-capital": "5000"}

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.db = os.path.join(d.name, "signals.db")
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")

    def run_it(self, *extra, sign="operator", **change):
        """With --write: the operator (or ``sign``) signs exactly what the tool prints, and the tool gets the file."""
        import contextlib
        import io
        from tools.paper_loop import set_limits as S
        args = [x for kv in dict(self.GOOD, **{"--" + k.replace("_", "-"): v for k, v in change.items()}).items() for x in kv] + ["--db", self.db]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            if "--write" in extra and sign:
                _test_operator.install(self)
                f = _test_operator.approval_file(self, lambda *t: self.printed(S, args + ["--text", *t]), who=sign)
                if f is None:
                    return 2, "refused already when the text was asked for"
                extra = extra + ("--approval", f)
            rc = S.main(args + list(extra))
        return rc, out.getvalue()

    @staticmethod
    def printed(tool, args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return out.getvalue() if tool.main(args) == 0 else None

    def stored(self):
        import json
        with sqlite3.connect(self.db) as c:
            r = c.execute("SELECT value FROM portfolio_risk_state").fetchone()
        return json.loads(r[0]) if r else None

    def put(self, p):
        import json
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT OR REPLACE INTO portfolio_risk_state VALUES ('broker_allocation_policy',?,'')", (p if isinstance(p, str) else json.dumps(p),))

    def test_only_the_five_numbers_change(self):
        from bot.paper_loop_d2.limits import limits_not_set
        old = F._valid_policy(**{"global.auto_trading_enabled": False, "global.auto_trading_enabled_until_utc": None, "global.kill_switch": True, "ibkr_live.kill_switch": True})
        self.put(old)
        self.assertEqual(self.run_it()[0], 3)
        self.assertEqual(self.stored(), old)                                       # shown only
        self.assertEqual(self.run_it("--write")[0], 0)
        new = self.stored()
        self.assertEqual(limits_not_set(new), [])
        for b, k in (("ibkr", "max_auto_trading_capital"), ("ibkr", "max_single_trade_amount"), ("ibkr", "max_daily_loss"), ("ibkr", "max_open_positions"), ("global", "max_auto_trading_capital")):
            self.assertNotEqual(new[b][k], old[b][k])
            new[b][k] = old[b][k]
        self.assertEqual(new, old)
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM risk_limit_changes").fetchone(), (1,))

    def test_an_empty_database_gets_limits_and_no_authorisation(self):
        self.assertEqual(self.run_it("--write")[0], 0)
        p = self.stored()
        self.assertFalse(any(p[b]["auto_trading_enabled"] for b in ("global", "ibkr_paper", "ibkr_live", "ibkr", "etoro")))
        self.assertEqual(CheckLimits.run_it(self, path=self.db)[0], 0)

    def test_refusals_change_nothing(self):
        from tools.paper_loop import set_limits as S
        for bad in (dict(capital="0"), dict(daily_loss="-1"), dict(positions="0"), dict(capital="inf"), dict(capital="nan"), dict(single="1501"), dict(global_capital="1000"), dict(capital="50001", global_capital="60000"), dict(capital="6000", single="5001", global_capital="6000"), dict(daily_loss="3001"), dict(positions="11"), dict(global_capital="50001")):
            self.assertEqual(self.run_it("--write", **bad)[0], 2, bad)
            self.assertIsNone(self.stored(), bad)
        for block in ("global", "ibkr_paper", "ibkr_live"):
            p = F._valid_policy(**{"global.auto_trading_enabled": False, "global.auto_trading_enabled_until_utc": None})
            p[block].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=F._future_utc_iso())
            self.put(p)
            rc, out = self.run_it("--write")
            self.assertEqual((rc, self.stored()), (2, p), block)
            self.assertIn("revoke it first", self.run_it()[1])
        for broken in ("{not json", "[1]"):
            self.put(broken)
            self.assertEqual(self.run_it("--write")[0], 2)
            with sqlite3.connect(self.db) as c:
                self.assertEqual(c.execute("SELECT value FROM portfolio_risk_state").fetchone()[0], broken)
        with sqlite3.connect(self.db) as c:
            with self.assertRaises(S.Refused):
                S.set_limits(c, {"ibkr.max_daily_loss": 1.0}, database=self.db, write=True)
        c.close()
        self.put(F._valid_policy(**{"global.auto_trading_enabled": False, "global.auto_trading_enabled_until_utc": None}))
        with sqlite3.connect(self.db) as c:
            with self.assertRaises(S.Refused):                                    # also when the other four are already there
                S.set_limits(c, {"ibkr.max_daily_loss": 1.0}, database=self.db, write=True)
        c.close()
        self.db += ".missing"
        self.assertEqual(self.run_it("--write")[0], 2)
        self.assertFalse(os.path.exists(self.db))


if __name__ == "__main__":
    unittest.main()

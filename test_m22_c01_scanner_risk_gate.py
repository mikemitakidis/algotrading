"""test_m22_c01_scanner_risk_gate.py: M22 C01 part 1, M14 for the scanner's own order path. Not connected, default off.

EVIDENCE CLASS: OFFLINE. The real M14 engine, the real audit tables and the real market-clock check on a temporary database;
broker, clock and quotes are given. No order, no broker, no network.
"""
from __future__ import annotations

import ast
import json
import os
import socket
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import unittest.mock
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.broker_allocation import load_policy, save_policy  # noqa: E402
from bot.brokers.base import OrderIntent  # noqa: E402
from bot.brokers.paper_broker import PaperBroker  # noqa: E402
from bot.flywheel import init_flywheel_tables  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.scanner_risk import gate as G  # noqa: E402
from bot.scanner_risk import governor_store as S  # noqa: E402
from bot.scanner_risk import permits as P  # noqa: E402
from test_m14_f_preflight import _seed_fresh_all_scopes, _valid_policy  # noqa: E402

REPO = Path(__file__).resolve().parent
UTC = timezone.utc
SEC = timedelta(seconds=1)
LEGS = "market DAY; target limit GTC; stop GTC"


def market(now, **kw):
    from bot.market_clock.decision import REASON_MARKET_OPEN, MarketClockDecision
    d = dict(may_submit=True, reason=REASON_MARKET_OPEN, market_calendar_id="US_EQ", source="alpaca", source_status="ok", market_clock_checked=True, as_of_utc=now.isoformat(),
             fetched_at_utc=now.isoformat(), next_open_utc=None, next_close_utc=(now + timedelta(hours=3)).isoformat(), regular_session_only=True)
    d.update(kw)
    known = MarketClockDecision.__dataclass_fields__
    return MarketClockDecision(**{k: v for k, v in d.items() if k in known})


class Broker:
    def __init__(self, name):
        self.name = name


class Base(unittest.TestCase):
    def setUp(self):
        f = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        f.close()
        self.path = f.name
        self.addCleanup(os.unlink, self.path)
        self.now = datetime.now(UTC)
        with closing(self.conn()) as c:
            init_flywheel_tables(c)
            save_policy(c, self.policy())
            _seed_fresh_all_scopes(c)
            S.create(c)
            P.create(c)
            S.manual_reset(c, "ibkr_paper", Authority.AUTO_ALLOWED, reason="test", actor="operator")
        self.quotes, self.state = [], market(self.now)
        self.q = G.Quote(99.98, 100.02, self.now - SEC)
        self.broker = Broker("ibkr_paper")
        self.gateway = ("a" * 32, 3600.0)                                 # there is no systemd with a gateway here; everything else about the sender is real
        p = unittest.mock.patch.object(P.session_proof, "_gateway", side_effect=lambda scope: self.gateway)
        p.start()
        self.addCleanup(p.stop)

    def policy(self, **kw):
        return _valid_policy(**dict({"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": (self.now + timedelta(hours=2)).isoformat(), "ibkr.max_single_trade_amount": 5000.0,
                                     "ibkr.max_auto_trading_capital": 50000.0, "etoro.max_single_trade_amount": 5000.0, "etoro.max_auto_trading_capital": 5000.0}, **kw))

    def conn(self):
        return sqlite3.connect(self.path)

    def intent(self, **kw):
        return OrderIntent(**dict(dict(signal_id=1, symbol="AAPL", direction="long", route="IBKR", entry_price=100.0, stop_loss=96.0, target_price=106.0, valid_count=3, strategy_version=1, position_size=10.0), **kw))

    def gate(self, mode="enforce", **kw):
        def quote(s):
            self.quotes.append(s)
            return self.q
        return G.ScannerRiskGate(**dict(dict(mode=mode, conn_factory=self.conn, market_state=lambda: self.state, quote=quote, clock=lambda: self.now), **kw))

    def ask(self, mode="enforce", legacy=(True, None), intent=None, terms=None, **kw):
        self.refs = getattr(self, "refs", 0) + 1                                                   # every order has its own reference
        t = dict(dict(order_ref="scan-%d" % self.refs, contract="etoro_instrument:1001" if str(self.broker.name).startswith("etoro") else "ibkr_conid:265598", protection=LEGS), **(terms or {}))
        return self.gate(mode, **kw).decide(self.broker, intent or self.intent(), *legacy, **t)

    def rows(self, table="risk_decisions"):
        with closing(self.conn()) as c:
            c.row_factory = sqlite3.Row
            return [dict(r) for r in c.execute("SELECT * FROM %s" % table)]

    def authority(self, scope="ibkr_paper"):
        with closing(self.conn()) as c:
            return S.read(c, scope)

    def order(self, record, intent=None, **kw):
        o = P.order_from(intent or self.intent(), scope="ibkr_paper", order_ref=record["order_ref"], contract="ibkr_conid:265598", protection=LEGS)
        return P.Order(**dict(vars(o), **kw))

    def claim(self, decision_id, order, now=None):
        with closing(self.conn()) as c:
            return P.claim(c, decision_id, order, claimed_by="adapter", now=now or datetime.now(UTC))

    def refused(self, decision_id, order, why, **kw):
        r = self.claim(decision_id, order, **kw)
        self.assertEqual((r.may_send, r.known, why in r.reason), (False, False, True), r)

    def no(self, r, why):
        self.assertEqual((r[0], why in r[1]), (False, True), r)


class Modes(Base):
    def test_off_changes_nothing_and_asks_nobody(self):
        n = len(self.rows())
        for legacy in ((True, None), (False, "max_open_positions_5")):
            self.assertEqual(self.ask("off", legacy), (*legacy, {}))
        self.assertEqual((len(self.rows()), self.quotes), (n, []))

    def test_the_mode_comes_from_one_variable_and_default_is_off(self):
        for env, want in (({}, "off"), ({G.MODE_VARIABLE: ""}, "off"), ({G.MODE_VARIABLE: "shadow"}, "shadow"), ({G.MODE_VARIABLE: "enforce"}, "enforce"), ({G.MODE_VARIABLE: "Enforce"}, "invalid"), ({G.MODE_VARIABLE: "on"}, "invalid"), ({G.MODE_VARIABLE: " "}, "invalid")):
            self.assertEqual(G.mode_from(env), want)
        for mode in ("invalid", "", None, "ON"):                                                   # a typing error never means "off"
            self.no(self.ask(mode), "scanner_m14_mode_invalid")

    def test_enforce_needs_both(self):
        ok = self.ask()
        self.assertEqual((ok[0], ok[1], ok[2]["allow"], ok[2]["reason"]), (True, None, True, "risk_authority_allow"), ok)
        n = len(self.rows())
        r = self.ask(legacy=(False, "zero_position_size"))
        self.assertEqual((r[0], r[1], r[2]["reason"], len(self.rows())), (False, "zero_position_size", "not_asked", n))
        for not_true in (None, 1, "yes"):
            self.assertFalse(self.ask(legacy=(not_true, None))[0])
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**{"global.kill_switch": True}))
        self.no(self.ask(), "global_kill")

    def test_shadow_never_changes_the_verdict(self):
        broken = dict(conn_factory=lambda: 1 / 0)
        for legacy in ((True, None), (False, "duplicate_AAPL_long")):
            for kw in ({}, broken, dict(market_state=lambda: 1 / 0), dict(quote=lambda s: 1 / 0)):
                r = self.ask("shadow", legacy, **kw)
                self.assertEqual(r[:2], legacy)
                self.assertEqual((r[2]["mode"], r[2]["legacy"]), ("shadow", legacy[0]))
        before = self.authority()
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**{"global.kill_switch": True}))
        r = self.ask("shadow")
        self.assertEqual((r[0], r[2]["allow"], "global_kill" in r[2]["reason"]), (True, False, True))
        self.assertEqual(self.authority(), before)                                                 # and leaves no trace in the authority
        self.assertIsNotNone(r[2]["decision_id"])

    def test_every_error_refuses_in_enforce(self):
        for kw, why in ((dict(conn_factory=lambda: 1 / 0), "ZeroDivisionError"), (dict(market_state=lambda: 1 / 0), "market_state_error"), (dict(quote=lambda s: 1 / 0), "ZeroDivisionError"), (dict(clock=lambda: 1 / 0), "ZeroDivisionError"),
                        (dict(refresher=lambda s: 1 / 0), "ZeroDivisionError"), (dict(refresher=lambda s: (False, "rc_1")), "risk_refresh_block:rc_1"), (dict(refresher=lambda s: (1, "x")), "risk_refresh_block"), (dict(conn_factory=lambda: sqlite3.connect(":memory:")), "scanner_m14_error")):
            self.no(self.ask(**kw), why)
        self.assertTrue(self.ask(refresher=lambda s: (True, "ok"))[0])


class Inputs(Base):
    def test_the_market_must_be_proven_open(self):
        for kw, why in ((dict(may_submit=False, reason="market_closed"), "market_not_open:market_closed"), (dict(fetched_at_utc=(self.now - 60 * SEC).isoformat()), "market_state_stale"), (dict(source="somebody"), "untrusted_source")):
            self.state = market(self.now, **kw)
            self.no(self.ask(), why)
        self.state = True
        self.no(self.ask(), "market_state_untrusted_type")

    def test_a_quote_is_required_fresh_and_narrow(self):
        for q in (None, G.Quote(None, 100.0, self.now), G.Quote(100.0, None, self.now), G.Quote(101.0, 100.0, self.now), G.Quote(0.0, 100.0, self.now), G.Quote(float("nan"), 100.0, self.now), G.Quote(99.9, 100.1, None), G.Quote(99.9, 100.1, self.now.replace(tzinfo=None)), (99.9, 100.1, self.now)):
            self.q = q
            self.no(self.ask(), "quote_missing_or_unusable")
        self.q = G.Quote(99.98, 100.02, self.now + 6 * SEC)
        self.no(self.ask(), "quote_from_the_future")
        self.q = G.Quote(99.98, 100.02, self.now - 31 * SEC)
        self.no(self.ask(), "quote_stale")
        self.q = G.Quote(99.0, 100.0, self.now)
        self.no(self.ask(), "spread_too_wide")
        self.q = G.Quote(99.98, 100.02, self.now - 29 * SEC)
        self.assertTrue(self.ask()[0])

    def test_the_amount_is_what_would_really_be_ordered(self):
        """The IBKR adapter sends max(1, round(size)) shares; 0.4 shares would become a whole one."""
        self.assertIn("qty          = max(1, round(intent.position_size or 1))", (REPO / "bot/brokers/ibkr_broker.py").read_text())
        for size, qty in ((10.0, 10), (0.4, 1), (2.5, 2), (3.5, 4), (12.6, 13)):
            self.assertEqual(G.order_quantity(size), qty)
            self.assertEqual(self.ask(intent=self.intent(position_size=size))[2]["amount_usd"], qty * 100.02)
        for size in (None, 0, 0.0, -1.0, float("nan"), True, "10"):
            self.assertIsNone(G.order_quantity(size))
            self.no(self.ask(intent=self.intent(position_size=size)), "intent_incomplete")
        self.no(self.ask(intent=self.intent(position_size=51.0)), "single_trade_cap")

    def test_an_incomplete_or_absurd_intent(self):
        for kw in (dict(symbol=""), dict(symbol=None), dict(direction="buy"), dict(entry_price=0.0), dict(stop_loss=0.0), dict(target_price=None), dict(entry_price=float("inf"))):
            self.no(self.ask(intent=self.intent(**kw)), "intent_incomplete")
        for kw in (dict(stop_loss=101.0), dict(target_price=99.0), dict(direction="short")):
            self.no(self.ask(intent=self.intent(**kw)), "wrong_side")

    def test_the_scope(self):
        for name in ("ibkr", "paper", "etoro", "", None):
            self.broker = Broker(name)
            self.no(self.ask(), "unknown_broker_scope")
        self.broker = Broker("ibkr_live")
        self.no(self.ask(), "governor_state_missing")

    def test_m14_unknown_data_blocks(self):
        with closing(self.conn()) as c, c:
            c.execute("DELETE FROM daily_state_per_broker WHERE broker_scope='ibkr_live'")
        self.assertTrue(self.ask()[0])                                                              # paper trading never needs data of the LIVE account (PR #36)
        with closing(self.conn()) as c, c:
            c.execute("DELETE FROM daily_state_per_broker WHERE broker_scope='ibkr_paper'")
        r = self.ask()
        self.assertFalse(r[0])
        self.assertIn("unknown", r[1])


class Exemption(Base):
    def test_only_the_exact_class_is_exempt(self):
        class Imitation(PaperBroker):
            pass
        n = len(self.rows())
        self.broker = PaperBroker()
        r = self.ask()
        self.assertEqual((r[0], r[2]["exempt"], len(self.rows()), self.quotes), (True, True, n, []))
        self.assertEqual(self.ask(legacy=(False, "x"))[:2], (False, "x"))
        self.broker = Imitation()
        self.no(self.ask(), "unknown_broker_scope")

    def test_the_exempt_broker_cannot_reach_a_broker(self):
        """T-J: every project module it can import, and the network libraries."""
        seen, todo, banned = set(), ["bot.brokers.paper_broker"], ("bot.brokers.ibkr", "bot.etoro", "ib_insync", "requests", "urllib.request", "http.client", "httpx", "aiohttp", "websockets", "socket")
        while todo:
            m = todo.pop()
            if m in seen:
                continue
            seen.add(m)
            f = REPO / (m.replace(".", "/") + ".py")
            f = f if f.exists() else REPO / m.replace(".", "/") / "__init__.py"
            for n in ast.walk(ast.parse(f.read_text())) if f.exists() else []:
                names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module] + ["%s.%s" % (n.module, a.name) for a in n.names] if isinstance(n, ast.ImportFrom) and n.module else []
                for x in names:
                    if x == "bot.etoro.signal_only_broker" or x.startswith("bot.etoro.signal_only_broker."):       # refuses every order; followed further below
                        todo.append("bot.etoro.signal_only_broker")
                        continue
                    self.assertFalse(any(x == b or x.startswith(b + ".") or (b.startswith("bot.") and x.startswith(b)) for b in banned), "%s imports %s" % (m, x))
                    if x.startswith("bot.") and ((REPO / (x.replace(".", "/") + ".py")).exists() or (REPO / x.replace(".", "/")).is_dir()):
                        todo.append(x)
        self.assertLessEqual({"bot.runtime_policy", "bot.etoro.signal_only_broker"}, seen)
        with unittest.mock.patch.object(socket, "socket", side_effect=AssertionError("network")), unittest.mock.patch.object(subprocess, "Popen", side_effect=AssertionError("process")), \
                unittest.mock.patch("bot.brokers.paper_broker.ORDERS_FILE", Path(self.path + ".jsonl")):
            self.addCleanup(lambda: Path(self.path + ".jsonl").unlink(missing_ok=True))
            self.assertIn(PaperBroker().submit(self.intent()).status, ("paper_logged", "signal_only_skipped"))


class Governor(Base):
    def test_a_missing_row_means_signal_only(self):
        with closing(self.conn()) as c, c:
            c.execute("DELETE FROM risk_governor_state")
        s, v, why = self.authority()
        self.assertEqual((s.authority, v, why), (Authority.SIGNAL_ONLY, 0, "governor_state_missing"))
        self.no(self.ask(), "governor_state_missing")
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**{"global.kill_switch": True}))
        self.no(self.ask(), "global_kill")
        self.assertEqual(self.authority()[2], "governor_state_missing")                            # no decision ever creates a row, only the operator does
        with closing(self.conn()) as c, c:
            c.execute("DROP TABLE risk_governor_state")
        self.assertEqual(self.authority()[2], "governor_state_unreadable")
        self.no(self.ask(), "")

    def test_damaged_rows_mean_signal_only(self):
        for sql in ("source_decision_id='nobody'", "latched_reasons_json='x'", "latched_reasons_json='{}'", "latched_reasons_json='[1]'", "fresh_consecutive_count='x'", "version='x'"):
            with closing(self.conn()) as c, c:
                c.execute("PRAGMA ignore_check_constraints=1")
                c.execute("UPDATE risk_governor_state SET " + sql)
            s, v, why = self.authority()
            self.assertEqual((s.authority, v), (Authority.SIGNAL_ONLY, 0), sql)
            self.assertTrue(why)
            self.no(self.ask(), why)
            with closing(self.conn()) as c, c:
                c.execute("UPDATE risk_governor_state SET latched_reasons_json='[]', fresh_consecutive_count=0, version=1, source_decision_id=(SELECT decision_id FROM risk_decisions WHERE source='manual_reset' LIMIT 1)")
            self.assertEqual(self.authority()[2], "")

    def test_a_downgrade_holds_for_the_next_decision_until_the_operator_lifts_it(self):
        self.assertTrue(self.ask()[0])
        with closing(self.conn()) as c:
            good = self.policy()
            save_policy(c, self.policy(**{"global.kill_switch": True}))
        self.no(self.ask(), "global_kill")
        self.assertLess(self.authority()[0].authority, Authority.ONE_SHOT_MANUAL)
        with closing(self.conn()) as c:
            save_policy(c, good)
        self.no(self.ask(), "authority")                                                           # the switch is off again, the downgrade stays
        with closing(self.conn()) as c:
            S.manual_reset(c, "ibkr_paper", Authority.AUTO_ALLOWED, reason="checked", actor="operator")
        self.assertTrue(self.ask()[0])
        ev = self.rows("risk_governor_events")
        self.assertEqual([e["cause"] for e in ev][0], "manual_reset")
        self.assertTrue(any("global_kill" in e["cause"] for e in ev))
        ids = {d["decision_id"] for d in self.rows()}
        self.assertTrue(all(e["decision_id"] in ids for e in ev))

    def test_a_decision_can_never_raise(self):
        with closing(self.conn()) as c:
            S.manual_reset(c, "ibkr_paper", Authority.PAPER_ONLY, reason="t", actor="operator")
            with unittest.mock.patch.object(S, "propose", return_value=S.GovernorState(authority=Authority.AUTO_ALLOWED)):
                with self.assertRaises(S.StoreError):
                    S.lower(c, "ibkr_paper", SimpleNamespace(broker_scope="ibkr_paper", decision_id="x", reason_codes=(), result="allow"), actor="a")
            self.assertEqual(S.read(c, "ibkr_paper")[0].authority, Authority.PAPER_ONLY)
            with self.assertRaises(S.StoreError):
                S.lower(c, "ibkr_paper", SimpleNamespace(broker_scope="etoro_paper"), actor="a")

    def test_two_writers_at_once(self):
        with closing(self.conn()) as c:
            _, v, _ = S.read(c, "ibkr_paper")
            c.execute("UPDATE risk_governor_state SET version=version+1")
            with self.assertRaises(S.StoreError):
                S._write(c, "ibkr_paper", Authority.AUTO_ALLOWED, S.CLOSED, v, "manual_reset", "d", "a", "c", "t")

    def test_real_money_cannot_be_switched_on(self):
        with closing(self.conn()) as c:
            for scope in S.REAL_MONEY:
                for a in (Authority.PAPER_ONLY, Authority.ONE_SHOT_MANUAL, Authority.AUTO_ALLOWED):
                    with self.assertRaisesRegex(S.StoreError, "real-money"):
                        S.manual_reset(c, scope, a, reason="x", actor="operator")
            S.manual_reset(c, "ibkr_live", Authority.SIGNAL_ONLY, reason="x", actor="operator")
            c.execute("UPDATE risk_governor_state SET authority='AUTO_ALLOWED' WHERE broker_scope='ibkr_live'")         # written past this module
            self.assertEqual(S.read(c, "ibkr_live")[::2], (S.CLOSED, "real_money_scope_is_switched_off"))
            for bad in (dict(reason=" "), dict(actor="")):
                with self.assertRaises(S.StoreError):
                    S.manual_reset(c, "ibkr_paper", Authority.OFF, **dict(dict(reason="r", actor="a"), **bad))
            with self.assertRaises(S.StoreError):
                S.manual_reset(c, "paper", Authority.OFF, reason="r", actor="a")
            for sql in ("UPDATE risk_governor_events SET actor='x'", "DELETE FROM risk_governor_events"):
                with self.assertRaises(sqlite3.DatabaseError):
                    c.execute(sql)

    def test_a_damaged_row_can_be_repaired_by_the_operator(self):
        with closing(self.conn()) as c:
            c.execute("UPDATE risk_governor_state SET source_decision_id='nobody'")
            c.commit()
            S.manual_reset(c, "ibkr_paper", Authority.PAPER_ONLY, reason="repair", actor="operator")
            self.assertEqual((S.read(c, "ibkr_paper")[0].authority, S.read(c, "ibkr_paper")[2]), (Authority.PAPER_ONLY, ""))
        self.assertEqual(self.rows("risk_governor_events")[-1]["authority_before"], "SIGNAL_ONLY")


class Permission(Base):
    """One decision of M14 lets one order pass, and only this one."""

    def test_one_permission_is_not_enough_for_two_orders(self):
        """Review of 30 Dec: two orders that look the same (symbol, side, amount) and one decision. Only one of them may pass."""
        r = self.ask()[2]
        first, second = self.order(r), self.order(r, order_ref="scan-other")
        self.assertEqual({k for k in vars(first) if vars(first)[k] != vars(second)[k]}, {"order_ref"})
        self.assertEqual(self.claim(r["decision_id"], first), P.Claim(True, "claimed"))
        self.refused(r["decision_id"], second, "another_order")
        self.assertEqual(len(self.rows("risk_order_claims")), 1)
        r = self.ask()[2]                                                                          # also if the wrong one comes first
        self.refused(r["decision_id"], self.order(r, order_ref="scan-other"), "another_order")
        self.assertTrue(self.claim(r["decision_id"], self.order(r)).may_send)

    def test_the_same_order_may_ask_again_but_is_told_so(self):
        r = self.ask()[2]
        self.assertTrue(self.claim(r["decision_id"], self.order(r)).may_send)
        for _ in range(3):
            self.assertEqual(self.claim(r["decision_id"], self.order(r)), P.Claim(False, "claimed_before_look_for_it_at_the_broker", True))
        self.assertEqual(len(self.rows("risk_order_claims")), 1)
        self.assertTrue(self.claim(r["decision_id"], self.order(r), now=datetime.now(UTC) + 3600 * SEC).known)      # also later: "too old" would hide that it may have been sent

    def test_a_reference_is_used_once_also_with_a_new_decision(self):
        a = self.ask(terms=dict(order_ref="same"))[2]
        b = self.ask(terms=dict(order_ref="same"))[2]
        self.assertNotEqual(a["decision_id"], b["decision_id"])
        self.assertTrue(self.claim(b["decision_id"], self.order(b)).may_send)
        self.refused(a["decision_id"], self.order(a), "reference_already_used")

    def test_nothing_may_be_exchanged(self):
        r = self.ask()[2]
        for kw in (dict(scope="ibkr_live"), dict(contract="ibkr_conid:1"), dict(symbol="MSFT"), dict(quantity=9), dict(quantity=11), dict(entry=99.99), dict(stop=95.0), dict(stop=96.01), dict(target=107.0),
                   dict(protection="market DAY; no stop"), dict(strategy_version=2), dict(side="short", stop=106.0, target=96.0)):
            self.refused(r["decision_id"], self.order(r, **kw), "another_order")
        self.assertEqual(self.rows("risk_order_claims"), [])
        self.assertEqual(self.order(r).digest(), self.order(r, entry=100, stop=96, target=106).digest())                    # 100 and 100.0 are one price
        self.assertTrue(self.claim(r["decision_id"], self.order(r)).may_send)

    def test_two_callers_at_the_same_moment(self):
        r = self.ask()[2]
        for orders in ([self.order(r)] * 8, [self.order(r, order_ref="x%d" % k) for k in range(8)]):
            got, start = [], threading.Barrier(8)

            def one(o):
                with closing(sqlite3.connect(self.path, timeout=20)) as c:
                    start.wait()
                    got.append(P.claim(c, r["decision_id"], o, claimed_by="t", now=datetime.now(UTC)))
            ts = [threading.Thread(target=one, args=(o,)) for o in orders]
            [t.start() for t in ts]
            [t.join() for t in ts]
            same = orders[0] == orders[1]
            self.assertEqual((sum(g.may_send for g in got), sum(g.known for g in got)), (1, 7) if same else (0, 0), got)
        self.assertEqual(len(self.rows("risk_order_claims")), 1)

    def test_the_lock_is_taken_before_the_first_look(self):
        """While one claim is being checked nobody else can write, so nothing it has read can change before it is stored."""
        r, tried = self.ask()[2], []

        def look(conn):
            with closing(sqlite3.connect(self.path, timeout=0)) as other:
                try:
                    other.execute("INSERT INTO risk_order_claims VALUES ('d','r','x','a','t','ibkr_paper','A','long',1,1.0,'ibkr_conid:1',NULL,NULL,'s')")
                    tried.append("written")
                except sqlite3.OperationalError as exc:
                    tried.append(str(exc))
            return real(conn)
        real = P.policy_digest
        with unittest.mock.patch.object(P, "policy_digest", look):
            self.assertTrue(self.claim(r["decision_id"], self.order(r)).may_send)
        self.assertEqual(tried, ["database is locked"])

    def test_the_database_itself_allows_one(self):
        with closing(self.conn()) as c:
            c.execute("INSERT INTO risk_order_claims VALUES ('d1','r1','x','a','t','ibkr_paper','A','long',1,1.0,'ibkr_conid:1',NULL,NULL,'s')")
            c.execute("INSERT INTO risk_order_events (order_ref, kind, evidence, at_utc) VALUES ('r1','arrived','{}','t')")
            for row in ("('d1','r2','x','a','t','ibkr_paper','A','long',1,1.0,'ibkr_conid:1',NULL,NULL,'s')", "('d2','r1','x','a','t','ibkr_paper','A','long',1,1.0,'ibkr_conid:1',NULL,NULL,'s')", "('d3','r3','x','a','t','ibkr_paper','A','long',0,1.0,'ibkr_conid:1',NULL,NULL,'s')", "('d4','r4','x','a','t','ibkr_paper','A','long',1,0.0,'ibkr_conid:1',NULL,NULL,'s')"):
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute("INSERT INTO risk_order_claims VALUES " + row)
            c.execute("INSERT INTO risk_order_permits VALUES ('d1','r1','x','{}','p','AUTO_ALLOWED','t')")
            for t in ("risk_order_claims", "risk_order_permits", "risk_order_events"):
                for sql in ("UPDATE %s SET order_ref='z'", "DELETE FROM %s"):
                    with self.assertRaises(sqlite3.DatabaseError):
                        c.execute(sql % t)

    def test_changed_rules_end_a_permission(self):
        r = self.ask()[2]
        with closing(self.conn()) as c:
            good = load_policy(c)
            save_policy(c, self.policy(**{"global.kill_switch": True}))
        self.refused(r["decision_id"], self.order(r), "policy_changed")
        with closing(self.conn()) as c:
            save_policy(c, good)
            S.manual_reset(c, "ibkr_paper", Authority.PAPER_ONLY, reason="less", actor="operator")
        self.refused(r["decision_id"], self.order(r), "authority_lowered")
        with closing(self.conn()) as c, c:
            c.execute("UPDATE risk_governor_state SET source_decision_id='nobody'")
        self.refused(r["decision_id"], self.order(r), "authority_lowered")
        with closing(self.conn()) as c:
            S.manual_reset(c, "ibkr_paper", Authority.AUTO_ALLOWED, reason="back", actor="operator")
        self.assertTrue(self.claim(r["decision_id"], self.order(r)).may_send)

    def test_a_policy_changed_while_m14_decides(self):
        """The digest is read before the decision: the change is noticed at the claim, whichever version M14 has used."""
        import bot.risk_authority.preflight as F
        real = F.run_risk_preflight

        def meanwhile(conn, **kw):
            res = real(conn, **kw)
            with closing(self.conn()) as c:
                save_policy(c, self.policy(**{"ibkr.max_single_trade_amount": 4999.0}))
            return res
        with unittest.mock.patch.object(F, "run_risk_preflight", meanwhile):
            r = self.ask()[2]
        self.refused(r["decision_id"], self.order(r), "policy_changed")

    def test_age_and_forgery(self):
        r = self.ask()[2]
        o = self.order(r)
        for now in (datetime.now(UTC) + 31 * SEC, datetime.now(UTC) - 10 * SEC):
            self.refused(r["decision_id"], o, "too_old", now=now)
        self.refused(r["decision_id"], o, "claim_error", now=datetime.now())
        for forged in (None, "", True, {"allow": True}, SimpleNamespace(allow=True)):
            self.refused(forged, o, "no_decision")
        self.refused("made-up", o, "unknown_decision")
        for not_an_order in (None, vars(o), SimpleNamespace(**vars(o))):
            self.refused(r["decision_id"], not_an_order, "no_order")
        with closing(self.conn()) as c:
            for who in ("", " ", None):
                self.assertFalse(P.claim(c, r["decision_id"], o, claimed_by=who, now=datetime.now(UTC)).may_send)
        self.assertEqual(self.rows("risk_order_claims"), [])

    def test_refusals_resets_shadow_runs_and_other_actors_are_no_permission(self):
        self.q = G.Quote(99.0, 100.0, self.now)
        r = self.ask()[2]
        self.refused(r["decision_id"], self.order(r), "no_permission")
        self.assertEqual(self.rows("risk_order_permits"), [])
        self.q = G.Quote(99.98, 100.02, self.now)
        r = self.ask("shadow")[2]
        self.assertTrue(r["allow"])
        self.refused(r["decision_id"], self.order(r), "no_permit")                                 # watching allows nothing
        r = self.ask()[2]
        o, d = self.order(r), r["decision_id"]
        self.refused([x for x in self.rows() if x["source"] == "manual_reset"][0]["decision_id"], o, "no_permission")
        req = json.loads([x for x in self.rows() if x["decision_id"] == d][0]["request_json"])
        for sql in ("actor='paper_loop'", "source='manual'", "requested_action='trade_close'", "request_json='x'", "request_json='{}'", "taken_at='x'", "broker_scope='ibkr_live'",
                    *("request_json='%s'" % json.dumps(dict(req, **kw)) for kw in (dict(symbol="MSFT"), dict(side="short"), dict(leverage=2), dict(amount_usd=999.0), dict(amount_usd=None), dict(amount_usd=float("nan")), dict(amount_usd=True)))):
            with closing(self.conn()) as c, c:
                old = c.execute("SELECT actor, source, requested_action, request_json, taken_at, broker_scope FROM risk_decisions WHERE decision_id=?", (d,)).fetchone()
                c.execute("UPDATE risk_decisions SET %s WHERE decision_id=?" % sql, (d,))
            self.assertFalse(self.claim(d, o).may_send, sql)
            with closing(self.conn()) as c, c:
                c.execute("UPDATE risk_decisions SET actor=?, source=?, requested_action=?, request_json=?, taken_at=?, broker_scope=? WHERE decision_id=?", (*old, d))
        self.assertTrue(self.claim(d, o).may_send)

    def test_the_claim_is_stored_before_it_counts(self):
        r = self.ask()[2]
        with closing(self.conn()) as c:
            c.execute("UPDATE risk_governor_state SET updated_by=updated_by")                      # the caller has an open transaction
            self.assertEqual(P.claim(c, r["decision_id"], self.order(r), claimed_by="a", now=datetime.now(UTC)), P.Claim(False, "inside_another_transaction"))
            c.rollback()
            with closing(sqlite3.connect(self.path, timeout=0)) as other:
                other.execute("BEGIN IMMEDIATE")                                                   # somebody else holds the lock
                c.execute("PRAGMA busy_timeout=0")
                self.assertEqual(P.claim(c, r["decision_id"], self.order(r), claimed_by="a", now=datetime.now(UTC)).reason, "claim_error:OperationalError")
                other.rollback()
            self.assertTrue(P.claim(c, r["decision_id"], self.order(r), claimed_by="a", now=datetime.now(UTC)).may_send)
            self.assertFalse(c.in_transaction)
        self.assertEqual(len(self.rows("risk_order_claims")), 1)                                   # seen by another connection

    def test_without_tables_or_policy_nothing_passes(self):
        r = self.ask()[2]
        with closing(self.conn()) as c, c:
            c.execute("DELETE FROM portfolio_risk_state")
        self.refused(r["decision_id"], self.order(r), "claim_error:PermitError")
        self.no(self.ask(), "policy_missing")
        with closing(self.conn()) as c:
            save_policy(c, self.policy())
            c.execute("DROP TABLE risk_order_permits")
        self.no(self.ask(), "scanner_m14_error:OperationalError")
        self.refused(r["decision_id"], self.order(r), "claim_error:OperationalError")

    def test_an_order_must_be_described_completely(self):
        for t in (dict(order_ref=None), dict(order_ref=""), dict(order_ref=" x"), dict(order_ref="x" * 41), dict(order_ref=5), dict(protection=None), dict(protection="")):
            self.no(self.ask(terms=t), "reference_or_text_missing")
        for c in (None, "", "AAPL", "ibkr_conid:AAPL", "ibkr_conid:0", "ibkr_conid:12x", "ibkr_conid:\u0661", "etoro_instrument:1001", 265598):
            self.no(self.ask(terms=dict(contract=c)), "contract_not_identified")
        self.assertEqual(self.ask("shadow", terms=dict(contract=None))[:2], (True, None))
        r = self.ask()[2]
        for kw in (dict(quantity=0), dict(quantity=10.0), dict(quantity=True), dict(entry=None), dict(entry=float("nan")), dict(strategy_version=None), dict(stop=101.0), dict(side="buy"), dict(scope="paper"), dict(target=0.0)):
            with self.assertRaises(P.PermitError):
                self.order(r, **kw)
        with self.assertRaises(P.PermitError):
            P.order_from(self.intent(position_size=None), scope="ibkr_paper", order_ref="x", contract="ibkr_conid:1", protection=LEGS)
        self.broker = Broker("etoro_paper")
        self.no(self.ask(terms=dict(contract="ibkr_conid:265598")), "contract_not_identified")

    def test_the_order_is_what_the_adapter_sends(self):
        src = (REPO / "bot/brokers/ibkr_broker.py").read_text()
        for line in ("lmtPrice=round(intent.target_price, 2)", "stopPrice=round(intent.stop_loss, 2)", "parent = MarketOrder(action, qty)"):
            self.assertIn(line, src)
        i = self.intent(stop_loss=95.994, target_price=106.006, position_size=2.5)
        r = self.ask(intent=i)[2]
        o = self.order(r, i)
        self.assertEqual((o.quantity, o.stop, o.target), (2, 95.99, 106.01))
        self.assertTrue(self.claim(r["decision_id"], o).may_send)


class TwoApprovals(Base):
    """Second review of 30 Dec: each order alone is within the limit, both together are not. M14 sees an order only after it has become a position."""

    def test_two_good_decisions_must_not_break_a_limit_together(self):
        with closing(self.conn()) as c:
            save_policy(c, self.policy(**{"ibkr.max_single_trade_amount": 1500.0, "ibkr.max_auto_trading_capital": 1500.0}))
        a, b = self.ask()[2], self.ask(intent=self.intent(symbol="MSFT"))[2]
        self.assertEqual((a["allow"], b["allow"]), (True, True))
        got = [self.claim(a["decision_id"], self.order(a)).may_send, self.claim(b["decision_id"], self.order(b, self.intent(symbol="MSFT"))).may_send]
        self.assertEqual(got, [True, False])


class NotConnected(unittest.TestCase):
    def test_nothing_uses_it_yet(self):
        users = [str(p.relative_to(REPO)) for p in REPO.rglob("*.py") if "scanner_risk" in p.read_text(errors="replace") and "venv" not in p.parts and not p.name.startswith("test_") and p.parent.name != "scanner_risk"]
        self.assertEqual(users, [])

    def test_it_sends_nothing_and_never_passes_an_assumed_market(self):
        for f in ("gate", "governor_store", "permits", "admission"):
            src = (REPO / ("bot/scanner_risk/%s.py" % f)).read_text()
            self.assertNotRegex(src, r"\.submit\(|placeOrder|os\.environ|getenv|requests|urllib|socket")
        src = (REPO / "bot/scanner_risk/gate.py").read_text()
        self.assertLess(src.index("if is_open is not True"), src.index("market_open=True"))
        self.assertEqual(src.count("market_open=True"), 1)


if __name__ == "__main__":
    unittest.main()

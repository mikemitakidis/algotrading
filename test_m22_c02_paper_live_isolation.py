"""test_m22_c02_paper_live_isolation.py: M22 C02, paper/live separation audit.

  A. Inventory: every place in runtime code that can connect to IBKR or place, change or cancel an order is listed here.
     A new one fails this test until it has been reviewed.
  B. The scanner's LIVE order path: with every combination of its gates short of ALL of them, nothing is even connected.
  C. The paper loop cannot be pointed at LIVE by any setting, port, account or session.
  D. Paper authorisation (D0) never enables LIVE and never widens the allowed brokers.
  E. M14 reads an empty, missing or malformed broker list as "none" (it used to read it as "all").
     The engine's environment-only policy (its defaults allow every broker) is unreachable for runtime code.
  F. The isolation check and the routing restriction, on temporary files.

OFFLINE: no broker, no network. LIVE is never contacted; the matrix proves that the connection is not attempted.
"""
from __future__ import annotations

import ast
import io
import itertools
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import test_m14_e_engine as E  # noqa: E402
from bot.broker_allocation import DEFAULT_POLICY, POLICY_KEY, is_auto_trading_allowed, is_broker_allowed, load_policy, save_policy  # noqa: E402
from bot.brokers import ibkr_broker as IB  # noqa: E402
from bot.brokers.base import OrderIntent  # noqa: E402
from bot.paper_loop_d2 import ibkr_adapter as AD  # noqa: E402
from bot.risk_authority.engine import ALL_BROKER_SCOPES, decide, policy_view_from_allocation_policy  # noqa: E402
from tools.paper_loop import m21_1extra_d0_auth_cli as D0  # noqa: E402
from tools.paper_loop import paper_live_isolation as ISO  # noqa: E402

REPO = Path(__file__).resolve().parent
REF = "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-1"


def future(h=1):
    return (datetime.now(timezone.utc) + timedelta(hours=h)).isoformat()


def policy(**routing):
    p = json.loads(json.dumps(DEFAULT_POLICY))
    p["routing"].update(routing)
    return p


# ─── A. inventory ───────────────────────────────────────────────────────────
ORDER_CALLS = {"placeOrder", "cancelOrder", "reqGlobalCancel", "exerciseOptions", "bracketOrder", "oneCancelsAll", "whatIfOrder"}
ORDER_SITES = {("bot/brokers/ibkr_broker.py", "placeOrder"), ("bot/brokers/ibkr_broker.py", "cancelOrder"),
               ("bot/paper_loop_d2/ibkr_adapter.py", "placeOrder"), ("bot/paper_loop_d2/ibkr_adapter.py", "cancelOrder")}
# file -> can this connection send orders? (readonly=False)
CONNECT_SITES = {"bot/brokers/ibkr_broker.py": True, "bot/gateway_watchdog.py": False, "bot/risk_authority/ibkr_paper_reader.py": False,
                 "bot/risk_authority/ibkr_paper_pnl_reader.py": False, "tools/monitoring/broker_orders_reader.py": False,
                 "tools/paper_loop/m21_1extra_d2_3_scheduler.py": True}


def runtime_files():
    for root in ("bot", "tools", "dashboard", "main.py"):
        p = REPO / root
        yield from ([p] if p.is_file() else sorted(p.rglob("*.py")))


class Inventory(unittest.TestCase):
    def test_every_order_and_connection_site_is_known(self):
        orders, connects = set(), {}
        for f in runtime_files():
            rel = str(f.relative_to(REPO))
            for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
                    continue
                if n.func.attr in ORDER_CALLS:
                    orders.add((rel, n.func.attr))
                kw = {k.arg: k.value for k in n.keywords}
                if n.func.attr in ("connect", "connectAsync") and "clientId" in kw:
                    ro = kw.get("readonly")
                    connects[rel] = connects.get(rel, False) or not (isinstance(ro, ast.Constant) and ro.value is True)
        self.assertEqual(orders, ORDER_SITES)
        self.assertEqual(connects, CONNECT_SITES)

    def test_other_code_names_no_live_port(self):
        known = {"bot/brokers/ibkr_broker.py", "bot/gateway_health.py", "bot/config.py", "tools/paper_loop/paper_live_isolation.py"}
        found = set()
        for f in runtime_files():
            for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if isinstance(n, ast.Constant) and (n.value in (4001, 7496) or n.value in ("4001", "7496")) and not isinstance(n.value, bool):
                    found.add(str(f.relative_to(REPO)))
        self.assertLessEqual(found, known, found - known)


# ─── B. the scanner's LIVE path ─────────────────────────────────────────────
class ScannerLivePath(unittest.TestCase):
    GATES = ("kill_switch_off", "policy", "account", "confirmed", "live_port", "size_cap")

    def attempt(self, on, broker="ibkr_live", accounts=("U0000009",)):
        """Submit with exactly the gates in `on` satisfied; returns (result, connections attempted, orders)."""
        env = {"BROKER": broker, "IBKR_LIVE_ACCOUNT": "U0000009" if "account" in on else "",
               "IBKR_LIVE_CONFIRMED": "yes" if "confirmed" in on else "no", "RISK_MAX_POSITION_PCT": "2.0" if "size_cap" in on else "2.5"}
        if "live_port" in on:
            env["IBKR_LIVE_PORT"] = "4001"
        tried, ib = [], NS(managedAccounts=lambda: list(accounts), isConnected=lambda: True, disconnect=lambda: None,
                                                    placeOrder=lambda *a: tried.append("ORDER"), qualifyContracts=lambda *a: [])

        def connect(broker_self):
            tried.append("connect")
            return ib
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("IBKR_", "BROKER", "RISK_"))}
        with mock.patch.dict(os.environ, dict(clean, **env), clear=True), mock.patch.object(IB.IBKRBroker, "_connect", connect), \
                mock.patch.object(IB, "_gateway_available", lambda *a, **k: tried.append("probe") or True), \
                mock.patch("bot.kill_switch.is_kill_switch_active", lambda: "kill_switch_off" not in on), \
                mock.patch("bot.runtime_policy.get_signal_only_reason", lambda name: (False, "ok") if "policy" in on else (True, "blocked")):
            r = IB.IBKRBroker().submit(OrderIntent(signal_id=1, symbol="AAA", direction="long", route="IBKR", entry_price=10.0, stop_loss=9.0,
                                                   target_price=12.0, valid_count=4, strategy_version=1, position_size=1))
        return r.status, tried

    def test_every_combination_short_of_all_gates_contacts_nothing(self):
        n = 0
        for k in range(len(self.GATES)):
            for on in itertools.combinations(self.GATES, k):
                status, tried = self.attempt(on)
                self.assertEqual(tried, [], (on, status))
                self.assertIn(status, ("kill_switch_active", "signal_only_skipped", "live_safety_blocked"), on)
                n += 1
        self.assertEqual(n, 2 ** len(self.GATES) - 1)

    def test_all_gates_but_another_account_places_nothing(self):
        for accounts in ((), ("DU0000001",)):
            status, tried = self.attempt(self.GATES, accounts=accounts)
            self.assertEqual((status, "ORDER" in tried), ("account_mismatch", False))

    def test_paper_modes_never_use_the_live_port_or_account(self):
        for broker in ("ibkr", "ibkr_paper", "IBKR_PAPER ", "paper", ""):
            with mock.patch.dict(os.environ, {"BROKER": broker, "IBKR_LIVE_ACCOUNT": "U0000009", "IBKR_LIVE_CONFIRMED": "yes", "IBKR_LIVE_PORT": "4001"}):
                self.assertFalse(IB._is_live_mode())
                _h, port, account, _c = IB._get_connection_params()
                self.assertEqual(int(port), 4002)
                self.assertNotEqual(account, "U0000009")
        with mock.patch.dict(os.environ, {"IBKR_PORT": "4001"}):
            self.assertEqual(self.paper_port_refused(), ("paper_port_refused", []))

    def paper_port_refused(self):
        tried = []
        with mock.patch.dict(os.environ, {"BROKER": "ibkr_paper"}), mock.patch.object(IB, "_gateway_available", lambda *a, **k: tried.append("probe")), \
                mock.patch.object(IB.IBKRBroker, "_connect", lambda s: tried.append("connect")), \
                mock.patch("bot.kill_switch.is_kill_switch_active", lambda: False), \
                mock.patch("bot.runtime_policy.get_signal_only_reason", lambda name: (False, "ok")):
            r = IB.IBKRBroker().submit(OrderIntent(signal_id=1, symbol="AAA", direction="long", route="IBKR", entry_price=10.0, stop_loss=9.0,
                                                   target_price=12.0, valid_count=4, strategy_version=1, position_size=1))
        return r.status, tried


# ─── C. the paper loop ──────────────────────────────────────────────────────
class PaperLoopTarget(unittest.TestCase):
    ACCT = AD.EXPECTED_PAPER_ACCOUNT

    def broker(self, params=None, live=lambda: False, managed=None, made=None):
        def factory():
            (made if made is not None else []).append(1)
            return NS(managedAccounts=lambda: managed, disconnect=lambda: None)
        return AD.IbkrLoopBroker(ib_factory=factory, get_params=params or (lambda: ("127.0.0.1", 4002, self.ACCT, 11)), is_live=live,
                                 kill_switch_active=lambda: False, runtime_policy=lambda: (False, "ok"), gateway_available=lambda h, p: True)

    def test_cannot_be_constructed_for_live(self):
        for kw in (dict(live=lambda: True), dict(params=lambda: ("h", 4001, self.ACCT, 1)), dict(params=lambda: ("h", 7496, self.ACCT, 1)),
                   dict(params=lambda: ("h", 4002, "U0000009", 1)), dict(params=lambda: ("h", 4002, "", 1))):
            with self.assertRaises(AD.PaperModeRefused):
                self.broker(**kw)

    def test_a_setting_changed_later_is_refused_before_connecting(self):
        now = {"p": ("127.0.0.1", 4002, self.ACCT, 11), "live": False}
        made = []
        b = self.broker(params=lambda: now["p"], live=lambda: now["live"], managed=[self.ACCT], made=made)
        self.assertIsNone(b._preflight(entry=True))
        for change, why in ((dict(live=True), "live_mode_refused"), (dict(p=("h", 4001, self.ACCT, 1)), "paper_port_refused"),
                            (dict(p=("h", 4002, "U0000009", 1)), "account_changed")):
            was = dict(now)
            now.update(change)
            self.assertEqual(b._preflight(entry=True), why)
            self.assertEqual(b._preflight(entry=False), why)
            now.update(was)
        self.assertEqual(made, [])

    def test_only_a_session_for_the_one_paper_account(self):
        def reads(managed):
            b = self.broker(managed=managed)
            try:
                return b._read(lambda ib: "read", "x")
            except AD.BrokerUnavailable:
                return None
        self.assertEqual(reads([self.ACCT]), "read")
        self.assertEqual(reads([self.ACCT + " "]), "read")
        for managed in (None, [], ["U0000009"], [self.ACCT, "U0000009"], ["U0000009", self.ACCT], [self.ACCT, "DU0000001"], [self.ACCT, self.ACCT]):
            self.assertIsNone(reads(managed), managed)


# ─── D. paper authorisation ─────────────────────────────────────────────────
class PaperAuthorisation(unittest.TestCase):
    def enable(self, p):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        self.addCleanup(c.close)
        save_policy(c, p)
        D0.enable_ibkr_paper(c, duration_hours=6, operator="t", confirm=True)
        return load_policy(c)

    def test_d0_never_enables_live_and_never_widens_the_list(self):
        for routing in ({}, dict(allowed_brokers=["paper", "ibkr_paper"], route_overrides={}), dict(allowed_brokers=["paper"], route_overrides={})):
            p = self.enable(policy(**routing))
            self.assertEqual(is_auto_trading_allowed(p, "ibkr_paper"), (True, "ok"))
            for b in ("ibkr_live", "etoro_real", "etoro_paper"):
                self.assertFalse(is_auto_trading_allowed(p, b)[0], b)
            before = set(policy(**routing)["routing"]["allowed_brokers"])
            self.assertLessEqual(set(p["routing"]["allowed_brokers"]) - before, {"ibkr_paper"})
            v = policy_view_from_allocation_policy(p, env_overrides=False)
            self.assertFalse(v.broker_auto_enabled["ibkr_live"])

    def test_confirming_live_by_environment_alone_authorises_nothing(self):
        p = self.enable(policy())
        with mock.patch.dict(os.environ, {"IBKR_LIVE_CONFIRMED": "yes"}):
            self.assertFalse(policy_view_from_allocation_policy(p, env_overrides=True).broker_auto_enabled["ibkr_live"])


# ─── E. M14 and the broker list ─────────────────────────────────────────────
class EmptyListAllowsNothing(unittest.TestCase):
    def test_every_scope_is_blocked(self):
        for bad in ([], None, "ibkr_paper", {"ibkr_paper": 1}, ["paper"], ["nonsense"], [["ibkr_paper"]], 7):
            p = policy(allowed_brokers=bad)
            v = policy_view_from_allocation_policy(p, env_overrides=False)
            self.assertEqual(v.allowed_brokers, (), bad)
            for scope in ALL_BROKER_SCOPES:
                self.assertFalse(is_broker_allowed(p, scope))                         # the two readers agree
                base = E._baseline_policy(allowed_brokers=v.allowed_brokers)
                d = decide(E._ctx(scope=scope), E._snapshot(), E._req(), policy=base)
                self.assertNotEqual(d.result, "allow")
                self.assertIn("broker_not_allowed", d.reason_codes)
        p = policy()
        del p["routing"]
        self.assertEqual(policy_view_from_allocation_policy(p, env_overrides=False).allowed_brokers, ())

    def test_a_paper_only_list_allows_paper_only(self):
        v = policy_view_from_allocation_policy(policy(allowed_brokers=["paper", "ibkr_paper"]), env_overrides=False)
        self.assertEqual(v.allowed_brokers, ("ibkr_paper",))


class EnvironmentOnlyPolicy(unittest.TestCase):
    """`RiskPolicyView()` and `load_policy_view_from_env()` default to every broker and automatic trading on. They exist for
    tests and scripts without a database. These tests prove that no runtime decision can ever use them."""
    CHAIN = {"decide": {"bot/risk_authority/audit_decisions.py"}, "decide_and_audit": {"bot/risk_authority/preflight.py"},
             "run_risk_preflight": {"bot/paper_loop_d2/risk_gate.py", "tools/etoro_live_write.py"},
             "load_policy_view_from_env": {"bot/risk_authority/engine.py"}, "RiskPolicyView": {"bot/risk_authority/engine.py"}}

    def test_every_use_is_known_and_the_policy_is_always_handed_over(self):
        """By name, in every runtime file: calls, imports and plain mentions (an alias or getattr would be a mention)."""
        calls, mentions = {k: set() for k in self.CHAIN}, {k: set() for k in self.CHAIN}
        for f in runtime_files():
            rel, tree = str(f.relative_to(REPO)), ast.parse(f.read_text(encoding="utf-8"))
            other_decide = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and "risk_authority" not in (n.module or "") for a in n.names} \
                | ({n.name for n in tree.body if isinstance(n, ast.FunctionDef)} if not rel.startswith("bot/risk_authority/") else set())
            for n in ast.walk(tree):
                name = getattr(n, "id", None) or getattr(n, "attr", None) if isinstance(n, (ast.Name, ast.Attribute)) else None
                if name in self.CHAIN and not (name == "decide" and name in other_decide):
                    mentions[name].add(rel)
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        if a.name in self.CHAIN and "risk_authority" in (getattr(n, "module", None) or ""):
                            mentions[a.name].add(rel)
                if isinstance(n, ast.Constant) and n.value in self.CHAIN and n.value != "decide":
                    mentions[n.value].add(rel)
                if isinstance(n, ast.Call) and name is None:
                    fn = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
                    if fn in self.CHAIN and not (fn == "decide" and fn in other_decide):
                        calls[fn].add(rel)
                        if fn in ("decide", "decide_and_audit"):
                            self.assertIn("policy", [k.arg for k in n.keywords], rel)
        self.assertEqual(calls, self.CHAIN)
        package = {"bot/risk_authority/__init__.py", "bot/risk_authority/engine.py", "bot/risk_authority/audit_decisions.py", "bot/risk_authority/preflight.py"}
        for name, files in mentions.items():
            self.assertLessEqual(files, self.CHAIN[name] | package, name)

    def test_the_real_decision_never_reads_it_and_the_environment_cannot_open_live(self):
        """The real preflight on a real database, with every environment switch in favour of LIVE."""
        from bot.flywheel import init_flywheel_tables
        from bot.risk_authority import Authority, run_risk_preflight
        env = {"RISK_GLOBAL_AUTO_ENABLED": "true", "RISK_GLOBAL_KILL_SWITCH": "false", "ETORO_ROUTING_LIVE_ENABLED": "true", "ETORO_LIVE_ENABLED": "true",
               "IBKR_LIVE_CONFIRMED": "yes", "IBKR_LIVE_ACCOUNT": "U0000001", "BROKER": "ibkr_live"}
        never = mock.Mock(side_effect=AssertionError("the environment-only policy was used"))
        stored = {"nothing stored": None, "damaged": "{", "not a policy": "[]", "no broker list": json.dumps({k: v for k, v in policy().items() if k != "routing"}),
                  "paper only": json.dumps(policy(allowed_brokers=["paper", "ibkr_paper"]))}
        for name, value in stored.items():
            for scope in ("ibkr_live", "etoro_real"):
                with self.subTest(stored=name, scope=scope), tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, env), \
                        mock.patch("bot.risk_authority.engine.load_policy_view_from_env", never):
                    c = sqlite3.connect(os.path.join(t, "s.db"))
                    init_flywheel_tables(c)
                    load_policy(c)                                                        # creates the table
                    if value is not None:
                        c.execute("INSERT OR REPLACE INTO portfolio_risk_state (key, value, updated_at) VALUES (?,?,'x')", (POLICY_KEY, value))
                    r = run_risk_preflight(c, broker_scope=scope, request=E._req(), current_authority=Authority.AUTO_ALLOWED, audit_source="auto", quote_age_sec=1.0, spread_bps=1.0)
                    c.close()
                    self.assertFalse(r.allowed)
        never.assert_not_called()


# ─── F. the tool ────────────────────────────────────────────────────────────
class IsolationTool(unittest.TestCase):
    HEALTH = {"mode": "paper", "expected_port": 4002}

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.app = Path(t.name)
        (self.app / "data").mkdir()
        self.db = self.app / "data/signals.db"
        self.env("BROKER=ibkr_paper\nALPACA_SECRET=hunter2\n")
        self.store(policy())

    def env(self, t):
        (self.app / ".env").write_text(t)

    def store(self, p):
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE IF NOT EXISTS portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
            c.execute("INSERT OR REPLACE INTO portfolio_risk_state VALUES (?,?,'x')", (POLICY_KEY, p if isinstance(p, str) else json.dumps(p)))

    def go(self, *a, ports=(22, 8080), health=None, env=None):
        o = io.StringIO()
        with redirect_stdout(o):
            rc = ISO.main(list(a), app=self.app, ports=ports if callable(ports) else lambda: set(ports),
                          health=health or (lambda: self.HEALTH), process_env=env if env is not None else {"C02_APPROVAL_REF": REF})
        self.assertNotIn("hunter2", o.getvalue())
        return rc, o.getvalue()

    def restrict(self):
        rc, out = self.go("restrict-routing")
        self.assertEqual(rc, 0, out)

    def test_the_present_policy_is_not_isolated_and_the_restriction_fixes_it(self):
        rc, out = self.go("check")
        self.assertEqual(rc, 1)
        self.assertEqual([l[11:] for l in out.splitlines() if "NOT MET" in l], ["only paper brokers are allowed", "no route leads elsewhere"])
        before = ISO.stored_policy(str(self.db))
        r = before["routing"]
        record = ["changed values in the complete stored policy: %d" % (1 + len(r["route_overrides"])),
                  '  routing.allowed_brokers: %s -> ["paper", "ibkr_paper"]' % json.dumps(r["allowed_brokers"])] + \
                 ['  routing.route_overrides.%s: "%s" -> (absent)' % kv for kv in sorted(r["route_overrides"].items())]
        raw = self.db.read_bytes()
        rc, out = self.go("preview-routing", env={})
        self.assertEqual((rc, out.splitlines()[:-1], self.db.read_bytes() == raw), (0, record, True), out)
        rc, out = self.go("restrict-routing")
        self.assertEqual((rc, out.splitlines()[:-1]), (0, record), out)
        after = ISO.stored_policy(str(self.db))
        self.assertEqual(after.pop("routing"), {"allowed_brokers": ["paper", "ibkr_paper"], "default_broker": "paper", "route_overrides": {}, "etoro_live_enabled": False})
        self.assertEqual({k: v for k, v in before.items() if k != "routing"}, after)
        rc, out = self.go("check")
        self.assertEqual(rc, 0, out)
        saved = list((self.app / "data").glob("broker_policy_before_*.json"))
        self.assertEqual((len(saved), stat.S_IMODE(saved[0].stat().st_mode), json.loads(saved[0].read_text())), (1, 0o600, before))
        rc, out = self.go("restore-routing", str(saved[0]))
        self.assertEqual((rc, "switched off (A50-13)" in out), (2, True), out)                     # it could bring a live route back
        self.assertEqual(ISO.stored_policy(str(self.db))["routing"]["allowed_brokers"], ["paper", "ibkr_paper"])

    def test_the_restriction_survives_the_daily_authorisation(self):
        self.restrict()
        with sqlite3.connect(self.db) as c:
            c.row_factory = sqlite3.Row
            D0.enable_ibkr_paper(c, duration_hours=6, operator="t", confirm=True)
        self.assertEqual(self.go("check")[0], 0)

    def test_each_single_fault_is_found(self):
        self.restrict()
        good = ISO.stored_policy(str(self.db))
        for line, name in (("BROKER=ibkr_live", "BROKER"), ("BROKER='IBKR_LIVE'", "BROKER"), ("BROKER=etoro_real", "BROKER"), ("BROKER=typo", "BROKER"),
                           ("export IBKR_LIVE_CONFIRMED=\"yes\"", "IBKR_LIVE_CONFIRMED"), ("IBKR_LIVE_CONFIRMED=yes # note", "IBKR_LIVE_CONFIRMED"),
                           ("IBKR_LIVE_ACCOUNT=U0000009", "IBKR_LIVE_ACCOUNT"), ("IBKR_PORT=4001", "IBKR_PORT"), ("ETORO_LIVE_ENABLED=true", "ETORO_LIVE_ENABLED"),
                           ("ETORO_ROUTING_LIVE_ENABLED=1", "ETORO_ROUTING_LIVE_ENABLED"), ("BROKER=ibkr_live\nBROKER=paper", "BROKER"),
                           ("BROKER=paper\nBROKER=ibkr_live", "BROKER")):
            self.env(line + "\n")
            rc, out = self.go("check")
            self.assertEqual([l[11:] for l in out.splitlines() if "NOT MET" in l], [name + " keeps LIVE off"], line)
            self.assertNotIn("U0000009", out)
        self.env("BROKER=IBKR_Paper\nIBKR_PORT=4002  # paper\nIBKR_LIVE_CONFIRMED=No\nETORO_LIVE_ENABLED='False'\n")
        self.assertEqual(self.go("check")[0], 0)                                                  # harmless spellings are not faults
        self.env("BROKER=paper\n")
        self.assertEqual(self.go("check", env={"IBKR_LIVE_CONFIRMED": "yes"})[0], 1)              # the process's own environment counts
        def changed(*path, value):
            p = json.loads(json.dumps(good))
            d = p
            for k in path[:-1]:
                d = d.setdefault(k, {})
            d[path[-1]] = value
            return p
        for p in (changed("routing", "allowed_brokers", value=["paper", "ibkr_paper", "ibkr_live"]), changed("routing", "allowed_brokers", value=[]),
                  changed("routing", "allowed_brokers", value=None), changed("routing", "allowed_brokers", value=["paper", 1]),
                  changed("routing", "route_overrides", value={"IBKR": "ibkr_live"}), changed("routing", "route_overrides", value=None),
                  changed("routing", "default_broker", value="ibkr_live"), changed("routing", "etoro_live_enabled", value=True),
                  changed("routing", "etoro_live_enabled", value=None), changed("ibkr_live", "auto_trading_enabled", value=True),
                  changed("ibkr_live", "auto_trading_enabled", value="no"), changed("ibkr", "auto_trading_enabled", value=True),
                  changed("etoro", "auto_trading_enabled", value=True), changed("routing", value=[]), "null", "not json", "[]"):
            self.store(p)
            self.assertEqual(self.go("check")[0], 1, p)
        self.store(good)
        for kw in (dict(ports=(4001,)), dict(ports=(7496, 22)), dict(ports=lambda: 1 / 0), dict(health=lambda: {"mode": "live", "expected_port": 4002}),
                   dict(health=lambda: {"mode": "paper", "expected_port": 4001}), dict(health=lambda: None), dict(health=lambda: 1 / 0)):
            self.assertEqual(self.go("check", **kw)[0], 1, kw)
        self.assertEqual(self.go("check")[0], 0)
        (self.app / ".env").unlink()
        rc, out = self.go("check")
        self.assertEqual((rc, out.count("NOT MET")), (1, 1 + len(ISO.ENV_RULES)), out)            # an unreadable file proves nothing
        self.env("BROKER=paper\n")
        self.db.unlink()
        self.assertEqual(self.go("check")[0], 1)
        self.assertFalse(self.db.exists())

    def test_check_changes_nothing(self):
        before = {p: p.read_bytes() for p in self.app.rglob("*") if p.is_file()}
        self.go("check")
        self.assertEqual(before, {p: p.read_bytes() for p in self.app.rglob("*") if p.is_file()})

    def test_changes_need_approval_and_a_valid_policy(self):
        before = self.db.read_bytes()
        for e in ({}, {"C02_APPROVAL_REF": "yes"}, {"C02_APPROVAL_REF": REF + " x"}):
            self.assertEqual(self.go("restrict-routing", env=e)[0], 2)
        self.assertEqual(self.go("restore-routing", "/nonexistent")[0], 2)
        self.assertEqual(self.db.read_bytes(), before)
        for bad in ("null", "not json", json.dumps({"routing": {}})):
            self.store(bad)
            before = ISO.sqlite3.connect(self.db).execute("SELECT value FROM portfolio_risk_state").fetchall()
            self.assertEqual(self.go("restrict-routing")[0], 2)
            self.assertEqual(ISO.sqlite3.connect(self.db).execute("SELECT value FROM portfolio_risk_state").fetchall(), before)

    def test_the_record_names_every_difference(self):
        a = {"x": 1, "r": {"l": [1], "gone": None, "same": {}}, "t": True}
        b = {"x": 1.0, "r": {"l": [1, 2], "same": {}, "new": 0}, "t": 1}
        self.assertEqual(ISO.differences(a, b), ["r.gone: null -> (absent)", "r.l: [1] -> [1, 2]", "r.new: (absent) -> 0", "t: true -> 1", "x: 1 -> 1.0"])
        self.assertEqual(ISO.differences(a, json.loads(json.dumps(a))), [])
        self.db.unlink()
        self.assertEqual(self.go("preview-routing", env={})[0], 2)
        self.assertFalse(self.db.exists())

    def test_ports_are_read_from_the_system(self):
        f = self.app / "tcp"
        f.write_text("  sl  local_address rem_address   st\n   0: 0100007F:0FA1 00000000:0000 0A x\n   1: 0100007F:1D48 00000000:0000 01 x\n")
        self.assertEqual(ISO.listening_ports((str(f),)), {4001})                      # 7496 (1D48) is only a client connection here


if __name__ == "__main__":
    unittest.main()

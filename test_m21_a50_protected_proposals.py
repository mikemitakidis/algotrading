"""test_m21_a50_protected_proposals.py: findings A50-1 (in M14 itself) and A50-5 to A50-9 (dashboard), 31 December 2026.

**This test changes no production file.** Both are protected and need the operator's approval. Every case is shown twice: ``Today`` on the
file before the change, ``Proposed`` on the file with all four proposed patches together. Both contents are recorded in
``_protected_transition.py``, so the test says the same before and after the change is approved and made.

EVIDENCE CLASS: OFFLINE. No broker, no network; every .env is one of the test's own.
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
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

import _protected_transition as T  # noqa: E402
from bot.broker_allocation import DEFAULT_POLICY, load_policy, save_policy  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.snapshot import RiskSnapshot, ScopeView, _build_global_view  # noqa: E402

REPO = Path(__file__).resolve().parent
FILES = {"engine": "bot/risk_authority/engine.py", "dashboard": "dashboard/app.py"}
SCOPES = ("ibkr_live", "ibkr_paper", "etoro_real", "etoro_paper")
HOSTILE = "<img src=x onerror=alert(1)>"


def load(case, which, patched):
    """The module from a copy of its file, beside the real one and without replacing it."""
    root = Path(tempfile.mkdtemp())
    case.addClassCleanup(shutil.rmtree, root, True)
    rel = FILES[which]
    (root / rel).parent.mkdir(parents=True)
    (root / "data").mkdir()
    (root / rel).write_bytes(T.content(rel, patched))                            # "proposed" is the file with all four patches together
    name = "_a50_%s_%s" % (which, "proposed" if patched else "today")
    spec = importlib.util.spec_from_file_location(name, root / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m                                                        # dataclasses look their module up
    case.addClassCleanup(sys.modules.pop, name, None)
    path = list(sys.path)
    try:
        import dashboard.auth  # noqa: F401  the package of the repository, before the copy asks for it
        with mock.patch.dict(os.environ, {"DASHBOARD_SECRET_KEY": "x" * 32, "DASHBOARD_PASSWORD_HASH": "", "DASHBOARD_PASSWORD": "test-only"}):
            spec.loader.exec_module(m)
    finally:
        sys.path[:] = path
    return m, root


# ─── A50-1 in M14 ───────────────────────────────────────────────────────────
class _Engine:
    patched = None

    @classmethod
    def setUpClass(cls):
        cls.E, _ = load(cls, "engine", cls.patched)

    def ask(self, change=None, scope="ibkr_paper", amount=100.0, **state):
        now = datetime.now(timezone.utc)
        t, until = now.isoformat(), (now + timedelta(hours=1)).isoformat()
        p = copy.deepcopy(DEFAULT_POLICY)
        for b in ("global", "ibkr_paper"):
            p[b].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
        p["etoro"]["auto_trading_enabled"] = True
        p["routing"]["allowed_brokers"] = ["ibkr_paper", "etoro_paper"]
        for k, v in (change or {}).items():
            block, key = k.split(".")
            p[block][key] = v

        def view(s):
            d = dict(scope=s, realised_pnl_usd=0.0, realised_daily_loss=0.0, daily_pnl_available=True, daily_loss_block_active=False, pnl_status="fresh", pnl_fresh_reads_count=1, open_positions=0,
                     capital_deployed=0.0, peak_equity=None, drawdown_from_peak=0.0, exposure_status="exposure_fresh", exposure_fresh_reads_count=1, exposure_batch_id="b", last_ingested_at=t,
                     pnl_fetched_at_utc=t, exposure_fetched_at_utc=t)
            known = {"drawdown_status": "known", "equity_as_of_utc": t}           # for the gates of m14_drawdown.patch.txt: the account's value is known
            there = set(ScopeView.__dataclass_fields__)                           # as long as the repository has not got that patch, its view lacks the two fields
            View = type("View", (ScopeView,), {k: v for k, v in known.items() if k not in there})
            return View(**dict(d, **{k: v for k, v in known.items() if k in there}, **(state if s == scope else {})))
        scopes = {s: view(s) for s in SCOPES}
        E = self.E
        r = E.decide(E.RiskContext(scope, "trade_open", Authority.AUTO_ALLOWED), RiskSnapshot(t, t[:10], scopes, _build_global_view(scopes), raw_evidence={"approved_limits": self.SIGNED}), E.TradeRequest("AAPL", amount, "long"),
                     policy=E.policy_view_from_allocation_policy(p))
        return r.result, tuple(r.reason_codes)

    # What the operator has signed, for the gate of m14_drawdown.patch.txt: higher than everything asked here, so that each test still asks its own question
    SIGNED = {"ibkr.max_auto_trading_capital": 1e9, "ibkr.max_single_trade_amount": 1e9, "ibkr.max_daily_loss": 1e9, "ibkr.max_open_positions": 1e9, "global.max_auto_trading_capital": 1e9}
    SET = {"ibkr.max_auto_trading_capital": 1500.0, "ibkr.max_single_trade_amount": 1500.0, "ibkr.max_daily_loss": 100.0, "ibkr.max_open_positions": 1, "global.max_auto_trading_capital": 5000.0}


class EngineToday(_Engine, unittest.TestCase):
    patched = False

    def test_a_limit_of_zero_is_no_limit(self):
        self.assertEqual(self.ask(open_positions=9, capital_deployed=40000.0, realised_daily_loss=2900.0), ("allow", ()))

    def test_what_still_holds_are_fixed_numbers_the_operator_never_chose(self):
        for state, why in ((dict(open_positions=10), "global_open_positions_exceeded"), (dict(capital_deployed=49950.0), "combined_exposure_cap_exceeded"), (dict(realised_daily_loss=3000.5), "global_daily_loss_exceeded")):
            self.assertEqual(self.ask(**state), ("block", (why,)))
        self.assertEqual(self.ask(amount=1000.5), ("block", ("single_trade_cap_exceeded",)))


class EngineProposed(_Engine, unittest.TestCase):
    patched = True

    LIVE = {"ibkr_live.auto_trading_enabled": True, "ibkr.auto_trading_enabled": True, "routing.allowed_brokers": ["ibkr_paper", "ibkr_live", "etoro_paper", "etoro_real"], "routing.etoro_live_enabled": True}

    def test_without_every_limit_there_is_no_new_trade_paper_or_live(self):
        """R56-2: also the daily loss of 0 while the loss is still 0, and an IBKR limit of 0 beside an eToro limit that is set."""
        self.assertEqual(self.ask(), ("block", ("limit_not_set",)))
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        both = dict(self.SET, **{k.replace("ibkr.", "etoro."): v for k, v in self.SET.items()}, **self.LIVE, **{"ibkr_live.auto_trading_enabled_until_utc": until})
        with mock.patch.dict(os.environ, {"IBKR_LIVE_CONFIRMED": "yes", "ETORO_LIVE_ENABLED": "true"}):
            for scope in SCOPES:
                self.assertEqual(self.ask(both, scope=scope), ("allow", ()), scope)
                own = scope.split("_")[0]
                for key in ("max_auto_trading_capital", "max_single_trade_amount", "max_daily_loss", "max_open_positions"):
                    for bad in (0, 0.0, None, "1500", True, float("nan"), float("inf"), -5.0, [1500]):
                        self.assertEqual(self.ask(dict(both, **{own + "." + key: bad}), scope=scope), ("block", ("limit_not_set",)), (scope, key, bad))
                self.assertEqual(self.ask(dict(both, **{"global.max_auto_trading_capital": 0}), scope=scope), ("block", ("limit_not_set",)))
                other = {"ibkr": "etoro", "etoro": "ibkr"}[own]                    # the other broker's limits do not matter
                self.assertEqual(self.ask(dict(both, **{other + ".max_daily_loss": 0}), scope=scope), ("allow", ()), scope)

    def test_a_missing_block_is_no_limit_either(self):
        E, p = self.E, copy.deepcopy(DEFAULT_POLICY)
        for broken in (None, [], "x"):
            v = E.policy_view_from_allocation_policy(dict(p, ibkr=broken))
            self.assertEqual(len(v.limits_missing["ibkr_paper"]), 5)
            self.assertEqual(v.limits_missing["ibkr_paper"], v.limits_missing["ibkr_live"])

    def test_closing_is_never_blocked_by_a_missing_limit(self):
        E = self.E
        v = E.policy_view_from_allocation_policy(copy.deepcopy(DEFAULT_POLICY))
        for action, want in (("trade_close", None), ("query_authority", None), ("trade_open", "limit_not_set")):
            self.assertEqual(E._gate_limits_set(E.RiskContext("ibkr_paper", action, Authority.AUTO_ALLOWED), None, None, v), want)
        self.assertIn("limit_not_set", E.RECOVERY_PATHS)
        names = [n for n, _ in E._GATES]
        self.assertEqual(names[names.index("limits_set"):][:3], ["limits_set", "limits_approved", "amount_valid"])

    def test_nothing_signed_is_no_new_trade(self):
        with mock.patch.object(type(self), "SIGNED", {}):
            self.assertEqual(self.ask(self.SET), ("block", ("limits_not_approved",)))
        with mock.patch.object(type(self), "SIGNED", dict(self.SIGNED, **{"ibkr.max_daily_loss": 99.99})):
            self.assertEqual(self.ask(self.SET), ("block", ("limits_not_approved",)))

    def test_limits_that_are_set_mean_what_they_meant(self):
        for state, want in ((dict(capital_deployed=1400.0), "allow"), (dict(capital_deployed=1400.5), "block"), (dict(realised_daily_loss=99.99), "allow"), (dict(realised_daily_loss=100.0), "block"), (dict(realised_daily_loss=100.5), "block"), (dict(open_positions=1), "block")):
            self.assertEqual(self.ask(self.SET, **state)[0], want, state)


# ─── A50-5 to A50-9, dashboard ──────────────────────────────────────────────
class _Dashboard:
    patched = None

    @classmethod
    def setUpClass(cls):
        cls.D, cls.root = load(cls, "dashboard", cls.patched)

    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        self.env = self.root / ".env"
        self.start = "# mine\nDATA_PROVIDER=yfinance\nTELEGRAM_ENABLED=false\n"
        self.env.write_text(self.start)
        p = mock.patch.object(self.D, "_bot_after_settings_change", lambda: (200, {"ok": True}))
        p.start()
        self.addCleanup(p.stop)

    def post(self, path, body):
        """Through the real route with a signed-in session and its token."""
        c = self.D.app.test_client()
        with c.session_transaction() as s:
            now = datetime.now(timezone.utc)
            s.update(authed=True, csrf_token="t", login_at=now.isoformat(), last_seen=now.isoformat(), issued_at=now.timestamp())
        with mock.patch.object(self.D, "_m153a_enforce_timeout", lambda *a, **k: True):
            r = c.post(path, json=body, headers={"X-CSRF-Token": "t"})
        return r.status_code, r.get_json(silent=True) or {}

    # What the page's own _baReadForm() returns (checked in test_the_form_is_the_one_of_the_page).
    FORM = {"version": 1, "global": {"auto_trading_enabled": False, "max_auto_trading_capital": 5000, "kill_switch": True},
            "ibkr": {"auto_trading_enabled": False, "max_auto_trading_capital": 1500, "max_single_trade_amount": 1500, "max_daily_loss": 100, "max_open_positions": 1, "kill_switch": False},
            "etoro": {"auto_trading_enabled": False, "max_auto_trading_capital": 0, "max_single_trade_amount": 0, "max_daily_loss": 0, "max_open_positions": 0, "kill_switch": False},
            "routing": {"default_broker": "paper", "route_overrides": {"IBKR": "ibkr_live", "ETORO": "etoro_paper"}, "allowed_brokers": ["paper", "ibkr_paper", "ibkr_live", "etoro_paper"], "etoro_live_enabled": False}}

    def stored_db(self, stored=None):
        db = self.root / "data" / "signals.db"
        db.unlink(missing_ok=True)
        c = sqlite3.connect(db)
        self.addCleanup(c.close)
        if stored:
            save_policy(c, stored)
        p = mock.patch.object(self.D, "DB_PATH", db)
        p.start()
        self.addCleanup(p.stop)
        return c

    def loaded(self):
        """What the page gets when it is opened: the policy, and the name of exactly this stored text."""
        c = self.D.app.test_client()
        with c.session_transaction() as s:
            now = datetime.now(timezone.utc)
            s.update(authed=True, login_at=now.isoformat(), last_seen=now.isoformat(), issued_at=now.timestamp())
        with mock.patch.object(self.D, "_m153a_enforce_timeout", lambda *a, **k: True):
            return c.get("/api/broker-allocation").get_json()

    def save_form(self, stored=None):
        c = self.stored_db(stored)
        form = copy.deepcopy(self.FORM)
        if "based_on" in self.loaded():
            form["based_on"] = self.loaded()["based_on"]
        return self.post("/api/broker-allocation", form), load_policy(c)

    def page(self, answer, action):
        """act() of the page with a given answer of the server. The text the operator reads after five seconds."""
        H = self.D.HTML
        a = H.index("function act(a){")
        js = """
var els = {}; var document = {getElementById: function(id){ return els[id] = els[id] || {style:{}, textContent:'', disabled:false}; }};
var shown = []; function loadStatus(){} var setTimeout = function(f, ms){ if(ms < 9000 && ms !== 3000) f(); };
function fetch(){ return Promise.resolve({ok: %s, status: %d, json: function(){ return %s; }}); }
%s
act('%s'); setImmediate(function(){ setImmediate(function(){ console.log(JSON.stringify([els.actFeedback.textContent, els.btnStop.disabled])); }); });
""" % ("true" if answer[0] == 200 else "false", answer[0], "Promise.reject(new Error('no json'))" if answer[1] is None else "Promise.resolve(%s)" % json.dumps(answer[1]), H[a:H.index("// ─── signals ───", a)], action)
        r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    TOKEN = "123456789:" + "Ab-_9" * 7


class DashboardToday(_Dashboard, unittest.TestCase):
    patched = False

    def test_a_line_break_in_the_token_sets_any_setting(self):
        code, _ = self.post("/api/telegram/save", dict(enabled=False, token="abc\nIBKR_LIVE_CONFIRMED=yes"))
        self.assertEqual(code, 200)
        self.assertIn("IBKR_LIVE_CONFIRMED=yes", self.env.read_text().splitlines())

    def test_the_new_password_is_stored_readable_and_does_not_work(self):
        from dashboard.auth.passwords import hash_password, verify_password
        os.environ["DASHBOARD_PASSWORD_HASH"] = hash_password("old password")
        self.assertEqual(self.post("/api/settings/password", dict(password="new password")), (200, {"ok": True}))
        self.assertIn("DASHBOARD_PASSWORD=new password", self.env.read_text())
        self.assertEqual((verify_password("new password")[0], verify_password("old password")[0]), (False, True))

    def test_the_page_can_store_neither_limits_nor_kill_switches(self):
        (code, answer), stored = self.save_form()
        self.assertEqual(code, 400)
        self.assertEqual({e["path"] for e in answer["errors"]}, {"$", "global"})
        self.assertEqual((stored["global"]["kill_switch"], stored["ibkr"]["max_daily_loss"]), (False, 0.0))

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_the_form_is_the_one_of_the_page(self):
        H = self.D.HTML
        a = H.index("function _baReadForm(){")
        f = self.FORM
        v = dict(ba_g_cap=f["global"]["max_auto_trading_capital"], ba_r_default="paper", ba_r_ov_IBKR="ibkr_live", ba_r_ov_ETORO="etoro_paper")
        for x, b in (("i", "ibkr"), ("e", "etoro")):
            v.update({"ba_%s_cap" % x: f[b]["max_auto_trading_capital"], "ba_%s_single" % x: f[b]["max_single_trade_amount"], "ba_%s_loss" % x: f[b]["max_daily_loss"], "ba_%s_pos" % x: f[b]["max_open_positions"]})
        js = """var v=%s; var document={getElementById:function(i){return {value:i in v?String(v[i]):'',checked:i==='ba_g_kill'};},querySelectorAll:function(){return %s.map(function(b){return {checked:true,getAttribute:function(){return b;}};});}};
%s
console.log(JSON.stringify(_baReadForm()));""" % (json.dumps(v), json.dumps(f["routing"]["allowed_brokers"]), H[a:H.index("function saveBrokerAllocation(){", a)])
        r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(r.stdout), f, r.stderr)

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_a_refused_stop_is_shown_as_done(self):
        self.assertEqual(self.page((500, {"ok": False, "error": "systemctl stop failed"}), "stop")[0], "Done.")

    def test_a_headline_is_put_into_the_page_as_code(self):
        self.assertIn("return '<li>'+h+'</li>';", self.D.HTML)


class DashboardProposed(_Dashboard, unittest.TestCase):
    patched = True

    def test_good_settings_are_saved_and_nothing_else_changes(self):
        for chat in ("123456", "-1001234567890", "@my_channel"):
            self.env.write_text(self.start)
            self.assertEqual(self.post("/api/telegram/save", dict(enabled=True, token=" %s " % self.TOKEN, chat_id=chat, cooldown=600)), (200, {"ok": True}))
            self.assertEqual(self.env.read_text().splitlines(), ["# mine", "DATA_PROVIDER=yfinance", "TELEGRAM_ENABLED=true", "TELEGRAM_COOLDOWN_SECS=600", "TELEGRAM_BOT_TOKEN=" + self.TOKEN, "TELEGRAM_CHAT_ID=" + chat])
        self.assertEqual(self.post("/api/telegram/save", dict(enabled=False))[0], 200)       # token and chat stay when left empty
        self.assertIn("TELEGRAM_BOT_TOKEN=" + self.TOKEN, self.env.read_text())

    def test_nothing_that_could_reach_another_setting_is_written(self):
        breaks = ["\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029", "\x00"]        # each of them ends a line for some reader
        bad = [dict(token=self.TOKEN + b + "IBKR_LIVE_CONFIRMED=yes") for b in breaks] + [dict(chat_id="1" + b + "X=1") for b in breaks]
        bad += [dict(token=x) for x in ("abc", "'" + self.TOKEN, '"' + self.TOKEN, self.TOKEN + "#", "${DASHBOARD_SECRET_KEY}", self.TOKEN + " x", self.TOKEN + "=", "\u0661" * 9 + ":" + "a" * 35, ["a"], {"a": 1})]
        bad += [dict(chat_id=x) for x in ("${HOME}", "'1", "1 2", "@a", "--1", "1.5", "\u0661\u0662")]
        bad += [dict(cooldown=x) for x in (-1, 1.5, "1\nX=1", "", None, 10 ** 7, [1], True)]
        for body in bad:
            code, r = self.post("/api/telegram/save", dict(enabled=False, **body))
            self.assertEqual((code, r.get("ok")), (400, False), body)
            self.assertEqual(self.env.read_text(), self.start, body)
            for v in body.values():
                self.assertNotIn(str(v) if len(str(v)) > 5 else "\x00", r["error"])          # the answer does not repeat a secret

    def test_only_the_four_telegram_settings_can_be_written(self):
        for k in ("IBKR_LIVE_CONFIRMED", "DASHBOARD_PASSWORD", "DASHBOARD_PASSWORD_HASH", "DASHBOARD_TOTP_SECRET", "ETORO_LIVE_ENABLED", "TELEGRAM_BOT_TOKEN ", "telegram_enabled", ""):
            with self.assertRaises(ValueError):
                self.D._write_env({"TELEGRAM_ENABLED": "true", k: "yes"})
        self.assertEqual(self.env.read_text(), self.start)
        src = (self.root / FILES["dashboard"]).read_text()
        self.assertEqual(len(re.findall(r"(?<!def )_write_env\(", src)), 1)                  # one caller

    def test_the_password_button_is_gone_and_the_route_changes_nothing(self):
        from dashboard.auth.passwords import hash_password, verify_password
        os.environ["DASHBOARD_PASSWORD_HASH"] = hash_password("old password")
        code, r = self.post("/api/settings/password", dict(password="new password"))
        self.assertEqual((code, r["ok"]), (409, False))
        self.assertIn("set_dashboard_password.py", r["error"])
        self.assertEqual(self.env.read_text(), self.start)
        self.assertEqual((verify_password("new password")[0], verify_password("old password")[0]), (False, True))
        for gone in ("savePw", "newPw", "pwSaveMsg", "/api/settings/password"):
            self.assertNotIn(gone, self.D.HTML)
        self.assertEqual(self.D.app.test_client().post("/api/settings/password", json={}).status_code, 401)

    def test_the_page_stores_limits_and_kill_switches_and_leaves_the_authorisation_alone(self):
        (code, _), stored = self.save_form()
        self.assertEqual(code, 200)
        self.assertEqual((stored["global"]["kill_switch"], stored["ibkr"]["max_daily_loss"]), (True, 100))
        self.assertEqual((stored["ibkr_paper"], stored["ibkr_live"]), (DEFAULT_POLICY["ibkr_paper"], DEFAULT_POLICY["ibkr_live"]))
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        old = copy.deepcopy(DEFAULT_POLICY)
        old["global"].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
        old["ibkr_paper"].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
        old["ibkr_live"]["kill_switch"] = True
        (code, _), stored = self.save_form(old)
        self.assertEqual(code, 200)
        self.assertEqual((stored["ibkr_paper"], stored["ibkr_live"], stored["global"]["auto_trading_enabled_until_utc"]), (old["ibkr_paper"], old["ibkr_live"], until))
        self.assertIs(stored["global"]["auto_trading_enabled"], False)                       # the page's own box counts, and it was off

    # R56-4
    def raw(self, c):
        return c.execute("SELECT value FROM portfolio_risk_state WHERE key='broker_allocation_policy'").fetchone()

    def codes(self, answer):
        return answer[0], [e["code"] for e in answer[1].get("errors", [])]

    def test_a_damaged_policy_is_never_replaced(self):
        """load_policy() answers with the defaults then: every page looks normal, and a save would erase the evidence and the lanes."""
        for broken in ("{not json", "[1]", "null", "5", '"x"', None):
            c = self.stored_db(DEFAULT_POLICY)
            c.execute("UPDATE portfolio_risk_state SET value=?", (broken,))
            c.commit()
            mark = self.loaded()["based_on"]
            for form in (dict(self.FORM, based_on=mark), dict(self.FORM), dict(self.FORM, based_on="none")):
                self.assertEqual(self.codes(self.post("/api/broker-allocation", form)), (409, ["stored_policy_damaged"]), broken)
                self.assertEqual(self.raw(c), (broken,))

    def test_an_older_page_does_not_undo_a_newer_change(self):
        c = self.stored_db(DEFAULT_POLICY)
        old_page = self.loaded()["based_on"]
        newer = copy.deepcopy(DEFAULT_POLICY)
        newer["ibkr"].update(max_daily_loss=50.0)
        newer["ibkr_paper"]["kill_switch"] = True
        save_policy(c, newer)                                                                  # another page, or the D0 tool
        calm = copy.deepcopy(self.FORM)
        calm["global"]["kill_switch"] = False
        for based in (old_page, None, "", 5, ["x"]):
            self.assertEqual(self.codes(self.post("/api/broker-allocation", dict(calm, based_on=based))), (409, ["changed_meanwhile"]))
            self.assertEqual(load_policy(c), newer)
        self.assertEqual(self.post("/api/broker-allocation", dict(calm, based_on=self.loaded()["based_on"]))[0], 200)
        self.assertEqual((load_policy(c)["ibkr_paper"], load_policy(c)["ibkr"]["max_daily_loss"]), (newer["ibkr_paper"], 100))

    def test_an_emergency_stop_works_from_an_old_page_too(self):
        newer = copy.deepcopy(DEFAULT_POLICY)
        newer["ibkr"].update(max_daily_loss=50.0, kill_switch=True)
        c = self.stored_db(newer)
        code, body = self.post("/api/broker-allocation", dict(self.FORM, based_on="old"))       # FORM: global kill ON, ibkr kill OFF, other limits
        self.assertEqual(code, 409)
        self.assertIn("Kill switch ACTIVATED: global", body["errors"][0]["msg"])
        want = copy.deepcopy(newer)
        want["global"]["kill_switch"] = True
        self.assertEqual(load_policy(c), want)                                                 # switched on; nothing off, nothing else

    def test_lanes_and_the_end_of_the_authorisation_cannot_be_sent(self):
        c = self.stored_db(DEFAULT_POLICY)
        mark = self.loaded()["based_on"]
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        for lane in ("ibkr_paper", "ibkr_live"):
            on = dict(DEFAULT_POLICY[lane], auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
            for v in (on, dict(DEFAULT_POLICY[lane], kill_switch=True), None, {}, 1):
                self.assertEqual(self.codes(self.post("/api/broker-allocation", dict(self.FORM, based_on=mark, **{lane: v}))), (400, ["lane_read_only"]), v)
        self.assertEqual(self.codes(self.post("/api/broker-allocation", dict(self.FORM, based_on=mark, **{"global": dict(self.FORM["global"], auto_trading_enabled_until_utc=until)}))), (400, ["until_read_only"]))
        self.assertEqual(load_policy(c), DEFAULT_POLICY)
        same = dict(self.FORM, based_on=mark, ibkr_paper=DEFAULT_POLICY["ibkr_paper"])
        self.assertEqual(self.post("/api/broker-allocation", same)[0], 200)                    # the stored value itself may be sent

    def test_two_saves_at_the_same_moment(self):
        """Both pages were loaded from the same policy. Exactly one save counts; the other one is told."""
        import threading
        for _ in range(5):
            c = self.stored_db(DEFAULT_POLICY)
            mark, start, got = self.loaded()["based_on"], threading.Barrier(2), []

            def save(loss):
                form = copy.deepcopy(self.FORM)
                form["global"]["kill_switch"] = False
                form["ibkr"]["max_daily_loss"] = loss
                start.wait()
                got.append((self.post("/api/broker-allocation", dict(form, based_on=mark))[0], loss))
            ts = [threading.Thread(target=save, args=(x,)) for x in (10, 20)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(sorted(x for x, _ in got), [200, 409])
            self.assertEqual(load_policy(c)["ibkr"]["max_daily_loss"], dict(got)[200])

    def test_an_error_leaves_the_policy_and_the_database_free(self):
        c = self.stored_db(DEFAULT_POLICY)
        mark = self.loaded()["based_on"]
        bad = dict(self.FORM, based_on=mark, surprise=1)
        self.assertEqual(self.post("/api/broker-allocation", bad)[0], 400)
        c.execute("PRAGMA busy_timeout=100")
        c.execute("BEGIN IMMEDIATE")                                                           # nothing holds a lock
        c.rollback()
        c.execute("CREATE TRIGGER no BEFORE INSERT ON portfolio_risk_state BEGIN SELECT RAISE(ABORT, 'disk'); END")
        c.commit()
        self.assertEqual(self.post("/api/broker-allocation", dict(self.FORM, based_on=mark))[0], 500)
        self.assertEqual(load_policy(c), DEFAULT_POLICY)

    def test_the_page_sends_back_what_it_was_loaded_from(self):
        H = self.D.HTML
        self.assertIn("_baBasedOn = o.body.based_on;", H)
        self.assertIn("payload.based_on = _baBasedOn;", H)

    def test_a_bad_form_is_still_refused(self):
        for change in ({"global": 5}, {"ibkr": None}, {"ibkr_paper": {"auto_trading_enabled": "yes"}}, {"surprise": 1}):
            with mock.patch.dict(self.FORM, change):
                (code, _), stored = self.save_form()
            self.assertEqual((code, stored), (400, DEFAULT_POLICY), change)

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_the_operator_reads_what_the_server_answered(self):
        self.assertEqual(self.page((200, {"ok": True}), "stop"), ["Done.", False])
        for answer in ((500, {"ok": False, "error": "systemctl stop failed"}), (504, {"ok": False, "error": "outcome unknown"}), (200, {"ok": False, "error": "still active"})):
            text, disabled = self.page(answer, "stop")
            self.assertEqual((text, disabled), ("Error: NOT confirmed as stopped. " + answer[1]["error"], False))
        self.assertEqual(self.page((409, {"ok": False, "error": "refused"}), "start")[0], "Error: refused")
        self.assertEqual(self.page((502, None), "restart")[0], "Error: server answered 502")

    def test_values_from_outside_are_text(self):
        """Every value of the sentiment answer that is put into the page goes through the escape function."""
        a = self.D.HTML.index("function runSentimentTest(){")
        block = self.D.HTML[self.D.HTML.index("var rows = [", a):self.D.HTML.index("body.innerHTML", a)]
        for line in block.splitlines():
            shown = re.sub(r"\bx\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", "", line)             # without what is escaped
            shown = re.sub(r"\(?\bd\.[\w.]+\s*(!=\s*null|&&|\?)\s*[^:]*?\?|\bd\.\w+\s*(&&|\?|!=\s*null)|\(d\.cache_used\?", "", shown)      # and what is only asked
            self.assertEqual(re.findall(r"\bd\.\w+", re.sub(r"d\.headlines(\.\w+)*", "", shown)), [], line)

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_a_hostile_answer_in_the_real_page(self):
        H = self.D.HTML
        a = H.index("function runSentimentTest(){")
        fn = H[a:H.index("// ─── run history ───", a)]
        e = H.index("function _mrEscapeHtml(s){")
        esc = H[e:H.index("function _mrRenderState", e)] + H[H.index("function _h(v){"):H.index("function setText(")]
        fields = ("symbol", "source_requested", "source_used", "mode_configured", "threshold", "article_count", "score", "label", "status", "error_class", "error", "elapsed_s", "tested_at")
        answer = dict({f: HOSTILE for f in fields}, headlines=[HOSTILE, "Profits up 5% & more"], item_keys_debug=[HOSTILE], fetch_success=True, cache_used=False)
        js = """
var els = {}; function el(id){ return els[id] = els[id] || {value:'AAPL', style:{}, textContent:'', innerHTML:'', checked:false}; }
var document = {getElementById: el};
function fetch(){ return Promise.resolve({json: function(){ return %s; }}); }
%s
%s
runSentimentTest(); setTimeout(function(){ console.log(JSON.stringify(els.sentResultBody.innerHTML)); }, 20);
""" % (json.dumps(answer), esc, fn)
        r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        page = json.loads(r.stdout)
        self.assertNotIn("<img", page)
        self.assertEqual(page.count("&lt;img src=x onerror=alert(1)&gt;"), len(fields) + 2)
        self.assertIn("Profits up 5% &amp; more", page)

    # R56-5: the whole page, not only the places somebody thought of.
    # Pieces of HTML that the page has built itself. Everything else that reaches HTML must be wrapped in one of the escape functions.
    OWN_HTML = {"_baCard": {"bodyHtml", "title"}, "_baInput": {"attrs"}, "_baRow": {"hint", "hintHtml", "html", "label"}, "_mrRenderState": {"label"}, "colorLine": {"esc"}, "executeRecovery": {"msg"}, "loadGateway": {"rows"},
                "loadRisk": {"inputHtml", "portfolio", "rangeHint", "rows", "srcBadge", "unknown"}, "loadRiskAuthority": {"authBadge", "manual"}, "loadSig": {"HDR", "sigs.map ( makeRow ) .join ( '' )"}, "renderSig": {"HDR", "f.map ( makeRow ) .join ( '' )"},
                "renderBenchmark": {"label"}, "renderBrokerAllocation": {"allowedChecks"}, "renderBtResults": {"covHtml", "range", "rejStr", "rsn"}, "runSentimentTest": {"r [ 0 ]", "r [ 1 ]"}}
    # Functions of the page that return HTML; each is run with hostile values below.
    MAKES_HTML = re.compile(r"^(_raFmtUsd|_raFmtInt|_raStatusBadge|_raDrawdown|_raWarningBadges|_baBadge|row) \(")
    ESCAPED = re.compile(r"^(x|_h|_mrEscapeHtml|_baEscape|_raEscape) \(")

    def test_every_value_that_reaches_html_is_escaped(self):
        bad, seen = [], 0
        for js in re.findall(r"<script>(.*?)</script>", self.D.HTML, re.S):
            fn = [(m.start(), m.group(1) or m.group(2)) for m in re.finditer(r"^(?:function (\w+)\(|(\w+) = function)", js, re.M)]
            for at, e in html_operands(js):
                where = ([n for p, n in fn if p <= at] or ["-"])[-1]
                if self.ESCAPED.match(e):
                    seen += 1
                elif not (e in self.OWN_HTML.get(where, ()) or self.MAKES_HTML.match(e) or " function ( " in e        # what is inside is looked at itself
                          or re.match(r"^\( [^?]* \? '[^']*' : '[^']*' \)$", e)                                      # one of two fixed texts
                          or re.match(r"^\( (tfs|cfg\.m(in|ax) !== null) \? .* \+ .* : '' \)$", e)):
                    bad.append((where, e))
        self.assertEqual(bad, [])
        self.assertGreater(seen, 200)

    def test_the_scan_sees_what_it_must_see(self):
        found = lambda js: [e for _, e in html_operands(js)]                                                        # noqa: E731
        for js, want in (("a.innerHTML = '<b>' + r.symbol + '</b>';", ["r.symbol"]), ("h += '<td>' + _h(x) + '</td>' + y;", ["_h ( x )", "y"]), ("var t = 'a' + b;", []), ("p('x &nbsp; ' + v.n + '%')", ["v.n"]),
                         ("m = 'min=\"' + c.min + '\"';", ["c.min"]), ("l.map(function(k){ return '<i>' + k[0] + '</i>'; })", ["k [ 0 ]"]), ('q = ok ? "<a>" + z : w;', ["z"]), ("// '<b>' + no\n/* '<b>' + no */ f(1);", [])):
            self.assertEqual(found(js), want, js)

    HOSTILE = "\"' onfocus=alert(2) x=\"><img src=x onerror=alert(1)>"

    @unittest.skipUnless(shutil.which("node"), "node is not installed: the page cannot be run")
    def test_the_whole_page_with_hostile_answers(self):
        """All scripts of the real page run in node; every address answers with hostile texts, as values and as names. Everything the page
        writes into innerHTML is then read by an HTML parser: no element and no handler may come from outside."""
        from html.parser import HTMLParser
        X = self.HOSTILE
        many = lambda *k, **more: dict({n: X for n in k}, **more)                                                    # noqa: E731
        stat = dict(total=X, trades=X, win_rate=X, avg_ret=X)
        backtest = dict(status="partial", stop_reason=X, symbols=[X, "AAPL", "MSFT"], strategy_version=X, strategy_confluence={"min_valid_tfs": X}, outperformance_pct=1.0, equity_curve=[],
                        meta=many("symbols_completed", "symbols_count", "strategy_version", "confluence_min", "days_range", "data_source", tf_availability={"1D": dict(syms_ok=X, syms_total=X, max_bars=X)}),
                        benchmark=dict(symbol=X, label=X, annualised_pct=1.0, return_pct=1.0, final_equity=101.0),
                        stats=dict(by_confluence={X: stat}, by_direction={X: stat}, by_route={X: stat}, by_timeframe={"1D": stat}, by_tf_combo={X: stat}, by_month={X: stat}, by_symbol={X: stat, "B": stat}, final_equity=101.0, annualised_return_pct=1.0),
                        diagnostics={X: dict(tf_coverage={"1D": X}, fetch_status={"1D": X}, tf_first={"1D": X}, tf_last={"1D": X}, rejected={X: X}, candidates=X), "AAPL": dict(tf_coverage={"1D": 5}, fetch_status={"1D": "ok"}), "MSFT": dict(fetch_error=X)},
                        trades=[many("date", "symbol", "direction", "route", "valid_count", "entry_price", "stop_loss", "target_price", "rsi", "atr", "outcome", "return_pct", "bars_held", tfs_triggered=[X])])
        block = many("max_auto_trading_capital", "max_single_trade_amount", "max_daily_loss", "max_open_positions")
        scope = many("pnl_status", "realised_daily_loss", "exposure_status", "open_positions", "capital_deployed", "exposure_fresh_reads_count", "drawdown_from_peak", "latest_authority_after", "latest_result", "latest_downgrade_reason",
                     "latest_taken_at", pnl_known=True, exposure_known=True, warnings=[X])
        scopes = {"scopes": {s: scope for s in SCOPES}}
        cfg = many("value", "default", "min", "max", "type", "source")
        answers = {"/api/signals": {"signals": [many("symbol", "timestamp", "direction", "route", "valid_count", "rsi", "macd_hist", "atr", "price", tf_1d=1)]},
                   "/api/status": many("phase", "mode", "last_cycle_signals", last_cycle_tfs_list=[X]), "/api/logs": {"lines": [X, "[SIGNAL] " + X, "ERROR " + X]}, "/api/backtest/status": backtest,
                   "/api/backtest/history": {"runs": [many("run_at", "start_date", "days_range", "total_trades", "win_rate", "profit_factor", "max_drawdown_pct", "annualised_return_pct", "strategy_version", symbols=[X])]},
                   "/api/sentiment/status": many("mode", "provider", "enabled", "threshold"), "/api/strategy": {"strategy": many("version", "updated_at", "updated_by", timeframes={"tf_1d": {"enabled": X}}), "audit": []},
                   "/api/manual-reset": dict(ok=True, switches_cleared=[X], audit=many("auth_event_id", "decision_id")),
                   "/api/risk-authority/snapshot/latest": many("snapshot_id", "taken_at", "policy_version", "source", combined=many("combined_capital_deployed", "combined_open_positions", "combined_realised_daily_loss", "any_pnl_unknown")),
                   "/api/manual-reset/preview": dict(ok=True, preview_token="t", preview_token_ttl_seconds=60, kill_switch_state={X: X}),
                   "/api/risk-authority/scopes": scopes, "/api/risk-authority/authority": scopes,
                   "/api/risk-authority/decisions": {"decisions": [many("taken_at", "broker_scope", "requested_action", "result", "authority_before", "authority_after", "snapshot_id", reason_codes=[X])]},
                   "/api/portfolio-risk/state": {"latest_snapshot": many("cycle_id", "broker", "portfolio_value", "portfolio_value_source", "open_trade_count", "cooldown_until", "created_at", id=1, policy_json="{}",
                                                                        symbol_exposures_json=json.dumps(dict(symbol=X, pct=X)), sector_exposures_json=json.dumps(dict(sector=X, pct=X))),
                                                 "daily_state": dict(daily_pnl_available=True, realised_pnl_pct=1.0, daily_pnl_source=X, daily_loss_block_active=X, daily_loss_alert_sent=X)},
                   "/api/portfolio-risk/rejections": [many("timestamp", "symbol", "rejection_reason", risk_checks=json.dumps({X: X}))], "/api/portfolio-risk/config": {X: cfg, "b": dict(cfg, type="bool", source="env")},
                   "/api/broker-allocation": {"policy": {"global": block, "ibkr": block, "etoro": block, "routing": dict(default_broker=X, route_overrides={"IBKR": X}, allowed_brokers=[X])}}}
        gateway = next(m for m in re.findall(r"fetch\('([^']+)'", self.D.HTML[self.D.HTML.index("function loadGateway(){"):]))
        answers[gateway] = dict(many("status"), state=many("status", "mode", "broker_mode"), events=[many("ts", "event_type", "broker_mode", "status_before", "status_after")])
        js = page_js(self.D.HTML, answers, X) + """
;(async function(){
  var wait = function(){ return new Promise(function(r){ setTimeout(r, 15); }); };
  var step = async function(name, f){ try { f(); } catch(e){ errors.push(name + ': ' + e); } await wait(); };
  await step('status', loadStatus); await step('sig', loadSig); await step('all', loadAllSig); await step('log', loadLog); await step('full', loadFullLog); await step('sent', loadSentimentConfig);
  await step('bt', function(){ renderBtResults(answers['/api/backtest/status']); }); await step('hist', loadHistory); await step('strategy', loadStrategy);
  await step('audit', function(){ renderAudit([{ts:X, version:X, by:X, confluence:{min_valid_tfs:X}, long:{rsi_min:X, rsi_max:X}, short:{rsi_min:X}, risk:{atr_stop_mult:X, atr_target_mult:X}, routing:{etoro_min_tfs:X, ibkr_min_tfs:X}}]); });
  await step('recovery', loadRecovery); await step('reset', executeRecovery); await step('recovery', loadRecovery); refuse = true; await step('reset2', executeRecovery); await step('ba', saveBrokerAllocation); refuse = false;
  await step('risk', function(){ loadRisk(); }); await step('ra', loadRiskAuthority);
  await step('badge', function(){ el('zero').innerHTML = _raStatusBadge(X, true, true) + _raFmtUsd(X) + _raFmtBool(X) + _baBadge(X); });
  console.log(JSON.stringify([written, errors]));
})();
"""
        r = subprocess.run(["node", "-"], input=js, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        written, errors = json.loads(r.stdout.splitlines()[-1])
        self.assertEqual(errors, [])
        own = set(re.findall(r"""on\w+=["']([^"']*)""", self.D.HTML))
        problems = []

        class Reader(HTMLParser):
            def handle_starttag(self, tag, attrs):
                if tag in ("img", "script", "iframe") or any(k == "x" or k.startswith("on") and v not in own for k, v in attrs):
                    problems.append((name, tag, attrs))
        shown = 0
        for name, texts in written.items():
            for t in texts:
                shown += "onerror=alert(1)" in t
                Reader().feed(t)
                self.assertNotIn(X[:12], t, name)
        self.assertEqual(problems, [])
        # Every element that any script fills with innerHTML was filled, and the hostile text really arrived there.
        ids = set(re.findall(r"getElementById\('(\w+)'\)\.innerHTML", self.D.HTML)) | {"sigWrap", "allSig", "logbox", "fullLog", "bs_by_conf", "bs_by_dir", "bs_by_route", "bs_by_tf", "bs_by_tf_combo", "btPartialWarn", "btDataStatus", "btDiagContent",
               "btTradeTable", "btTFContent", "btMonthlyContent", "btSymContent", "btHistoryContent", "sentConfigBody", "tfToggles", "auditWrap", "mrResult", "gwEvents", "rDailyLossBlock", "rSnapshot", "rRejections", "rConfigForm", "bm_verdict", "baMsg"}
        self.assertEqual(ids - set(written), set())
        silent = {n for n in ids if not any("alert(1)" in t for t in written[n])}
        self.assertEqual(silent, {"rKillSwitch", "rDailyPnl", "raAnyPnlUnknown", "raAnyExpUnknown", "raBanner", "raCombinedCap", "raCombinedLoss", "rDailyLossBlock", "tfToggles", "bm_verdict"})
        self.assertGreater(shown, 25)


# What a browser would give the page, as far as the page needs it.
BROWSER = """
var written = {}, errors = [], window = globalThis, X = %s, answers = %s, refuse = false;
var els = {}; function el(id){ if(!els[id]){ var h = ''; els[id] = {id:id, style:{}, value: ({mrConfirm:'RESET', mrReason:'a long reason', mrTotp:'123456', raDecLimit:'50'})[id] || '', textContent:'', checked:false, classList:{add(){},remove(){},toggle(){}},
  addEventListener(){}, appendChild(){}, getContext(){ return {}; }, querySelectorAll(){ return []; }};
  Object.defineProperty(els[id], 'innerHTML', {get: function(){ return h; }, set: function(v){ h = String(v); (written[id] = written[id] || []).push(h); }}); } return els[id]; }
var document = {getElementById: el, querySelectorAll: function(){ return []; }, querySelector: function(){ return null; }, createElement: function(){ return el('made'); }, addEventListener(){}, body: {appendChild(){}, removeChild(){}}};
var location = {reload(){}}; var localStorage = {getItem(){ return null; }, setItem(){}}; function alert(){} function confirm(){ return true; } function Chart(){ this.destroy = function(){}; }
globalThis.setInterval = function(){ return 1; }; globalThis.clearInterval = function(){};
process.on('unhandledRejection', function(e){ errors.push(String(e)); });
globalThis.fetch = function(url, o){ var u = String(url).split('?')[0]; if(!(u in answers)) return Promise.reject(new Error('no answer for ' + u));
  var bad = refuse && o && o.method === 'POST'; return Promise.resolve({ok: !bad, status: bad ? 400 : 200, json: function(){ return Promise.resolve(bad ? {error: X, errors: [{path: X, code: X, msg: X}], hint: X} : JSON.parse(JSON.stringify(answers[u]))); }}); };
%s
"""


def page_js(html, answers, hostile=""):
    """All scripts of the page after a stand-in for the browser; every address gives its entry in ``answers``."""
    return BROWSER % (json.dumps(hostile), json.dumps(answers), "\n".join(re.findall(r"<script>(.*?)</script>", html, re.S)))


TOKENS = re.compile(r"""(?P<c>//[^\n]*|/\*.*?\*/)|(?P<s>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`)|(?P<r>(?<=[(,=:])\s*/(?![/*])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n])+/[gimsuy]*)|(?P<w>[\w$.]+)|(?P<n>\s+)|(?P<p>[-+*/%=!<>&|]+|.)""", re.S)


def html_operands(js):
    """[(offset, text)]: every operand of a chain a + b + c in which one fixed text is HTML (has < or > or an entity, or opens an attribute), at any depth."""
    t = [(m.lastgroup, m.group().strip(), m.start()) for m in TOKENS.finditer(js) if m.lastgroup not in ("c", "n")]
    out = []

    def fixed(o):
        return len(o) == 1 and o[0][0] == "s"

    def group(i):
        chain, cur = [], []

        def end():
            nonlocal chain, cur
            chain, whole = [], chain + ([cur] if cur else [])
            cur = []
            if len(whole) > 1 and any(fixed(o) and re.search(r"[<>]|&#?\w+;|=[\"'].$", o[0][1]) for o in whole):
                out.extend((o[0][2], " ".join(x[1] for x in o)) for o in whole if not fixed(o))
        while i < len(t):
            kind, v, _ = t[i]
            if kind == "p" and v in "([{":
                j = group(i + 1)
                cur += t[i:j + 1]
                i = j
            elif kind == "p" and v in ")]}":
                end()
                return i
            elif kind == "p" and v == "+":
                chain, cur = chain + ([cur] if cur else []), []
            elif kind == "p" and v in (";", ",", "?", ":", "=", "+=", "==", "===", "!=", "!==", "&&", "||", "=>", "<", ">", "<=", ">=") or kind == "w" and v in ("return", "var", "if", "else", "for"):
                end()
            else:
                cur.append(t[i])
            i += 1
        end()
        return i
    group(0)
    return out


class Unchanged(unittest.TestCase):
    def test_the_production_files_are_the_recorded_ones(self):
        """Before or after the change as a whole, never something else or a part of it."""
        import _protected_baselines as B
        self.assertIn(T.state(), ("before", "after"))
        for f in FILES.values():
            self.assertEqual(B.worktree_blob(f), B.APPROVED_CHANGES[f].to_blob, f)


if __name__ == "__main__":
    unittest.main()

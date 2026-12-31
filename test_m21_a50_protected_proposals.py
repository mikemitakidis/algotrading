"""test_m21_a50_protected_proposals.py: findings A50-1 (in M14 itself) and A50-5 to A50-9 (dashboard), 31 December 2026.

**The two production files are NOT changed.** Both are protected and need the operator's approval. This test applies the proposed patches
to copies in a temporary folder and shows every case twice: ``Today`` on the file as it is, ``Proposed`` on the patched copy. When a
patch is approved and applied, its ``Today`` test fails on purpose: then it is removed.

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

from bot.broker_allocation import DEFAULT_POLICY, load_policy, save_policy  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.snapshot import RiskSnapshot, ScopeView, _build_global_view  # noqa: E402

REPO = Path(__file__).resolve().parent
DOCS = REPO / "docs/research/a50_protected_changes"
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
    shutil.copy(REPO / rel, root / rel)
    if patched:
        subprocess.run(["git", "apply", "--unsafe-paths", str(DOCS / (which + ".patch.txt"))], cwd=root, check=True, capture_output=True, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)))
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
            return ScopeView(**dict(d, **(state if s == scope else {})))
        scopes = {s: view(s) for s in SCOPES}
        E = self.E
        r = E.decide(E.RiskContext(scope, "trade_open", Authority.AUTO_ALLOWED), RiskSnapshot(t, t[:10], scopes, _build_global_view(scopes)), E.TradeRequest("AAPL", amount, "long"),
                     policy=E.policy_view_from_allocation_policy(p))
        return r.result, tuple(r.reason_codes)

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

    def test_zero_allows_nothing(self):
        self.assertEqual(self.ask()[0], "block")
        self.assertEqual(self.ask(self.SET), ("allow", ()))
        for key, why in (("ibkr.max_auto_trading_capital", "broker_capital_cap_exceeded"), ("ibkr.max_open_positions", "broker_open_positions_exceeded"), ("global.max_auto_trading_capital", "global_capital_cap_exceeded"),
                         ("ibkr.max_single_trade_amount", "single_trade_cap_exceeded")):
            for bad in (0, 0.0, None, "1500", True, float("nan"), float("inf"), -5.0, [1500]):
                if key == "ibkr.max_single_trade_amount" and bad not in (0, None):
                    continue                                                       # this number is chosen by older code that the patch leaves alone
                self.assertEqual(self.ask(dict(self.SET, **{key: bad})), ("block", (why,)), (key, bad))

    def test_a_daily_loss_limit_of_zero_allows_no_loss(self):
        change = dict(self.SET, **{"ibkr.max_daily_loss": 0.0})
        self.assertEqual(self.ask(change, realised_daily_loss=0.01), ("block", ("broker_daily_loss_exceeded",)))
        self.assertEqual(self.ask(change), ("allow", ()))                          # the paper loop refuses this case itself

    def test_limits_that_are_set_mean_what_they_meant(self):
        for state, want in ((dict(capital_deployed=1400.0), "allow"), (dict(capital_deployed=1400.5), "block"), (dict(realised_daily_loss=100.0), "allow"), (dict(realised_daily_loss=100.5), "block"), (dict(open_positions=1), "block")):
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

    def save_form(self, stored=None):
        db = self.root / "data" / "signals.db"
        db.unlink(missing_ok=True)
        c = sqlite3.connect(db)
        self.addCleanup(c.close)
        if stored:
            save_policy(c, stored)
        with mock.patch.object(self.D, "DB_PATH", db):
            answer = self.post("/api/broker-allocation", copy.deepcopy(self.FORM))
        return answer, load_policy(c)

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
        esc = H[e:H.index("function _mrRenderState", e)]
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

    def test_the_other_places_that_show_foreign_text(self):
        for raw in ("'+r.rejection_reason+'", "'+checks+'", "'+e.event_type+'", "'+e.broker_mode+'", "'+trans+'", "+ ferr +", "+ d.stop_reason +", "+ fst[k] +"):
            self.assertNotIn(raw, self.D.HTML)
        self.assertIn("return _baEscape((e.path||'')", self.D.HTML)                               # errors when saving the policy


class Unchanged(unittest.TestCase):
    def test_the_production_files_are_those_of_50(self):
        import _protected_baselines as B
        for f in FILES.values():
            self.assertEqual(B.worktree_blob(f), B.APPROVED_CHANGES[f].to_blob, f)


if __name__ == "__main__":
    unittest.main()

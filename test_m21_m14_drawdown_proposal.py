"""test_m21_m14_drawdown_proposal.py: M14's own drawdown protection for the paper account (required before paper trading starts).

**No production file is changed.** All files concerned are protected. The proposed patches are applied to a copy of bot/, tools/ and
dashboard/ in a temporary folder, and the tests of ``Inside*`` run there, in a process of their own, through the real programs: the
ingestion command with a gateway that exists only in the test, the real database code, the real engine.

EVIDENCE CLASS: OFFLINE. No broker, no network. Every account number, key and amount is invented.
"""
from __future__ import annotations

import contextlib
import io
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
from types import SimpleNamespace
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

REPO = Path(__file__).resolve().parent
DOCS = REPO / "docs/research/a50_protected_changes"
ORDER = ("engine", "m14_drawdown", "dashboard")             # the second one is written on top of the first
IN_TREE = os.environ.get("M14_PROPOSAL_TREE") == str(REPO)
UTC = timezone.utc


def tree(patches=ORDER):
    """A copy of the program with the proposed patches, as far as they exist."""
    root = Path(tempfile.mkdtemp(prefix="m14_proposal_"))
    for d in ("bot", "tools", "dashboard"):
        shutil.copytree(REPO / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "data").mkdir()
    for f in [*REPO.glob("test_m*.py"), *REPO.glob("_*.py")]:
        shutil.copy(f, root / f.name)
    for p in patches:
        f = DOCS / (p + ".patch.txt")
        if f.is_file():
            subprocess.run(["git", "apply", "--unsafe-paths", str(f)], cwd=root, check=True, capture_output=True, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent)))
    return root


@unittest.skipIf(IN_TREE, "only outside")
class TheProposal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tree()
        cls.addClassCleanup(shutil.rmtree, cls.root, True)

    def inside(self, name):
        r = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "%s.%s" % (Path(__file__).stem, name)], cwd=self.root, capture_output=True, text=True, timeout=600,
                           env=dict(os.environ, M14_PROPOSAL_TREE=str(self.root), PYTHONDONTWRITEBYTECODE="1"))
        self.assertTrue(r.returncode == 0 and re.search(r"^Ran [1-9]\d* tests? in .*\n\nOK$", r.stderr, re.M), r.stderr[-6000:])

    def test_a_loss_of_ten_percent_since_yesterday_stops_new_trades(self):
        self.inside("InsideTheFinding")

    def test_the_protection(self):
        self.inside("InsideTheProtection")

    def test_from_the_signature_over_the_page_to_the_decision(self):
        self.inside("InsideTheWholeWay")

    def test_the_third_review(self):
        self.inside("InsideTheThirdReview")

    def test_nothing_else_is_changed(self):
        """Exactly these files; the LIVE reader stays unwired and no order method appears."""
        t = (DOCS / "m14_drawdown.patch.txt").read_text()
        self.assertEqual(sorted(re.findall(r"^\+\+\+ b/(\S+)", t, re.M)), ["bot/risk_authority/" + f for f in ("dashboard_read.py", "engine.py", "exposure_reading.py", "ibkr_paper_reader.py", "ingest.py",
                         "ingest_exposure.py", "ingest_ibkr.py", "ingest_ibkr_exposure.py", "paper_drawdown.py", "snapshot.py")] + ["tools/ingest_exposure_state.py"])
        added = "\n".join(x for x in t.splitlines() if x.startswith("+"))
        self.assertNotRegex(added, r"placeOrder|cancelOrder|reqGlobalCancel|4001|readonly=False")


class Gateway:
    """What ib_insync.IB would be. ``values``: the rows of the account."""
    account, currency, value, accounts, rows, connected = None, "USD", 100_000.0, None, None, []

    def connect(self, host, port, **kw):
        Gateway.connected.append((port, kw))

    def isConnected(self):
        return True

    def disconnect(self):
        pass

    def waitOnUpdate(self, timeout=0):
        return False

    def managedAccounts(self):
        return [self.account] if self.accounts is None else self.accounts

    def accountValues(self, account=""):
        rows = [("NetLiquidation", self.value, self.currency, self.account)] if self.rows is None else self.rows
        return [SimpleNamespace(tag=t, value=str(v), currency=c, account=a) for t, v, c, a in [("AccountType", "INDIVIDUAL", "", self.account), *rows]]

    def portfolio(self, account=""):
        return []

    def positions(self, account=""):
        return []


class _Inside(unittest.TestCase):
    loss = 0.0                                              # of today, as M14's other reader reports it

    def setUp(self):
        import test_m14_f_preflight as F
        from bot.broker_allocation import save_policy
        self.F = F
        fx = F._DB()
        self.addCleanup(fx.cleanup)
        self.db = fx.path
        from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT
        self.account = EXPECTED_PAPER_ACCOUNT
        self.gw = type("G", (Gateway,), {"account": self.account})
        Gateway.connected.clear()
        ready = dict(ready_for_ibkr_trading=True, login_error_detected=False, mode="paper", expected_port=4002, status="ready")
        for p in (mock.patch("ib_insync.IB", self.gw), mock.patch("bot.gateway_health.assemble_health", lambda *a, **k: dict(ready))):
            p.start()
            self.addCleanup(p.stop)
        with fx.conn() as c:
            save_policy(c, F._valid_policy(**{"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": F._future_utc_iso(), "global.max_auto_trading_capital": 50_000.0}))
            import _test_operator as O
            O.install(self)
            O.highest_limits(c)                                                                 # the tests of this signature take it away again

    def read(self, value=None, day=0, scope="ibkr_paper", more=(), **gw):
        """One run of the real ingestion command. ``day``: -1 = yesterday."""
        from tools import ingest_exposure_state as T
        if value is not None:
            self.gw.value = value
        for k, v in gw.items():
            setattr(self.gw, k, v)
        self.out = io.StringIO()
        with contextlib.redirect_stdout(self.out):
            return T.main([*more, "--scope", scope, "--db", self.db, "--today", (datetime.now(UTC) + timedelta(days=day)).strftime("%Y-%m-%d")])

    def ask_after(self, value):
        self.assertEqual(self.read(value), 0)
        return self.ask()

    def ask(self):
        """What M14 says to a new trade of the paper loop now."""
        from bot.risk_authority import Authority, run_risk_preflight
        from bot.risk_authority.ingest import ingest_once
        from bot.risk_authority.reading import BrokerPnLReading, ReadingQuality
        now = datetime.now(UTC)
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            ingest_once(c, scope="ibkr_paper", adapter=SimpleNamespace(name="ibkr_paper", read=lambda **k: BrokerPnLReading("ibkr_paper", now.strftime("%Y-%m-%d"), now.isoformat(), True, realised_pnl_usd=-self.loss, realised_daily_loss=self.loss, quality=ReadingQuality.FRESH)))
            r = run_risk_preflight(c, broker_scope="ibkr_paper", request=self.F._request(amount_usd=100.0), current_authority=Authority.AUTO_ALLOWED)
        return ("allow" if r.allowed else "block"), tuple(r.reason_codes)


@unittest.skipUnless(IN_TREE, "only in the patched copy")
class InsideTheFinding(_Inside):
    def test_it(self):
        self.assertEqual(self.read(100_000.0, day=-1), 0)
        result, codes = self.ask_after(80_000.0)
        self.assertEqual((result, [c for c in codes if not c.startswith("drawdown_")]), ("block", []))


@unittest.skipUnless(IN_TREE, "only in the patched copy")
class InsideTheProtection(_Inside):
    HIT, UNKNOWN, ALLOW = ("block", ("drawdown_throttle_hit",)), ("block", ("drawdown_unknown",)), ("allow", ())

    def tool(self, *args):
        from tools.paper_loop import permanent_stop as T
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = T.main(["--m14", "--db", self.db, *args])
        return rc, out.getvalue()

    def sign(self, *more, **kw):
        """What the operator does: the tool prints the text, he signs it, the tool checks and stores it."""
        import _test_operator as O
        O.install(self)
        f = O.approval_file(self, lambda *t: (lambda r: r[1] if r[0] == 0 else None)(self.tool(*more, "--text", *t)), **kw)
        return 2 if f is None else self.tool(*more, "--approval", f, "--write")[0]

    def start(self, value=100_000.0, **kw):
        self.assertEqual(self.read(value, day=-3, **kw), 0)
        self.assertEqual(self.sign(), 0)

    def kinds(self):
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            return [(k, w.split(":")[0].split("_")[0]) for k, w in c.execute("SELECT kind, why FROM m14_risk_events ORDER BY n")]

    def sql(self, *a):
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            return c.execute(*a).fetchall()

    def test_nothing_trades_before_the_operator_has_signed(self):
        self.assertEqual(self.ask_after(100_000.0), self.UNKNOWN)
        self.assertEqual(self.sign(who="somebody"), 2)
        self.assertEqual(self.ask(), self.UNKNOWN)
        self.assertEqual(self.sign(), 0)
        self.assertEqual(self.ask(), self.ALLOW)

    def test_ten_percent_below_the_highest_value_over_days(self):
        self.start()
        for day, v in ((-2, 97_000.0), (-1, 94_000.0), (0, 90_000.02)):
            self.assertEqual(self.read(v, day=day), 0)
        self.assertEqual(self.ask(), self.ALLOW)
        self.assertEqual(self.ask_after(90_000.0), self.HIT)
        self.assertEqual(self.kinds(), [("BASELINE", "signed"), ("HALT", "drawdown")])
        for v in (90_001.0, 94_000.0, 98_000.0, 100_000.0):                                     # no recovery ends it
            self.assertEqual(self.ask_after(v), self.HIT, v)
        self.sql("DELETE FROM daily_state_per_broker")                                         # nor a new day
        self.assertEqual(self.ask_after(100_000.0), self.HIT)
        self.assertEqual(self.kinds(), [("BASELINE", "signed"), ("HALT", "drawdown")])
        self.assertEqual(self.sign("--peak", "99999"), 2)
        self.assertEqual(self.sign(), 0)
        self.assertEqual(self.ask(), self.ALLOW)

    def test_the_highest_value_rises_and_counts(self):
        self.start()
        for v in (104_000.0, 109_000.0, 98_100.1):
            self.assertEqual(self.ask_after(v), self.ALLOW, v)
        self.assertEqual(self.ask_after(98_100.0), self.HIT)

    def test_an_unexplained_rise_stops_too(self):
        self.start()
        self.assertEqual(self.ask_after(105_000.0), self.ALLOW)
        self.assertEqual(self.ask_after(110_251.0), self.HIT)
        self.assertEqual(self.kinds()[-1], ("HALT", "rise"))

    def test_an_unknown_value_blocks_and_is_never_zero(self):
        self.start()
        me = self.account
        nl = "NetLiquidation"
        for bad in (dict(rows=[]), dict(rows=[(nl, 1e5, "BASE", me)]), dict(rows=[(nl, 1e5, "", me)]), dict(rows=[(nl, 1e5, "USD", me), (nl, 9e4, "EUR", me)]), dict(rows=[(nl, 1e5, "USD", "U7654321")]),
                    dict(rows=[(nl, "nan", "USD", me)]), dict(rows=[(nl, "inf", "USD", me)]), dict(rows=[(nl, "", "USD", me)]),
                    dict(accounts=[]), dict(accounts=["U7654321"]), dict(accounts=[me, "U7654321"]), dict(accounts=[me, "DU0000001"])):
            self.assertEqual(self.read(100_000.0, **bad), 0)
            self.assertEqual(self.ask(), self.UNKNOWN, bad)
            self.assertNotIn(me, self.out.getvalue())
            self.assertEqual(self.ask_after_good(), self.ALLOW, bad)                               # and it goes away by itself
        self.assertEqual(self.kinds(), [("BASELINE", "signed")])

    def ask_after_good(self):
        self.assertEqual(self.read(100_000.0, rows=None, accounts=None), 0)
        return self.ask()

    def test_a_value_that_is_too_old_is_unknown(self):
        self.start()
        self.assertEqual(self.ask_after(100_000.0), self.ALLOW)
        import json
        for seconds, want in ((60, self.ALLOW), (130, self.UNKNOWN), (-60, self.UNKNOWN)):
            at = (datetime.now(UTC) - timedelta(seconds=seconds)).isoformat()
            self.sql("UPDATE m14_equity_readings SET as_of_utc=? WHERE rowid=(SELECT MAX(rowid) FROM m14_equity_readings)", (at,))
            (raw,), = self.sql("SELECT lifecycle_json FROM daily_state_per_broker WHERE broker_scope='ibkr_paper' AND date=?", (at[:10],))
            lc = json.loads(raw)
            lc["exposure_latest_reading"]["account_equity_as_of_utc"] = at
            self.sql("UPDATE daily_state_per_broker SET lifecycle_json=? WHERE broker_scope='ibkr_paper'", (json.dumps(lc),))
            self.witness().unlink()
            from bot.paper_loop_d2 import risk_halt as R, stop_witness as W
            with contextlib.closing(sqlite3.connect(self.db)) as c:
                W.save(c, self.witness(), stopped=False, peak=1e5, store=R.M14, checked=True)
            self.assertEqual(self.ask(), want, seconds)

    def witness(self):
        from bot.paper_loop_d2 import stop_witness as W
        return W.place(self.db)

    def test_the_accounts_own_currency_is_never_converted(self):
        self.start(currency="EUR")
        self.assertEqual(self.ask_after(91_000.0), self.ALLOW)
        (usd,), = self.sql("SELECT json_extract(lifecycle_json, '$.exposure_latest_reading.current_equity_usd') FROM daily_state_per_broker WHERE broker_scope='ibkr_paper' ORDER BY date DESC LIMIT 1")
        self.assertIsNone(usd)
        self.assertEqual(self.read(91_000.0, currency="USD"), 0)                                # another currency: nobody can compare
        self.assertEqual(self.ask(), self.UNKNOWN)
        self.assertEqual(self.read(91_000.0, currency="EUR"), 0)
        self.assertEqual(self.ask(), self.UNKNOWN)                                              # the operator has to look at it
        self.assertEqual(self.sign(), 0)
        self.assertEqual(self.ask(), self.ALLOW)

    def test_an_older_or_lost_record_does_not_trade(self):
        self.start()
        self.assertEqual(self.ask_after(100_000.0), self.ALLOW)
        shutil.copy(self.db, self.db + ".copy")
        self.assertEqual(self.ask_after(80_000.0), self.HIT)
        shutil.copy(self.db + ".copy", self.db)
        self.assertEqual(self.ask(), self.UNKNOWN)                                              # seen at once, before the next reading
        self.assertEqual(self.sign(), 2)                                                        # nothing to sign before it is written down
        self.assertEqual(self.ask_after(99_000.0), self.HIT)
        self.assertEqual(self.kinds()[-1], ("HALT", "journal"))
        self.assertEqual(self.sign(), 0)
        self.assertEqual(self.ask(), self.ALLOW)
        self.witness().unlink()
        self.assertEqual(self.ask(), self.UNKNOWN)
        self.assertEqual(self.ask_after(99_000.0), self.HIT)
        self.sql("DROP TABLE m14_risk_events")
        self.assertEqual(self.ask(), self.UNKNOWN)

    def test_a_restore_never_lowers_the_highest_value(self):
        self.start()
        shutil.copy(self.db, self.db + ".copy")
        for v in (104_000.0, 109_000.0, 100_000.0):
            self.ask_after(v)
        shutil.copy(self.db + ".copy", self.db)
        self.assertEqual(self.ask_after(100_000.0), self.HIT)
        self.assertEqual(self.sign("--peak", "100000"), 2)
        self.assertEqual(self.sign(), 0)
        self.assertEqual(self.ask(), self.ALLOW)
        self.assertEqual(self.ask_after(98_100.0), self.HIT)                                     # 10 percent below 109,000

    def test_the_loops_signature_is_worth_nothing_here(self):
        from bot.paper_loop_d2 import risk_halt as R
        import _test_operator as O
        O.install(self)
        self.read(100_000.0)
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            n, text, sig = O.sign(R.LOOP.step[R.BASELINE], R.subject(journal_id=R.own_id(c, R.M14), account=self.account, data_source="ibkr_paper", currency="USD", peak=1e5, before=0))
            R.add(c, R.BASELINE, at_utc="t", account=self.account, data_source="ibkr_paper", why="x", currency="USD", peak=1e5, number=n, text=text, signature=sig, store=R.M14)
        self.read(100_000.0)
        self.assertEqual(self.ask(), self.UNKNOWN)

    def test_the_environment_can_only_make_it_stricter(self):
        self.start()
        self.assertEqual(self.ask_after(94_000.0), self.ALLOW)
        with mock.patch.dict(os.environ, {"RISK_DRAWDOWN_THROTTLE_THRESHOLD": "0.05"}):
            self.assertEqual(self.ask(), self.HIT)
        self.read(89_000.0)
        with mock.patch.dict(os.environ, {"RISK_DRAWDOWN_THROTTLE_THRESHOLD": "0.5"}):
            self.assertEqual(self.ask(), self.HIT)

    def test_closing_is_never_blocked_by_it(self):
        from bot.broker_allocation import load_policy
        from bot.risk_authority import Authority
        from bot.risk_authority import engine as E
        from bot.risk_authority.snapshot import assemble_snapshot
        self.start()
        self.assertEqual(self.ask_after(80_000.0), self.HIT)
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            snap, pol = assemble_snapshot(c), E.policy_view_from_allocation_policy(load_policy(c))
        self.assertEqual(snap.scopes["ibkr_paper"].drawdown_status, "stopped")
        r = {a: E.decide(E.RiskContext("ibkr_paper", a, Authority.AUTO_ALLOWED), snap, E.TradeRequest("AAPL", 100.0, "long"), policy=pol).result for a in ("trade_open", "trade_close")}
        self.assertEqual(r, {"trade_open": "block", "trade_close": "allow"})

    def test_every_single_doubt_is_enough(self):
        """The engine alone, without the database: each part of "known" for itself. And a closing passes with all of them."""
        import dataclasses
        from bot.broker_allocation import load_policy
        from bot.risk_authority import Authority
        from bot.risk_authority import engine as E
        from bot.risk_authority.snapshot import ScopeView, assemble_snapshot
        self.start()
        self.assertEqual(self.ask_after(100_000.0), self.ALLOW)
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            snap, pol = assemble_snapshot(c), E.policy_view_from_allocation_policy(load_policy(c))
        ok = snap.scopes["ibkr_paper"]
        self.assertEqual((ok.drawdown_status, ok.drawdown_from_peak), ("known", 0.0))
        defaults = {f: ScopeView.__dataclass_fields__[f].default for f in ("drawdown_status", "equity_as_of_utc")}
        for bad in (dict(drawdown_status="unknown"), dict(drawdown_status="today_only"), dict(drawdown_from_peak=None), dict(drawdown_from_peak=float("nan")), dict(drawdown_from_peak=False), dict(drawdown_from_peak="0"), dict(equity_as_of_utc=None),
                    dict(equity_as_of_utc="2027-01-01T00:00:00"), defaults):
            s = dataclasses.replace(snap, scopes=dict(snap.scopes, ibkr_paper=dataclasses.replace(ok, **bad)))
            ask = lambda action: E.decide(E.RiskContext("ibkr_paper", action, Authority.AUTO_ALLOWED), s, E.TradeRequest("AAPL", 100.0, "long"), policy=pol)      # noqa: E731
            self.assertEqual((ask("trade_open").result, ask("trade_open").reason_codes, ask("trade_close").result), ("block", ("drawdown_unknown",), "allow"), bad)

    def test_readings_of_two_accounts_are_unknown(self):
        self.start()
        self.assertEqual(self.ask_after(100_000.0), self.ALLOW)
        for other in ("DU0000001", "DU9999999"):                                                  # before and after the real one in the alphabet
            self.sql("INSERT INTO m14_equity_readings VALUES (?, '2026-01-01T00:00:00+00:00', ?, 1.0, 'USD', 'ibkr_paper')", (other, other))
            self.assertEqual(self.ask(), self.UNKNOWN)
            self.assertIn("accounts", self.view().drawdown_why)
            self.sql("DELETE FROM m14_equity_readings WHERE account=?", (other,))
            self.assertEqual(self.ask(), self.ALLOW)

    def view(self):
        from bot.risk_authority.snapshot import assemble_snapshot
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            return assemble_snapshot(c).scopes["ibkr_paper"]

    def test_what_the_reader_hands_on(self):
        """Without the program around it: why a value is unknown, and that a failed reading never leaves the value of an earlier one."""
        from bot.risk_authority import ibkr_paper_reader as RD
        row = ("NetLiquidation", "5", "USD", self.account)
        result = dict(managed_accounts=[self.account], account_values=[row], read_at_utc="t", snapshot_ready=True, portfolio_items=[], position_records=[])
        self.assertEqual(RD.paper_equity(result, self.account)["net_liquidation"], 5.0)
        for rows, why in (([row, ("NetLiquidation", "6", "USD", self.account)], "2_different_values"), ([], "0_different_values"), ([("NetLiquidation", "inf", "USD", self.account)], "no_number")):
            with self.assertRaisesRegex(RD.IBPaperReadError, "^equity_unknown:%s$" % why):
                RD.paper_equity(dict(result, account_values=rows), self.account)
        answers = [result, OSError("gone")]

        def session(**kw):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        positions, account = RD.make_ibkr_paper_exposure_readers(self.account, ib_session_factory=session)
        positions()                                                                              # its value is not asked for
        with self.assertRaises(RD.IBPaperReadError):
            positions()
        with self.assertRaisesRegex(RD.IBPaperReadError, "no_session"):
            account()

    def test_no_scope_has_a_zero_that_nobody_measured(self):
        from bot.risk_authority.snapshot import assemble_snapshot
        for _ in range(2):
            with contextlib.closing(sqlite3.connect(self.db)) as c:
                self.assertEqual({(v.drawdown_from_peak, v.drawdown_status) for v in assemble_snapshot(c).scopes.values()}, {(None, "unknown")})
                self.F._seed_fresh_state(c, scope="etoro_real")                                 # a row of today without the account's value

    def test_reading_and_stop_are_one_transaction(self):
        from bot.paper_loop_d2 import risk_halt as R
        self.start()
        before = self.sql("SELECT COUNT(*) FROM m14_equity_readings")
        with mock.patch.object(R, "add", side_effect=sqlite3.OperationalError("disk full")), self.assertRaises(sqlite3.OperationalError):
            self.read(80_000.0)
        self.assertEqual((self.sql("SELECT COUNT(*) FROM m14_equity_readings"), self.kinds()), (before, [("BASELINE", "signed")]))
        self.assertEqual(self.ask()[0], "block")

    def test_only_the_paper_account_is_asked_and_only_to_read(self):
        self.start()
        self.read(100_000.0)
        self.assertTrue(Gateway.connected and all(port == 4002 and kw["readonly"] is True and kw["clientId"] == 15 for port, kw in Gateway.connected), Gateway.connected)
        n = len(Gateway.connected)
        self.assertEqual(self.read(scope="ibkr_live"), 1)
        self.assertEqual(len(Gateway.connected), n)

    def test_a_dry_run_writes_nothing(self):
        before = Path(self.db).read_bytes()
        self.assertEqual(self.read(100_000.0, more=("--dry-run",)), 0)
        self.assertEqual((Path(self.db).read_bytes(), self.witness().exists()), (before, False))

    def test_the_page_is_told_unknown(self):
        from bot.risk_authority import get_scope_status
        def page():
            with contextlib.closing(sqlite3.connect(self.db)) as c:
                return {k: (v["drawdown_status"], v["drawdown_from_peak"]) for k, v in get_scope_status(c)["scopes"].items()}
        self.assertEqual(set(page().values()), {("unknown", None)})
        self.start()
        self.read(95_000.0)
        got = page()
        self.assertEqual(got["ibkr_paper"][0], "known")
        self.assertAlmostEqual(got["ibkr_paper"][1], 0.05)
        self.assertEqual(got["ibkr_live"], ("unknown", None))
        self.read(80_000.0)
        self.assertEqual(page()["ibkr_paper"][0], "stopped")

    def test_the_monitor_reads_the_same_record(self):
        from tools.monitoring.run_checks import collect
        def look():
            got = collect(journal_db=self.db + ".none", now=datetime.now(UTC), interval=timedelta(minutes=15), market_open=True, gateway_health=None, observations={}, signals_db=self.db)
            return next(r.status for r in got if r.check == "m14_permanent_stop")
        self.assertEqual(look(), "UNKNOWN")
        self.start()
        self.assertEqual(look(), "OK")
        self.read(80_000.0)
        self.assertEqual(look(), "ALARM")


@unittest.skipUnless(IN_TREE, "only in the patched copy")
class InsideTheThirdReview(_Inside):
    """R56-11, and what the third review asks of M14 itself: true numbers, the day's loss, the signed limits. Red at 6b1880a."""
    HIT, tool, sign, start, kinds = (getattr(InsideTheProtection, k) for k in ("HIT", "tool", "sign", "start", "kinds"))

    def test_r56_11_nothing_left_is_a_loss_and_not_an_unknown_value(self):
        for v in ("0", "-5.5"):
            self.setUp()
            self.start()
            self.assertEqual(self.ask_after(v), self.HIT, v)
            self.assertEqual(self.kinds(), [("BASELINE", "signed"), ("HALT", "drawdown")])
            self.assertEqual(self.ask_after(100_000.0), self.HIT, v)                               # a recovery ends nothing

    view = InsideTheProtection.view

    def test_truth_a_stopped_account_shows_its_real_loss(self):
        """It showed 0.00 percent beside the stop."""
        self.start()
        self.read(80_000.0)
        v = self.view()
        self.assertEqual((v.drawdown_status, v.peak_equity), ("stopped", 100_000.0))
        self.assertAlmostEqual(v.drawdown_from_peak, 0.20)
        self.read(95_000.0)
        self.assertAlmostEqual(self.view().drawdown_from_peak, 0.05)

    def test_r56_10_the_loss_of_the_day_lasts_for_the_day(self):
        """M14 forgot it as soon as a later gain made the sum better."""
        self.start()
        self.read(100_000.0)
        for loss, want in ((0.0, "allow"), (999.0, "allow"), (1000.0, "block"), (20.0, "block"), (0.0, "block")):      # the limit is 1000
            with mock.patch.object(self, "loss", loss):
                self.assertEqual(self.ask()[0], want, loss)

    def test_centre_m14_itself_asks_for_the_signature_of_the_limits(self):
        """Every way to a new IBKR trade, not only the loop's."""
        self.start()
        self.read(100_000.0)
        with contextlib.closing(sqlite3.connect(self.db)) as c, c:
            c.execute("DROP TABLE IF EXISTS risk_limit_changes")
        self.assertEqual(self.ask()[0], "block")

    NOT_APPROVED = ("block", ("limits_not_approved",))

    def decide(self, scope="ibkr_paper", action="trade_open", policy=None, **change):
        """The engine on today's real snapshot; ``change``: of the policy's view."""
        import dataclasses
        from bot.broker_allocation import load_policy
        from bot.risk_authority import Authority
        from bot.risk_authority import engine as E
        from bot.risk_authority.snapshot import assemble_snapshot
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            snap, pol = assemble_snapshot(c), dataclasses.replace(E.policy_view_from_allocation_policy(load_policy(c)), **change)
        d = E.decide(E.RiskContext(scope, action, Authority.AUTO_ALLOWED), snap, E.TradeRequest("AAPL", 100.0, "long"), policy=pol)
        return d.result, tuple(d.reason_codes)

    def test_centre_each_limit_above_the_signed_one(self):
        """The limits that the decision uses are compared, so a page that stores a higher one at any moment gains nothing."""
        import _test_operator as O
        from bot.broker_allocation import load_policy
        self.start()
        self.assertEqual(self.ask_after(100_000.0), ("allow", ()))
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            O.signed_limits(self, c)                                                            # exactly the stored ones
            p = load_policy(c)
        self.assertEqual(self.decide(), ("allow", ()))
        cap = p["ibkr"]
        for change in (dict(broker_capital_cap_usd={"ibkr_paper": cap["max_auto_trading_capital"] + 1}), dict(single_trade_cap_usd=cap["max_single_trade_amount"] + 1), dict(broker_daily_loss_cap_usd={"ibkr_paper": cap["max_daily_loss"] + 1}),
                       dict(broker_open_positions_cap={"ibkr_paper": cap["max_open_positions"] + 1}), dict(global_capital_cap_usd=p["global"]["max_auto_trading_capital"] + 1),
                       dict(broker_capital_cap_usd={}), dict(broker_daily_loss_cap_usd={}), dict(broker_open_positions_cap={}), dict(global_capital_cap_usd=None)):
            self.assertEqual(self.decide(**change), self.NOT_APPROVED, change)
            self.assertEqual(self.decide(action="trade_close", **change)[0], "allow", change)
        self.assertEqual(self.decide(broker_daily_loss_cap_usd={"ibkr_paper": 1.0}), ("allow", ()))       # lower: nobody has to sign that

    def test_centre_live_too_and_a_wrong_signature(self):
        from bot.risk_authority import engine as E
        from bot.broker_allocation import load_policy
        from bot.risk_authority import Authority
        from bot.risk_authority.snapshot import assemble_snapshot
        self.start()
        self.read(100_000.0)
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            pol = E.policy_view_from_allocation_policy(load_policy(c))
            for scope in ("ibkr_paper", "ibkr_live"):
                self.assertIsNone(E._gate_limits_approved(E.RiskContext(scope, "trade_open", Authority.AUTO_ALLOWED), assemble_snapshot(c), None, pol))
            with mock.patch("bot.operator_approval.OPERATOR_KEY", ""):
                s = assemble_snapshot(c)
            self.assertEqual(s.raw_evidence["approved_limits"], {})
            for scope in ("ibkr_paper", "ibkr_live"):
                self.assertEqual(E._gate_limits_approved(E.RiskContext(scope, "trade_open", Authority.AUTO_ALLOWED), s, None, pol), "limits_not_approved")

    def test_centre_no_signature_is_worth_more_than_the_ceilings(self):
        import _test_operator as O
        from bot.paper_loop_d2 import limits as L
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            O._limits_row(c, {k: 1e9 for k in L.CEILINGS})
            self.assertEqual(L.approved(c), {k: float(v) for k, v in L.CEILINGS.items()})

    def loss_record(self):
        import json
        (raw,), = self.sql("SELECT lifecycle_json FROM daily_state_per_broker WHERE broker_scope='ibkr_paper' ORDER BY date DESC LIMIT 1")
        d = json.loads(raw)
        return d.get("worst_daily_loss_usd"), d.get("worst_daily_loss_as_of_utc")

    sql = InsideTheProtection.sql

    def test_r56_10_the_lowest_point_between_two_readings(self):
        """Lost 150 and won 200 before M14 looked again: the sum is a gain, the limit of 100 was reached."""
        from bot.risk_authority.ingest import ingest_once
        from bot.risk_authority.ingest_ibkr import IBKRPnLAdapter
        self.start()
        self.read(100_000.0)
        day = datetime.now(UTC).strftime("%Y-%m-%d")
        x = lambda at, v: dict(time_utc="%sT%s:00+00:00" % (day, at), realized_pnl=v)                # noqa: E731
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            ingest_once(c, scope="ibkr_paper", adapter=IBKRPnLAdapter(broker_scope="ibkr_paper", executions_reader=lambda today: [x("00:03", 200.0), x("00:01", 30.0), x("00:02", -180.0)]))
        self.assertEqual(self.loss_record()[0], 150.0)                                           # in the order of time, not of the list
        self.assertEqual(self.view().realised_daily_loss, 150.0)
        self.assertEqual(self.view().realised_pnl_usd, 50.0)
        from bot.risk_authority import get_scope_status
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            p = get_scope_status(c)["scopes"]
        self.assertEqual((p["ibkr_paper"]["realised_daily_loss"], p["ibkr_paper"]["worst_daily_loss"], p["ibkr_live"]["worst_daily_loss"]), (0.0, 150.0, None))

    def test_r56_10_an_unknown_reading_changes_nothing(self):
        from bot.risk_authority.ingest import ingest_once
        self.start()
        self.read(100_000.0)
        with mock.patch.object(self, "loss", 60.0):
            self.ask()
        before = self.loss_record()
        self.assertEqual(before[0], 60.0)
        from bot.risk_authority.reading import make_unknown
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            ingest_once(c, scope="ibkr_paper", adapter=SimpleNamespace(name="ibkr_paper", read=lambda today: make_unknown("ibkr_paper", trading_day=today, error="x")))
        self.assertEqual(self.loss_record(), before)
        from bot.risk_authority import get_scope_status
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            self.assertIsNone(get_scope_status(c)["scopes"]["ibkr_paper"]["worst_daily_loss"])   # the page does not call an old number the present one
        self.read(100_000.0)                                                                     # nor does the other reader, which writes the same row
        self.assertEqual(self.loss_record(), before)

    def test_r56_9_the_loop_hears_m14_without_a_candidate(self):
        """The loop's own question to M14's record, with the real reading program behind it."""
        from bot.paper_loop_d2.central_risk import make_central
        value = [100_000.0]
        asked = []

        def refresh():
            asked.append(1)
            return (self.read(value[0]) == 0, "read")
        central = make_central(db_path=self.db, refresher=refresh)
        self.assertEqual(central(False)[0], "unknown")                                           # M14 has not even its tables yet
        self.assertEqual(central(True), ("unknown", "risk_halt_unknown:no_signed_starting_point"))
        self.assertEqual(self.sign(), 0)
        self.assertEqual((central(False)[0], central(True)[0], len(asked)), ("ready", "ready", 2))
        self.gw.rows = []                                                                        # read, but without the account's value
        with mock.patch("bot.paper_loop_d2.central_risk.SKEW_SEC", 0.0):                         # the value before it is only some milliseconds old
            self.assertEqual(central(True), ("unknown", "no_account_value_of_now"))
        self.gw.rows, value[0] = None, 80_000.0
        self.assertEqual(central(True)[0], "stopped")
        self.assertEqual(central(False)[0], "stopped")
        self.assertEqual(make_central(db_path=self.db, refresher=lambda: 1 / 0)(True)[0], "stopped")       # a stop is heard whatever else fails


@unittest.skipUnless(IN_TREE, "only in the patched copy")
class InsideTheWholeWay(_Inside):
    """R56-2, R56-4, R56-7: the operator signs, the page saves, M14 and the loop decide; every step through the real program, all proposals together."""

    def setUp(self):
        import test_m21_a50_corrections as A50
        import test_m21_a50_protected_proposals as P
        super().setUp()
        for k in ("ALPACA_KEY", "ALPACA_SECRET"):
            p = mock.patch.dict(os.environ, {k: "test"})
            p.start()
            self.addCleanup(p.stop)

        class Page(P._Dashboard, unittest.TestCase):
            patched = False                                                                     # this copy has the proposal already
            runTest = None
        Page.setUpClass()
        self.addCleanup(Page.doClassCleanups)
        self.page = Page()
        self.page.setUp()
        self.addCleanup(self.page.doCleanups)
        p = mock.patch.object(self.page.D, "DB_PATH", Path(self.db))
        p.start()
        self.addCleanup(p.stop)
        self.limits = A50.SetLimits("test_only_the_five_numbers_change")
        self.limits.addCleanup = self.addCleanup
        self.limits.db = self.db
        self.assertEqual(self.limits.run_it("--write")[0], 2)                                   # refused while trading is authorised
        self.signed()                                                                           # 1500, 1500, 100, 1, 5000
        InsideTheProtection.start(self)
        self.read(100_000.0)

    tool, sign = InsideTheProtection.tool, InsideTheProtection.sign

    def signed(self, **change):
        """The day's authorisation is revoked, the limits are signed and stored, the authorisation is given again."""
        from bot.broker_allocation import load_policy, save_policy
        for on in (False, True):
            with contextlib.closing(sqlite3.connect(self.db)) as c:
                p = load_policy(c)
                for lane in ("global", "ibkr_paper"):
                    p[lane].update(auto_trading_enabled=on, auto_trading_enabled_until_utc=self.F._future_utc_iso() if on else None)
                save_policy(c, p)
            if not on:
                self.assertEqual(self.limits.run_it("--write", **change)[0], 0)

    def save(self, **change):
        """The page is opened, the operator changes numbers and saves."""
        import copy
        form = copy.deepcopy(self.page.FORM)
        form["global"].update(kill_switch=False, auto_trading_enabled=True)
        for k, v in change.items():
            b, key = k.split("__")
            form[b][key] = v
        return self.page.post("/api/broker-allocation", dict(form, based_on=self.page.loaded()["based_on"]))[0]

    def loop(self, action=None):
        """What the loop's own gate says; it asks M14 itself."""
        import test_m21_1extra_d2_3_learning_loop as D23
        from bot.paper_loop_d2.risk_gate import make_risk_authority_gate
        self.ask()                                                                              # refreshes the result of the day
        g = make_risk_authority_gate(conn_factory=lambda: sqlite3.connect(self.db), market_state=D23.market_state(), clock=lambda: D23.MS_NOW)
        return g(symbol="AAA", side="long", notional_usd=100.0, stop_loss=95.0, take_profit=110.0)[1]

    def close(self):
        from bot.broker_allocation import load_policy
        from bot.risk_authority import Authority
        from bot.risk_authority import engine as E
        from bot.risk_authority.snapshot import assemble_snapshot
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            return E.decide(E.RiskContext("ibkr_paper", "trade_close", Authority.AUTO_ALLOWED), assemble_snapshot(c), E.TradeRequest("AAA", 100.0, "long"), policy=E.policy_view_from_allocation_policy(load_policy(c))).result

    def test_the_life_of_an_approval(self):
        self.assertEqual(self.loop(), "risk_authority_allow")
        self.assertEqual(self.save(ibkr__max_daily_loss=90), 200)                                 # lower: needs no signature
        self.assertEqual(self.loop(), "risk_authority_allow")
        self.assertEqual(self.save(ibkr__max_daily_loss=101), 200)                                # higher: stored, but nothing trades with it
        self.assertEqual(self.loop(), "risk_limits_not_signed:above_the_signed:ibkr.max_daily_loss")
        self.signed(daily_loss="101")
        self.assertEqual(self.loop(), "risk_authority_allow")
        self.assertEqual(self.save(global__kill_switch=True), 200)
        self.assertEqual(self.loop(), "risk_authority_block:global_kill")

    def test_each_limit_of_zero_in_the_centre(self):
        """Not only the loop: M14 itself refuses, whoever asks. Closing stays possible."""
        for block, key in (("ibkr", "max_auto_trading_capital"), ("ibkr", "max_single_trade_amount"), ("ibkr", "max_daily_loss"), ("ibkr", "max_open_positions"), ("global", "max_auto_trading_capital")):
            change = {"%s__%s" % (block, key): 0}
            if key == "max_auto_trading_capital" and block == "ibkr":
                change["ibkr__max_single_trade_amount"] = 0
            self.assertEqual(self.save(**change), 200, key)
            self.assertEqual(self.ask(), ("block", ("limit_not_set",)), key)
            self.assertTrue(self.loop().startswith("risk_limits_not_set:"), key)
            self.assertEqual(self.close(), "allow", key)
        self.assertEqual(self.save(), 200)
        self.assertEqual((self.ask(), self.close()), (("allow", ()), "allow"))

    def test_the_loss_of_the_day_and_closing(self):
        for loss, want in ((99.99, ("allow", ())), (100.0, ("block", ("broker_daily_loss_exceeded",))), (500.0, ("block", ("broker_daily_loss_exceeded",)))):
            with mock.patch.object(self, "loss", loss):
                self.assertEqual(self.ask(), want, loss)
                self.assertEqual(self.close(), "allow", loss)


if __name__ == "__main__":
    unittest.main()

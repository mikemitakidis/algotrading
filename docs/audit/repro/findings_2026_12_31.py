"""Shows findings A50-1 to A50-4 on the real code, offline:  cd <clone at 2b8b31a8>; python findings_2026_12_31.py

Every case prints what the code does today. No broker, no network, nothing is written outside a temporary folder.
"""
import copy, os, sqlite3, sys, tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as N

sys.path.insert(0, os.getcwd())
import _test_isolation
_test_isolation.install()
from bot import broker_allocation as BA
from bot.risk_authority.engine import RiskContext, TradeRequest, decide, policy_view_from_allocation_policy
from bot.risk_authority.snapshot import GlobalView, RiskSnapshot, ScopeView, _build_global_view
from bot.risk_authority import Authority

UTC = timezone.utc
now = datetime.now(UTC)
new = now.isoformat()


def view(scope, **kw):
    d = dict(scope=scope, realised_pnl_usd=0.0, realised_daily_loss=0.0, daily_pnl_available=True, daily_loss_block_active=False, pnl_status="fresh", pnl_fresh_reads_count=1, open_positions=0, capital_deployed=0.0,
             peak_equity=None, drawdown_from_peak=0.0, exposure_status="exposure_fresh", exposure_fresh_reads_count=1, exposure_batch_id="b", last_ingested_at=new, pnl_fetched_at_utc=new, exposure_fetched_at_utc=new)
    return ScopeView(**dict(d, **kw))


def ask(policy, amount=900.0, **kw):
    scopes = {s: view(s, **(kw if s == "ibkr_paper" else {})) for s in ("ibkr_live", "ibkr_paper", "etoro_real", "etoro_paper")}
    snap = RiskSnapshot(new, new[:10], scopes, _build_global_view(scopes))
    r = decide(RiskContext("ibkr_paper", "trade_open", Authority.AUTO_ALLOWED), snap, TradeRequest("AAPL", amount, "long"), policy=policy_view_from_allocation_policy(policy))
    return r.result, r.reason_codes


def policy(**ibkr):
    p = copy.deepcopy(BA.DEFAULT_POLICY)
    until = (now + timedelta(hours=1)).isoformat()
    p["global"].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
    p["ibkr_paper"].update(auto_trading_enabled=True, auto_trading_enabled_until_utc=until)
    p["routing"]["allowed_brokers"] = ["ibkr_paper"]
    p["ibkr"].update(ibkr)
    return p


print("A50-1  a limit of 0 in the policy")
full = dict(open_positions=9, capital_deployed=40000.0, realised_daily_loss=2900.0)
print("  every IBKR limit 0 (the default), 40,000 USD in 9 positions and 2,900 USD lost today:", ask(policy(), **full))
print("  the same with limits of 1,500 / 1 / 100:                                             ", ask(policy(max_auto_trading_capital=1500.0, max_open_positions=1, max_daily_loss=100.0), **full))

print("A50-2  the drawdown limit of the paper account")
from tools import ingest_exposure_state as X
from bot.risk_authority import ibkr_paper_reader as R
from bot.risk_authority.ingest_exposure import ingest_exposure_once
from bot.flywheel import init_flywheel_tables
row = N(contract=N(conId=1, symbol="AAPL", currency="USD"), position=5.0, marketPrice=10.0, marketValue=50.0, averageCost=100.0, unrealizedPNL=-450.0, account="DU1")
R._read_portfolio_via_ib = lambda **k: dict(portfolio_items=[row], position_records=[row], snapshot_ready=True, account_values_count=9, snapshot_waited_sec=0.1)
R._default_health_checker = lambda: dict(ready_for_ibkr_trading=True, mode="paper", expected_port=4002, login_error_detected=False, status="ok")
c = sqlite3.connect(":memory:")
init_flywheel_tables(c)
adapter = X._resolve_adapter("ibkr_paper")
print("  ingestion:", ingest_exposure_once(c, scope="ibkr_paper", adapter=adapter).get("quality"), "| stored (peak_equity, drawdown):", c.execute("SELECT peak_equity, drawdown_from_peak FROM daily_state_per_broker WHERE broker_scope='ibkr_paper'").fetchone())
print("  a position that has lost 90 percent; the limit is 10 percent; M14 sees a drawdown of 0 and never stops for it")

print("A50-3  time that passes between the check of the market and the decision")
from bot.paper_loop_d2 import risk_gate as RG
from bot.market_clock.decision import MarketClockDecision
import bot.risk_authority as RA
import dataclasses
t = [now]
fields = {f.name: None for f in dataclasses.fields(MarketClockDecision)}
fields.update(may_submit=True, reason="market_open", market_calendar_id="US_EQ", source="alpaca", source_status="ok", stale=False, inconsistent=False, unsupported=False, regular_session_only=True, fetched_at_utc=now.isoformat(), next_close_utc=(now + timedelta(seconds=60)).isoformat())
state = RG.make_market_state_provider()
RG.TrustedMarketStateProvider.__call__ = lambda self: MarketClockDecision(**fields)


def slow():                                               # allowed: 30 s for the lock and 90 s for each of the two readings
    t[0] += timedelta(seconds=200)
    return True, "refreshed"


RA.run_risk_preflight = lambda conn, **k: N(allowed=k["market_open"], reason_codes=(), decision_id="d")
gate = RG.make_risk_authority_gate(conn_factory=lambda: sqlite3.connect(":memory:"), market_state=state, clock=lambda: t[0], refresher=slow)
print("  the session closes in 60 s, the refresh takes 200 s:", gate(symbol="AAPL", side="long", notional_usd=100.0, stop_loss=90.0, take_profit=110.0), "| asked again now:", RG.verify_market_open(state, now=t[0]))

print("A50-4  an order that was filled and closed before midnight, looked for after midnight")
from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT, IbkrLoopBroker
sent = datetime(2027, 1, 20, 20, 0, tzinfo=UTC)           # 15:00 in New York


class Gateway:                                            # IBKR: the gateway lists only the executions since midnight
    managedAccounts = lambda s: [EXPECTED_PAPER_ACCOUNT]
    reqAllOpenOrders = openTrades = lambda s: []
    reqCompletedOrders = lambda s, x: []
    reqExecutions = lambda s, f: []
    disconnect = lambda s: None


for hours in (5, 11.9, 12.1):
    b = IbkrLoopBroker(ib_factory=Gateway, get_params=lambda: ("127.0.0.1", 4002, EXPECTED_PAPER_ACCOUNT, 18), is_live=lambda: False, clock=lambda: sent + timedelta(hours=hours))
    lk = b.lookup_order_ref("ref", sent.isoformat())
    print("  %s UTC, %4.1f hours later: complete=%s %s" % ((sent + timedelta(hours=hours)).strftime("%d %b %H:%M"), hours, lk.complete, lk.reasons))

print("A50-5 to A50-7  the dashboard (a signed-in browser is needed for all of them)")
import inspect, json, re
from pathlib import Path
from unittest import mock
with tempfile.TemporaryDirectory() as d:
    (Path(d) / "data").mkdir()
    with mock.patch.dict(os.environ, {"DASHBOARD_SECRET_KEY": "x" * 32, "DASHBOARD_PASSWORD_HASH": ""}):
        import dashboard.app as D
        from dashboard.auth.passwords import hash_password, verify_password
        D.BASE_DIR = Path(d)
        env = Path(d) / ".env"
        env.write_text("TELEGRAM_ENABLED=false\n")
        D._bot_after_settings_change = lambda: (200, {"ok": True})
        with D.app.test_request_context(json=dict(enabled=False, token="abc\nIBKR_LIVE_CONFIRMED=yes")):
            r = inspect.unwrap(D.telegram_save)()
        print("  A50-5 a Telegram token with a line break; .env then contains:", [x for x in env.read_text().splitlines() if "IBKR" in x], "| answer:", r[1])
        os.environ.pop("IBKR_LIVE_CONFIRMED", None)
        env.write_text("")
        os.environ["DASHBOARD_PASSWORD_HASH"] = hash_password("old password")
        with D.app.test_request_context(json=dict(password="new password")):
            r = inspect.unwrap(D.save_password)()
        print("  A50-6 'change password' while a hash is set. answer:", r.get_json(), "| new accepted:", verify_password("new password")[0], "| old accepted:", verify_password("old password")[0], "| .env:", [x.split("=")[0] + "=<the new password, readable>" for x in env.read_text().splitlines()])
        line = [x for x in D.HTML.splitlines() if "d.headlines.map" in x][0]
        print("  A50-7 news headlines are put into the page as code:", re.search(r"d\.headlines\.map\(function\(h\)\{[^}]*\}\)", line)[0], "| the page has functions that would protect them, unused here:", D.HTML.count("replace(/</g"))

"""test_m14_short_exposure.py: a short position uses capital, it does not free any (M14.D, found on 30 December 2026).

IBKR reports ``marketValue`` of a short position below zero. M14 added these values up as they came, so every short made the
deployed capital smaller and the room for new orders larger.

EVIDENCE CLASS: OFFLINE. The real reader translation, adapter, ingestion and M14 engine on a temporary database; the broker's rows are given.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.broker_allocation import save_policy  # noqa: E402
from bot.flywheel import init_flywheel_tables  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.engine import TradeRequest  # noqa: E402
from bot.risk_authority.exposure_reading import ExposureQuality  # noqa: E402
from bot.risk_authority.ibkr_paper_reader import _position_dict_from_portfolio_item  # noqa: E402
from bot.risk_authority.ingest_etoro_exposure import EtoroExposureAdapter  # noqa: E402
from bot.risk_authority.ingest_exposure import ingest_exposure_once  # noqa: E402
from bot.risk_authority.ingest_ibkr_exposure import IBKRExposureAdapter  # noqa: E402
from bot.risk_authority.preflight import run_risk_preflight  # noqa: E402
from bot.risk_authority.snapshot import assemble_snapshot  # noqa: E402
from test_m14_d_exposure import _FakePortfolioSnapshot, _etoro_pos  # noqa: E402
from test_m14_f_preflight import _seed_fresh_all_scopes, _valid_policy  # noqa: E402

DAY = "2026-05-29"


def item(symbol, qty, price=100.0, currency="USD", value="as IBKR"):
    """One row of the IBKR account window. The value has the sign of the quantity."""
    return SimpleNamespace(contract=SimpleNamespace(symbol=symbol, currency=currency), position=float(qty), averageCost=price, marketPrice=price,
                           marketValue=qty * price if value == "as IBKR" else value, unrealizedPNL=0.0)


def read(*items):
    return IBKRExposureAdapter("ibkr_paper", positions_reader=lambda: [_position_dict_from_portfolio_item(i) for i in items]).read(today=DAY)


class ShortsUseCapital(unittest.TestCase):
    def test_a_short_adds_to_the_capital(self):
        r = read(item("AAA", 10), item("BBB", -30))
        self.assertEqual((r.capital_deployed_usd, r.open_positions_count), (4000.0, 2))
        self.assertEqual([(p.symbol, p.side, p.qty, p.exposure_usd) for p in r.positions], [("AAA", "long", 10.0, 1000.0), ("BBB", "short", 30.0, 3000.0)])

    def test_every_way_to_a_value_gives_the_same(self):
        base = dict(symbol="AAA", side="short", qty=30.0, currency="USD", avg_price=100.0)
        for kw in (dict(broker_provided_usd_notional=-3000.0), dict(broker_provided_usd_notional=3000.0), dict(exposure_usd=-3000.0), dict(exposure_usd=3000.0), dict(mark_price=100.0), {}):
            r = IBKRExposureAdapter("ibkr_paper", positions_reader=lambda: [dict(base, **kw)]).read(today=DAY)
            self.assertEqual(r.capital_deployed_usd, 3000.0, kw)
        for v in (-3000.0, 3000.0):
            p = _etoro_pos(units=30.0, rate=100.0, is_buy=False, instrument_id=1, amount=v)
            r = EtoroExposureAdapter("etoro_paper", portfolio_reader=lambda: _FakePortfolioSnapshot(positions=[p])).read(today=DAY)
            self.assertEqual(r.capital_deployed_usd, 3000.0)

    def test_a_value_with_the_wrong_sign_is_unknown(self):
        """A long position worth less than zero is a contradiction, no size. A short may come with either sign."""
        self.assertEqual(read(item("AAA", 10, value=-1000.0)).quality(), ExposureQuality.UNKNOWN)
        self.assertEqual(IBKRExposureAdapter("ibkr_paper", positions_reader=lambda: [dict(symbol="AAA", side="long", qty=1.0, currency="USD", exposure_usd=-1.0)]).read(today=DAY).quality(), ExposureQuality.UNKNOWN)
        p = _etoro_pos(units=30.0, rate=100.0, is_buy=True, instrument_id=1, amount=-5.0)
        self.assertEqual(EtoroExposureAdapter("etoro_paper", portfolio_reader=lambda: _FakePortfolioSnapshot(positions=[p])).read(today=DAY).quality(), ExposureQuality.UNKNOWN)
        self.assertEqual(read(item("AAA", 10, value=0.0)).capital_deployed_usd, 0.0)
        self.assertNotEqual(read(item("AAA", 10)).quality(), ExposureQuality.UNKNOWN)


class TheLimitsHold(unittest.TestCase):
    """Through the whole chain: 40 shares short at 100 are 4,000 dollars, the limit is 5,000."""

    def setUp(self):
        f = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
        f.close()
        self.addCleanup(os.unlink, f.name)
        self.conn = sqlite3.connect(f.name)
        self.addCleanup(self.conn.close)
        init_flywheel_tables(self.conn)
        save_policy(self.conn, _valid_policy(**{"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": "2099-01-01T00:00:00+00:00", "ibkr.max_single_trade_amount": 5000.0,
                                                "ibkr.max_auto_trading_capital": 5000.0, "etoro.max_single_trade_amount": 5000.0, "etoro.max_auto_trading_capital": 5000.0}))
        _seed_fresh_all_scopes(self.conn)

    def ask(self, *items, amount=1500.0, symbol="NEW"):
        rows = [_position_dict_from_portfolio_item(i) for i in items]
        ingest_exposure_once(self.conn, scope="ibkr_paper", adapter=IBKRExposureAdapter("ibkr_paper", positions_reader=lambda: rows, account_reader=lambda: {"equity_usd": 100000.0}))
        return run_risk_preflight(self.conn, broker_scope="ibkr_paper", request=TradeRequest(symbol=symbol, amount_usd=amount, side="long", sl=1.0, tp=9.0), current_authority=Authority.AUTO_ALLOWED,
                                  actor="t", market_open=True, quote_age_sec=1.0, quote_max_age_sec=30.0, spread_bps=1.0, spread_max_bps=50.0)

    def test_the_capital_limit_counts_a_short(self):
        self.assertTrue(self.ask(item("AAA", 30)).allowed)
        self.assertEqual(self.ask(item("AAA", 40)).reason_codes, ("broker_capital_cap_exceeded",))
        self.assertEqual(self.ask(item("AAA", -40)).reason_codes, ("broker_capital_cap_exceeded",))
        self.assertEqual(self.ask(item("AAA", 20), item("BBB", -20)).reason_codes, ("broker_capital_cap_exceeded",))
        self.assertTrue(self.ask(item("AAA", -30)).allowed)

    def test_the_exposure_per_symbol_counts_a_short(self):
        self.ask(item("AAA", -40))
        s = assemble_snapshot(self.conn)
        self.assertEqual((s.scopes["ibkr_paper"].capital_deployed, s.scopes["ibkr_paper"].positions[0]["exposure_usd"], s.scopes["ibkr_paper"].positions[0]["side"]), (4000.0, 4000.0, "short"))


if __name__ == "__main__":
    unittest.main()

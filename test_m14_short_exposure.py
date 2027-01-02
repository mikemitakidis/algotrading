"""test_m14_short_exposure.py: a short position uses capital, it does not free any (M14.D, found on 30 December 2026).

IBKR reports ``marketValue`` of a short position below zero. M14 added these values up as they came, so every short made the
deployed capital smaller and the room for new orders larger.

**M14 is NOT changed here.** ``ingest_ibkr_exposure.py`` is a protected file and needs the operator's approval. This test applies the
proposed patch to a copy of both adapters in a temporary folder and shows the same cases before and after. When the patch is approved
and applied, ``Today`` fails on purpose: then it is removed, and ``Proposed`` runs on the real files.

EVIDENCE CLASS: OFFLINE. The real reader translation, adapter, ingestion and M14 engine on a temporary database; the broker's rows are given.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import _test_isolation  # noqa: E402
_test_isolation.install()

import _protected_transition as T  # noqa: E402
import _test_operator  # noqa: E402
from bot.broker_allocation import save_policy  # noqa: E402
from bot.flywheel import init_flywheel_tables  # noqa: E402
from bot.risk_authority import Authority  # noqa: E402
from bot.risk_authority.engine import TradeRequest  # noqa: E402
from bot.risk_authority.exposure_reading import ExposureQuality  # noqa: E402
from bot.risk_authority.ibkr_paper_reader import _position_dict_from_portfolio_item  # noqa: E402
from bot.risk_authority.ingest_exposure import ingest_exposure_once  # noqa: E402
from bot.risk_authority.preflight import run_risk_preflight  # noqa: E402
from bot.risk_authority.snapshot import assemble_snapshot  # noqa: E402
from test_m14_d_exposure import _FakePortfolioSnapshot, _etoro_pos  # noqa: E402
from test_m14_f_preflight import _seed_fresh_all_scopes, _valid_policy  # noqa: E402

REPO = Path(__file__).resolve().parent
DAY = "2026-05-29"
FILES = ("bot/risk_authority/ingest_ibkr_exposure.py", "bot/risk_authority/ingest_etoro_exposure.py")


def load(root):
    """Both adapters from the files below ``root``, beside the real ones and without replacing them."""
    out = []
    for f in FILES:
        name = "_m14_short_%s_%s" % (abs(hash(str(root))), Path(f).stem)
        spec = importlib.util.spec_from_file_location(name, Path(root) / f)
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m                                                   # dataclasses look their module up
        spec.loader.exec_module(m)
        out.append(m)
    return SimpleNamespace(ibkr=out[0].IBKRExposureAdapter, etoro=out[1].EtoroExposureAdapter)


def version(after):
    """Both adapters before or after the change, whichever of the two the repository holds."""
    tmp = Path(tempfile.mkdtemp())
    try:
        for f in FILES:
            (tmp / f).parent.mkdir(parents=True, exist_ok=True)
            (tmp / f).write_bytes(T.content(f, after, alone=T.PATCHES[-1:]))
        return load(tmp)
    finally:
        shutil.rmtree(tmp)


def item(symbol, qty, price=100.0, currency="USD", value="as IBKR"):
    """One row of the IBKR account window. The value has the sign of the quantity."""
    return SimpleNamespace(contract=SimpleNamespace(symbol=symbol, currency=currency), position=float(qty), averageCost=price, marketPrice=price,
                           marketValue=qty * price if value == "as IBKR" else value, unrealizedPNL=0.0)


def read(a, *items):
    return a.ibkr("ibkr_paper", positions_reader=lambda: [_position_dict_from_portfolio_item(i) for i in items]).read(today=DAY)


class Today(unittest.TestCase):
    def test_a_short_makes_the_capital_smaller(self):
        """The defect as it is on ``main``: 1,000 long and 3,000 short are counted as minus 2,000."""
        self.assertEqual(read(version(False), item("AAA", 10), item("BBB", -30)).capital_deployed_usd, -2000.0)

    def test_the_real_files_are_one_of_the_two(self):
        self.assertIn(T.state(), ("before", "after"))


class Proposed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a = version(True)

    def test_a_short_adds_to_the_capital(self):
        r = read(self.a, item("AAA", 10), item("BBB", -30))
        self.assertEqual((r.capital_deployed_usd, r.open_positions_count), (4000.0, 2))
        self.assertEqual([(p.symbol, p.side, p.qty, p.exposure_usd) for p in r.positions], [("AAA", "long", 10.0, 1000.0), ("BBB", "short", 30.0, 3000.0)])

    def test_every_way_to_a_value_gives_the_same(self):
        base = dict(symbol="AAA", side="short", qty=30.0, currency="USD", avg_price=100.0)
        for kw in (dict(broker_provided_usd_notional=-3000.0), dict(broker_provided_usd_notional=3000.0), dict(exposure_usd=-3000.0), dict(exposure_usd=3000.0), dict(mark_price=100.0), {}):
            r = self.a.ibkr("ibkr_paper", positions_reader=lambda: [dict(base, **kw)]).read(today=DAY)
            self.assertEqual(r.capital_deployed_usd, 3000.0, kw)
        for v in (-3000.0, 3000.0):
            p = _etoro_pos(units=30.0, rate=100.0, is_buy=False, instrument_id=1, amount=v)
            r = self.a.etoro("etoro_paper", portfolio_reader=lambda: _FakePortfolioSnapshot(positions=[p])).read(today=DAY)
            self.assertEqual(r.capital_deployed_usd, 3000.0)

    def test_a_value_with_the_wrong_sign_is_unknown(self):
        """A long position worth less than zero is a contradiction, no size. A short may come with either sign."""
        self.assertEqual(read(self.a, item("AAA", 10, value=-1000.0)).quality(), ExposureQuality.UNKNOWN)
        self.assertEqual(self.a.ibkr("ibkr_paper", positions_reader=lambda: [dict(symbol="AAA", side="long", qty=1.0, currency="USD", exposure_usd=-1.0)]).read(today=DAY).quality(), ExposureQuality.UNKNOWN)
        p = _etoro_pos(units=30.0, rate=100.0, is_buy=True, instrument_id=1, amount=-5.0)
        self.assertEqual(self.a.etoro("etoro_paper", portfolio_reader=lambda: _FakePortfolioSnapshot(positions=[p])).read(today=DAY).quality(), ExposureQuality.UNKNOWN)
        self.assertEqual(read(self.a, item("AAA", 10, value=0.0)).capital_deployed_usd, 0.0)
        self.assertNotEqual(read(self.a, item("AAA", 10)).quality(), ExposureQuality.UNKNOWN)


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
        _test_operator.install(self)
        _test_operator.highest_limits(self.conn)                                # signed by a test key, where M14 itself asks for it
        _seed_fresh_all_scopes(self.conn)

    def ask(self, a, *items, amount=1500.0, symbol="NEW"):
        rows = [_position_dict_from_portfolio_item(i) for i in items]
        ingest_exposure_once(self.conn, scope="ibkr_paper", adapter=a.ibkr("ibkr_paper", positions_reader=lambda: rows, account_reader=lambda: {"equity_usd": 100000.0}))
        _test_operator.m14_value(self.conn, at=datetime.now(timezone.utc).isoformat())       # the account's value, for the gate of m14_drawdown.patch.txt
        return run_risk_preflight(self.conn, broker_scope="ibkr_paper", request=TradeRequest(symbol=symbol, amount_usd=amount, side="long", sl=1.0, tp=9.0), current_authority=Authority.AUTO_ALLOWED,
                                  actor="t", market_open=True, quote_age_sec=1.0, quote_max_age_sec=30.0, spread_bps=1.0, spread_max_bps=50.0)

    def test_the_capital_limit_counts_a_short(self):
        old, new = version(False), version(True)
        too_much = ("broker_capital_cap_exceeded",)
        for items, before, after in (([item("AAA", 30)], (), ()), ([item("AAA", 40)], too_much, too_much), ([item("AAA", -40)], (), too_much), ([item("AAA", 20), item("BBB", -20)], (), too_much), ([item("AAA", -30)], (), ())):
            self.assertEqual(self.ask(old, *items).reason_codes, before)
            self.assertEqual(self.ask(new, *items).reason_codes, after)

    def test_the_exposure_per_symbol_counts_a_short(self):
        for a, want in ((version(False), -4000.0), (version(True), 4000.0)):
            self.ask(a, item("AAA", -40))
            v = assemble_snapshot(self.conn).scopes["ibkr_paper"]
            self.assertEqual((v.capital_deployed, v.positions[0]["exposure_usd"], v.positions[0]["side"]), (want, want, "short"))


if __name__ == "__main__":
    unittest.main()

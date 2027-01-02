"""test_m21_session_start.py: finding A51-1. An IBKR session whose first lists did not arrive must not look like "no positions".

The real library (ib_insync) and the real readers. Only the line to the gateway is replaced: each request gets its answer or stays without one.
``Before`` shows what the production files do today, ``Now`` the corrected ones. bot/risk_authority/ibkr_paper_reader.py is protected: its
correction is session.patch.txt and is read from ``_protected_transition``, not applied.

EVIDENCE CLASS: OFFLINE. No broker, no network. Every account number is invented.
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()
import _protected_transition as T  # noqa: E402
from bot.ib_session import ACCOUNT, POSITIONS, StartWatch, missing  # noqa: E402
from bot.paper_loop_d2.broker_port import BrokerUnavailable  # noqa: E402
from bot.paper_loop_d2.ibkr_adapter import IbkrLoopBroker  # noqa: E402
from bot.risk_authority.ingest_ibkr_exposure import IBKRExposureAdapter  # noqa: E402

try:
    from ib_insync import IB, Stock
except ImportError:                                                             # the server and the test machines have it
    IB = None
ACC = "DU0000001"
READER = "bot/risk_authority/ibkr_paper_reader.py"
GOOD = dict(ready_for_ibkr_trading=True, mode="paper", expected_port=4002)


class Line:
    """Stands in for the library's socket client: 100 shares of AAA in one paper account."""
    def __init__(self, ib, silent, accounts):
        self.ib, self.silent, self.accounts, self.n, self.asked = ib, silent, accounts, 0, []
        self.clientId, self.host, self.port = 1, "test", 4002

    async def connectAsync(self, *a, **k):
        self.ib.wrapper.accounts = list(self.accounts)

    def getAccounts(self):
        return list(self.accounts)

    def serverVersion(self):
        return 176

    def isReady(self):
        return True
    isConnected = isReady

    def getReqId(self):
        self.n += 1
        return self.n

    def disconnect(self):
        pass

    def connectionStats(self):
        return types.SimpleNamespace(duration=0, numBytesRecv=0, numMsgRecv=0, numBytesSent=0, numMsgSent=0)

    def answer(self, name, *steps):
        self.asked.append(name)
        for s in steps if name not in self.silent else steps[:-1] if name in self.silent and self.silent[name] == "half" else ():
            asyncio.get_event_loop_policy().get_event_loop().call_soon(s)

    def reqPositions(self):
        w = self.ib.wrapper
        self.answer("positions", lambda: w.position(ACC, Stock("AAA", "SMART", "USD", conId=1), 100.0, 50.0), w.positionEnd)

    def reqAccountUpdates(self, on, account):
        w = self.ib.wrapper
        self.answer("account", lambda: w.updatePortfolio(Stock("AAA", "SMART", "USD", conId=1), 100.0, 50.0, 5000.0, 50.0, 0.0, 0.0, ACC), lambda: w.accountDownloadEnd(ACC))

    def reqAccountUpdatesMulti(self, n, account, model, ledger):
        w = self.ib.wrapper
        self.answer("values", lambda: w.accountUpdateMulti(n, account, "", "NetLiquidation", "100000", "USD"), lambda: w.accountUpdateMultiEnd(n))

    def reqExecutions(self, n, flt):
        self.answer("executions", lambda: self.ib.wrapper.execDetailsEnd(n))

    def reqOpenOrders(self):
        self.answer("open", self.ib.wrapper.openOrderEnd)

    def reqAllOpenOrders(self):
        self.answer("all open", self.ib.wrapper.openOrderEnd)

    def reqCompletedOrders(self, api):
        self.answer("completed", self.ib.wrapper.completedOrdersEnd)


@unittest.skipIf(IB is None, "ib_insync is not installed")
class _Session(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.silent, self.accounts, self.lines = {}, (ACC,), []

    def new(self):
        ib = IB()
        ib.client = Line(ib, self.silent, self.accounts)
        self.lines.append(ib.client)
        return ib


class M14(_Session):
    def module(self, after):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / "reader.py"
        f.write_bytes(T.content(READER, after))
        spec = importlib.util.spec_from_file_location("_reader_%d" % after, f)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    def read(self, after, **silent):
        self.silent = silent
        R = self.module(after)
        with mock.patch("ib_insync.IB", self.new):
            r = IBKRExposureAdapter("ibkr_paper", positions_reader=R.make_ibkr_paper_positions_reader(health_checker=lambda: GOOD, connect_timeout=0.15, api_timeout=0.15)).read(today="2027-01-19")
        q = r.quality() if callable(r.quality) else r.quality
        return getattr(q, "value", q), r.open_positions_count, r.capital_deployed_usd

    def test_before_an_unanswered_start_was_no_positions(self):
        """5,000 USD are invested. M14 writes down 0 positions and 0 USD, as known."""
        self.assertEqual(self.read(False, positions="none", account="none"), ("exposure_partial", 0, 0.0))

    def test_now_it_is_unknown(self):
        self.assertEqual(self.read(True), ("exposure_partial", 1, 5000.0))
        for silent in (dict(positions="none", account="none"), dict(positions="none"), dict(account="none"), dict(positions="half", account="half"), dict(positions="half"), dict(account="half")):
            self.assertEqual(self.read(True, **silent), ("exposure_unknown", None, None), silent)

    def test_nothing_is_asked_twice(self):
        self.read(True)
        self.assertEqual(sorted(self.lines[-1].asked), ["account", "executions", "positions", "values"])

    def test_two_accounts_are_unknown(self):
        """The library asks for no portfolio at all then."""
        self.accounts = (ACC, "DU0000002")
        self.assertEqual(self.read(True)[0], "exposure_unknown")


class TheLoop(_Session):
    def broker(self):
        """With the program's own factory; only the library's class is replaced."""
        from tools.paper_loop import m21_1extra_d2_3_scheduler as P
        seen = {}

        class Caught(Exception):
            pass

        def take(**kw):
            seen.update(kw)
            raise Caught
        with mock.patch("bot.paper_loop_d2.ibkr_adapter.IbkrLoopBroker", take), mock.patch("tools.paper_loop.m21_1extra_a_run_once._load_env_for_live"), \
                mock.patch("bot.brokers.ibkr_broker._get_connection_params", return_value=("test", 4002, ACC, 11)):
            self.assertRaises(Caught, P._ibkr_parts, None)
        p = mock.patch("ib_insync.IB", self.quick)
        p.start()
        self.addCleanup(p.stop)
        return IbkrLoopBroker(ib_factory=seen["ib_factory"], get_params=lambda: ("test", 4002, ACC, 11), is_live=lambda: False, expected_account=ACC)

    def quick(self):
        ib = self.new()
        real = ib.connect

        def connect(*a, **k):
            self.assertEqual(k.pop("timeout"), 15)
            self.assertEqual(ib.RequestTimeout, 0)
            return real(*a, timeout=0.15, **k)
        ib.connect = connect
        self.made = ib
        return ib

    def test_positions(self):
        b = self.broker()
        self.assertEqual([(p.symbol, p.qty) for p in b.positions()], [("AAA", 100.0)])
        for how in ("none", "half"):
            self.silent = {"positions": how}
            with self.assertRaisesRegex(BrokerUnavailable, "did not arrive completely"):
                b.positions()

    def test_only_the_list_that_is_needed_counts(self):
        b = self.broker()
        self.silent = {"account": "none"}
        self.assertEqual([p.qty for p in b.positions()], [100.0])

    def test_before_a_sale_the_list_has_to_be_complete(self):
        """Otherwise "0 shares" would be taken for a proof that the position is not ours."""
        b = self.broker()
        ib = b._ib_factory()
        self.assertEqual((b._contract_qty(ib, "1"), b._contract_qty(ib, "2")), (100.0, 0))
        self.silent = {"positions": "none"}
        with self.assertRaises(BrokerUnavailable):
            b._contract_qty(b._ib_factory(), "1")

    def test_what_needs_no_positions_goes_on(self):
        """A waiting purchase can still be withdrawn: that only needs the orders."""
        b = self.broker()
        self.silent = {"positions": "none", "account": "none"}
        self.assertEqual(b.open_orders(), [])

    def test_a_question_without_an_answer_ends(self):
        b = self.broker()
        b.open_orders()
        self.assertEqual(self.made.RequestTimeout, 30)
        b._ib_factory = lambda make=b._ib_factory: self.shorter(make())
        self.silent = {"all open": "none"}
        with self.assertRaisesRegex(BrokerUnavailable, "TimeoutError"):
            b.open_orders()

    def test_a_session_nobody_watched_proves_nothing(self):
        b = IbkrLoopBroker(ib_factory=lambda: self.opened_without(), get_params=lambda: ("test", 4002, ACC, 11), is_live=lambda: False, expected_account=ACC)
        with self.assertRaises(BrokerUnavailable):
            b.positions()

    def shorter(self, ib):
        ib.RequestTimeout = 0.15
        return ib

    def opened_without(self):
        ib = self.new()
        ib.connect("test", 4002, timeout=0.15)
        return ib


class TheWatch(_Session):
    def test_each_answer(self):
        ib = self.new()
        self.assertEqual(missing(ib), (POSITIONS, ACCOUNT))
        w = StartWatch(ib)
        self.assertEqual(w.missing(), (POSITIONS, ACCOUNT))                     # not asked yet
        ib.connect("test", 4002, timeout=0.15)
        self.assertEqual((w.missing(), missing(ib)), ((), ()))
        for name, want in (("positions", (POSITIONS,)), ("account", (ACCOUNT,))):
            self.silent = {name: "none"}
            ib = self.new()
            w = StartWatch(ib)
            ib.connect("test", 4002, timeout=0.15)
            self.assertEqual(w.missing(), want)

    def test_a_failed_answer_is_none(self):
        class F:
            def __init__(self, done=True, cancelled=False, exc=None):
                self.v = done, cancelled, exc

            def done(self):
                return self.v[0]

            def cancelled(self):
                return self.v[1]

            def exception(self):
                return self.v[2]
        for f, ok in ((F(), True), (F(done=False), False), (F(cancelled=True), False), (F(exc=OSError()), False)):
            ib = types.SimpleNamespace(reqPositionsAsync=lambda: f, reqAccountUpdatesAsync=lambda a: F())
            w = StartWatch(ib)
            ib.reqPositionsAsync()
            ib.reqAccountUpdatesAsync("")
            self.assertEqual(w.missing(), () if ok else (POSITIONS,))


if __name__ == "__main__":
    unittest.main()

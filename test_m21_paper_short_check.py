"""test_m21_paper_short_check.py: the paper gateway may be accepted only if the account is proven to hold no short position.

EVIDENCE CLASS: OFFLINE. The real reader of the paper account with given rows. No gateway, no broker, no network. The check has never run on the VPS.
"""
from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import os
import re
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace as N

import _test_isolation  # noqa: E402
_test_isolation.install()

from bot.risk_authority import ibkr_paper_reader as R  # noqa: E402

REPO = Path(__file__).resolve().parent
FILE = REPO / "docs/runbooks/paper/paper_short_check.py"
spec = importlib.util.spec_from_file_location("_paper_short_check", FILE)
C = importlib.util.module_from_spec(spec)
spec.loader.exec_module(C)
GOOD = dict(ready_for_ibkr_trading=True, mode="paper", expected_port=R.IBKR_PAPER_PORT, login_error_detected=False, status="ok", systemd_active=True, tcp_reachable=True)
REF = "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-1"
ACC = "DU1234567"


def row(n, q, symbol=None, account=ACC, **kw):
    return N(**dict(dict(contract=N(conId=n, symbol=symbol or "S%s" % n, currency="USD"), position=q, marketPrice=10.0, marketValue=(q or 0) * 10.0 if isinstance(q, (int, float)) else None, averageCost=10.0, unrealizedPNL=0.0, account=account), **kw))


def both(*rows_, **kw):
    return dict(dict(portfolio_items=list(rows_), position_records=list(rows_), snapshot_ready=True, account_values_count=9, snapshot_waited_sec=0.1), **kw)


def run(raw, health=GOOD, names=(ACC,)):
    def session(**kw):
        if isinstance(raw, Exception):
            raise raw
        return raw
    return C.check(lambda **k: R.make_ibkr_paper_positions_reader(health_checker=lambda: health, **k), session, lambda **kw: list(names) if isinstance(names, tuple) else names)


class Judgement(unittest.TestCase):
    def test_no_short(self):
        self.assertEqual(run(both()), (C.OK, ["positions: 0", "short positions: 0"]))
        self.assertEqual(run(both(row(1, 5.0), row(2, 0.5))), (C.OK, ["positions: 2", "short positions: 0"]))

    def test_a_short_is_found_wherever_it_shows(self):
        self.assertEqual(run(both(row(1, 5.0), row(2, -1.0))), (C.SHORT, ["positions: 2", "short positions: 1"]))
        self.assertEqual(run(both(row(1, -0.001)))[0], C.SHORT)
        for a, b in (([row(1, 5.0)], [row(1, 5.0), row(2, -3.0)]), ([row(2, -3.0)], []), ([row(1, 5.0)], [row(1, -5.0)])):            # only one of the two lists shows it
            self.assertEqual(run(both(portfolio_items=a, position_records=b))[0], C.SHORT)

    def test_everything_unproven_is_unknown(self):
        ok = row(1, 5.0)
        for raw in (None, [], {}, both(snapshot_ready=False), both(snapshot_ready=1), both(portfolio_items=None), both(position_records=None), RuntimeError("x"), ConnectionError("DU1234567"),
                    both(row(None, 5.0)), both(row(0, 5.0)), both(row(True, 5.0)), both(row(1, None)), both(row(1, "5")), both(row(1, float("nan"))), both(row(1, True)), both(N(position=5.0)), both(ok, ok), both(row(1, 0.0)),
                    both(portfolio_items=[ok], position_records=[]), both(portfolio_items=[ok], position_records=[row(1, 4.0)]), both(portfolio_items=[ok], position_records=[row(9, 5.0, symbol="S1")]),
                    both(row(1, 5.0, account="U1234567")), both(row(1, 5.0, account="")), both(row(1, 5.0, account=None)), both(ok, row(2, 5.0, account="DU7654321")), both(portfolio_items=[ok], position_records=[row(1, 5.0, account="U1")])):
            self.assertEqual(run(raw)[0], C.UNKNOWN, raw)
        for h in (dict(GOOD, mode="live"), dict(GOOD, ready_for_ibkr_trading=False), dict(GOOD, expected_port=4001), dict(GOOD, login_error_detected=True), None):
            self.assertEqual(run(both(), h)[0], C.UNKNOWN)

    def test_an_empty_account_must_still_be_the_paper_account(self):
        """No rows fit every account. So the gateway itself must name exactly one paper account."""
        for names in ((), ("U1234567",), (ACC, "U1234567"), (ACC, "DU7654321"), ("",), (None,), (1234567,), ("DU12345x",), (ACC + "\n",), None):
            for raw in (both(), both(row(1, 5.0))):
                self.assertEqual(run(raw, names=names)[0], C.UNKNOWN, names)
            self.assertNotEqual(run(both(row(1, -5.0)), names=names)[0], C.OK)

    def test_the_question_for_the_account_is_read_only_and_always_closed(self):
        import ib_insync
        for error in (None, TimeoutError("x")):
            ib = unittest.mock.Mock(spec=ib_insync.IB)
            ib.connect.side_effect, ib.managedAccounts.return_value = error, [ACC]
            kw = dict(host="127.0.0.1", port=4002, client_id=7, connect_timeout=3.0, api_timeout=4.0)
            with unittest.mock.patch.object(ib_insync, "IB", return_value=ib):
                if error:
                    self.assertRaises(TimeoutError, C.accounts_of_gateway, **kw)
                else:
                    self.assertEqual(C.accounts_of_gateway(**kw), [ACC])
            ib.connect.assert_called_once_with("127.0.0.1", 4002, clientId=7, readonly=True, timeout=3.0)
            self.assertEqual({c[0] for c in ib.method_calls}, {"connect", "disconnect"} | ({"managedAccounts"} if not error else set()))

    def test_a_row_that_the_reader_skips_is_noticed_here(self):
        """The reader compares symbols and leaves out what it cannot read. A broken row in the second list would pass there."""
        raw = both(portfolio_items=[row(1, 5.0)], position_records=[row(1, 5.0), N(contract=N(conId=2, symbol=None), position=-3.0, account=ACC)])
        self.assertEqual(len(R.make_ibkr_paper_positions_reader(health_checker=lambda: GOOD, ib_session_factory=lambda **k: raw)()), 1)
        self.assertEqual(run(raw)[0], C.SHORT)
        raw["position_records"][1].position = None
        self.assertEqual(run(raw)[0], C.UNKNOWN)

    def test_read_once(self):
        self.assertEqual(C.check(lambda **k: lambda: [], lambda **k: both(), lambda **k: [ACC])[0], C.UNKNOWN)
        self.assertEqual(C.check(lambda ib_session_factory: lambda: [ib_session_factory(), ib_session_factory()] and [], lambda **k: both(), lambda **k: [ACC])[0], C.UNKNOWN)


class Program(unittest.TestCase):
    def main(self, raw=None, env=REF):
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {C.APPROVAL: env}), unittest.mock.patch.object(R, "_read_portfolio_via_ib", side_effect=lambda **k: raw) as s, contextlib.redirect_stdout(out), \
                unittest.mock.patch.object(R, "_default_health_checker", return_value=GOOD), unittest.mock.patch.object(C, "accounts_of_gateway", return_value=[ACC]), unittest.mock.patch.object(C, "APP", str(REPO)), unittest.mock.patch("sys.path", list(__import__("sys").path)):
            return C.main(), out.getvalue(), s.call_count

    def test_only_one_word_allows_the_acceptance(self):
        for raw, code, words in ((both(row(1, 5.0)), 0, "NO SHORT POSITION. The gateway may be accepted"), (both(row(1, -5.0)), 3, "SHORT POSITION FOUND. DO NOT ACCEPT"), (both(row(1, None)), 2, "UNKNOWN. DO NOT ACCEPT"), (None, 2, "UNKNOWN. DO NOT ACCEPT")):
            got, out, n = self.main(raw)
            self.assertEqual((got, words in out, n), (code, True, 1), out)

    def test_without_an_approval_nothing_is_connected(self):
        for env in ("", "yes", REF + "x", REF.replace("algotrading", "other"), "x" + REF):
            got, out, n = self.main(both(), env)
            self.assertEqual((got, n, "REFUSED" in out), (2, 0, True))

    def whole(self, orders=(), rows_=()):
        """The program as it is started, with the broker library replaced: nothing of the check itself is replaced."""
        import ib_insync
        ib = unittest.mock.Mock(spec=ib_insync.IB)
        ib.managedAccounts.return_value, ib.reqAllOpenOrders.return_value, ib.isConnected.return_value = [ACC], list(orders), True
        out = io.StringIO()
        with unittest.mock.patch.dict(os.environ, {C.APPROVAL: "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-999999999999"}), contextlib.redirect_stdout(out), \
                unittest.mock.patch.object(R, "_read_portfolio_via_ib", side_effect=lambda **k: both(*rows_)), unittest.mock.patch.object(R, "_default_health_checker", return_value=GOOD), \
                unittest.mock.patch.object(ib_insync, "IB", return_value=ib), unittest.mock.patch.object(C, "APP", str(REPO)), unittest.mock.patch("sys.path", list(__import__("sys").path)):
            return C.main(), out.getvalue()

    def test_the_address_of_a_comment_that_does_not_exist_is_no_approval(self):
        self.assertNotEqual(self.whole()[0], 0)

    def test_an_order_that_could_open_a_short_is_noticed(self):
        """No position, but an order to sell ten shares is waiting: a short position as soon as it is filled."""
        order = N(contract=N(conId=1, symbol="S1"), order=N(permId=7, orderId=3, action="SELL", totalQuantity=10.0, orderType="LMT", account=ACC), orderStatus=N(status="Submitted", filled=0.0, remaining=10.0, permId=7))
        code, out = self.whole([order])
        self.assertRegex(out, "(?i)order")
        self.assertNotEqual(code, 0)

    def test_nothing_private_is_printed(self):
        for raw in (both(row(765432, -123.0, symbol="SECRET")), both(portfolio_items=[row(765432, 123.0, symbol="SECRET")], position_records=[]), both(row(765432, 123.0, symbol="SECRET"), row(2, 1.0, account="U9"))):
            out = self.main(raw)[1]
            self.assertNotRegex(out, r"SECRET|765432|123|DU\d|U9")

    def test_it_can_only_read(self):
        src = FILE.read_text()
        self.assertNotRegex(src, r"placeOrder|cancelOrder|reqGlobalCancel|subprocess|open\(|systemctl|write\(")
        self.assertEqual({n.names[0].name.split(".")[0] if isinstance(n, ast.Import) else n.module.split(".")[0] for n in ast.walk(ast.parse(src)) if isinstance(n, (ast.Import, ast.ImportFrom))}, {"math", "os", "re", "sys", "datetime", "bot", "ib_insync"})
        self.assertTrue(re.search(r"readonly=True", (REPO / "bot/risk_authority/ibkr_paper_reader.py").read_text()))


if __name__ == "__main__":
    unittest.main()

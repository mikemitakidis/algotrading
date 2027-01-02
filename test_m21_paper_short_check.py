"""test_m21_paper_short_check.py: the paper gateway may be accepted only if the account is proven to hold no short position and no working order.

EVIDENCE CLASS: OFFLINE. The real reader of the paper account with given rows. No gateway, no broker, no network. The check has never run on the VPS.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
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
NONE = "working orders: 0, of them to sell or unclear: 0"
ACC = "DU1234567"


def row(n, q, symbol=None, account=ACC, **kw):
    return N(**dict(dict(contract=N(conId=n, symbol=symbol or "S%s" % n, currency="USD"), position=q, marketPrice=10.0, marketValue=(q or 0) * 10.0 if isinstance(q, (int, float)) else None, averageCost=10.0, unrealizedPNL=0.0, account=account), **kw))


def both(*rows_, **kw):
    return dict(dict(portfolio_items=list(rows_), position_records=list(rows_), snapshot_ready=True, account_values_count=9, snapshot_waited_sec=0.1), **kw)


def order(side="SELL", **kw):
    return N(contract=N(conId=765432, symbol="SECRET"), order=N(**dict(dict(permId=7, orderId=3, action=side, totalQuantity=123.0, orderType="LMT", account=ACC), **kw)), orderStatus=N(status="Submitted", filled=0.0))


def seq(*values):
    """A function that gives one value after the other; an exception is raised. The last one stays."""
    left = list(values)

    def f(**kw):
        v = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(v, Exception):
            raise v
        return v
    return f


def run(raw, health=GOOD, names=(ACC,), again=None, orders=(), later=None, off=(True,)):
    """``again``: the second reading of the positions, ``later``: the second list of orders. Without them nothing has changed."""
    who = list(names) if isinstance(names, tuple) else names
    looks = [(who, list(o) if isinstance(o, tuple) else o) for o in (orders, orders if later is None else later)]
    switch = seq(*off)
    return C.check(lambda **k: R.make_ibkr_paper_positions_reader(health_checker=lambda: health, **k), seq(raw, raw if again is None else again), seq(*looks), lambda: switch())


class Judgement(unittest.TestCase):
    def test_no_short(self):
        self.assertEqual(run(both()), (C.OK, ["positions: 0", "short positions: 0", NONE]))
        self.assertEqual(run(both(row(1, 5.0), row(2, 0.5))), (C.OK, ["positions: 2", "short positions: 0", NONE]))

    def test_a_short_is_found_wherever_it_shows(self):
        self.assertEqual(run(both(row(1, 5.0), row(2, -1.0))), (C.SHORT, ["positions: 2", "short positions: 1", NONE]))
        self.assertEqual(run(both(row(1, -0.001)))[0], C.SHORT)
        for a, b in (([row(1, 5.0)], [row(1, 5.0), row(2, -3.0)]), ([row(2, -3.0)], []), ([row(1, 5.0)], [row(1, -5.0)])):            # only one of the two lists shows it
            self.assertEqual(run(both(portfolio_items=a, position_records=b))[0], C.SHORT)

    def test_everything_unproven_is_unknown(self):
        ok = row(1, 5.0)
        for raw in (None, [], {}, both(snapshot_ready=False), both(snapshot_ready=1), both(portfolio_items=None), both(position_records=None), RuntimeError("x"), ConnectionError("DU1234567"),
                    both(row(None, 5.0)), both(row(0, 5.0)), both(row(True, 5.0)), both(row(1, None)), both(row(1, "5")), both(row(1, float("nan"))), both(row(1, True)), both(N(position=5.0)), both(ok, ok),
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
        looks = seq(([ACC], []), (["DU7654321"], []))                                              # another account at the second look
        self.assertEqual(C.check(lambda **k: R.make_ibkr_paper_positions_reader(health_checker=lambda: GOOD, **k), seq(both()), looks, lambda: True)[0], C.UNKNOWN)

    def test_the_question_for_orders_is_read_only_and_always_closed(self):
        import ib_insync
        kw = dict(host="127.0.0.1", port=4002, client_id=15, connect_timeout=3.0, api_timeout=4.0)
        for connect, answer, alive, want in ((None, [order()], True, 1), (None, (), True, 0), (None, None, True, None), (None, "x", True, None), (None, [], False, None), (TimeoutError("x"), [], True, "error"), (None, TimeoutError("x"), True, "error")):
            ib = unittest.mock.Mock(spec=ib_insync.IB)
            ib.connect.side_effect, ib.managedAccounts.return_value, ib.isConnected.return_value = connect, [ACC], alive
            ib.reqAllOpenOrders.side_effect = seq(answer)
            with unittest.mock.patch.object(ib_insync, "IB", return_value=ib):
                if want == "error":
                    self.assertRaises(TimeoutError, C.orders_of_gateway, **kw)
                else:
                    names, got = C.orders_of_gateway(**kw)
                    self.assertEqual((names, None if got is None else len(got)), ([ACC], want))
            ib.connect.assert_called_once_with("127.0.0.1", 4002, clientId=19, readonly=True, timeout=3.0)
            self.assertEqual(ib.RequestTimeout, 4.0)
            self.assertLessEqual({c[0] for c in ib.method_calls}, {"connect", "disconnect", "managedAccounts", "reqAllOpenOrders", "isConnected"})
            ib.disconnect.assert_called_once_with()

    def test_every_working_order_stops_the_acceptance(self):
        long10 = both(row(1, 10.0))
        self.assertEqual(run(long10, orders=(order("SELL"), order("BUY"))), (C.ORDERS, ["positions: 1", "short positions: 0", "working orders: 2, of them to sell or unclear: 1"]))
        self.assertEqual(run(both(), orders=(order("BUY"),))[1][2], "working orders: 1, of them to sell or unclear: 0")
        self.assertIn("working orders: 3, of them to sell or unclear: 3", run(both(), orders=(order(None), N(), None))[1])
        for o in (order("BUY"), order("SELL"), order(None), N(), None):
            self.assertEqual(run(long10, orders=(o,))[0], C.ORDERS)
            self.assertEqual(run(long10, orders=(), later=(o,))[0], C.ORDERS)                      # it came while the check was running
            self.assertEqual(run(long10, orders=(o,), later=())[0], C.ORDERS)                      # it went away: filled, perhaps
        self.assertEqual(run(both(row(1, -10.0)), orders=(order(),))[0], C.SHORT)
        self.assertEqual(run(both(row(1, None)), orders=(order(),))[0], C.UNKNOWN)
        for a, b in ((None, ()), ((), None), (None, None)):
            looks = seq(([ACC], a if a is None else []), ([ACC], b if b is None else []))
            self.assertEqual(C.check(lambda **k: R.make_ibkr_paper_positions_reader(health_checker=lambda: GOOD, **k), seq(both()), looks, lambda: True)[0], C.UNKNOWN)

    def test_a_position_that_changes_meanwhile(self):
        """An order that is placed and filled between the two looks at the orders shows only here."""
        self.assertEqual(run(both(), again=both(row(1, -10.0)))[0], C.SHORT)
        self.assertEqual(run(both(row(1, -10.0)), again=both())[0], C.SHORT)
        for again in (both(row(1, 5.0)), both(snapshot_ready=False), {}, ConnectionError("x"), both(row(1, 10.0), row(2, 1.0)), both(portfolio_items=[row(1, 10.0)], position_records=[])):
            self.assertEqual(run(both(row(1, 10.0)), again=again)[0], C.UNKNOWN, again)

    def test_nobody_may_be_able_to_send(self):
        code, lines = run(both(), off=(False,))
        self.assertEqual((code, "Nothing was connected" in lines[0]), (C.UNKNOWN, True))
        for off in ((True, False), (True, OSError("x")), (OSError("x"),), (None,), (1,)):
            self.assertEqual(run(both(), off=off)[0], C.UNKNOWN, off)
        self.assertEqual(run(both(row(1, -5.0)), off=(True, False))[0], C.SHORT)

    def test_what_systemd_must_say(self):
        def says(*texts, rc=0):
            left = list(texts)
            with unittest.mock.patch.object(C.subprocess, "run", side_effect=lambda *a, **k: N(returncode=rc, stdout=left.pop(0) if len(left) > 1 else left[0])) as m:
                return C.senders_are_off(), [c.args[0] for c in m.call_args_list]
        off, gone = "LoadState=loaded\nActiveState=inactive\n", "LoadState=not-found\nActiveState=inactive\n"
        got, asked = says(off, gone, off)
        self.assertEqual((got, [a[2] for a in asked]), (True, list(C.SENDERS)))
        self.assertTrue(all(a[:2] == ["systemctl", "show"] for a in asked))
        for bad in ("LoadState=loaded\nActiveState=active\n", "LoadState=loaded\nActiveState=activating\n", "LoadState=loaded\nActiveState=failed\n", "LoadState=masked\nActiveState=inactive\n", "", "ActiveState=inactive\n"):
            for place in range(3):
                self.assertFalse(says(*[bad if i == place else off for i in range(3)])[0], (bad, place))
        self.assertFalse(says(off, rc=1)[0])

    def test_a_row_that_the_reader_skips_is_noticed_here(self):
        """The reader compares symbols and leaves out what it cannot read. A broken row in the second list would pass there."""
        raw = both(portfolio_items=[row(1, 5.0)], position_records=[row(1, 5.0), N(contract=N(conId=2, symbol=None), position=-3.0, account=ACC)])
        self.assertEqual(len(R.make_ibkr_paper_positions_reader(health_checker=lambda: GOOD, ib_session_factory=lambda **k: raw)()), 1)
        self.assertEqual(run(raw)[0], C.SHORT)
        raw["position_records"][1].position = None
        self.assertEqual(run(raw)[0], C.UNKNOWN)

    def test_read_once(self):
        look = seq(([ACC], []))
        self.assertEqual(C.check(lambda **k: lambda: [], seq(both()), look, lambda: True)[0], C.UNKNOWN)
        self.assertEqual(C.check(lambda ib_session_factory: lambda: [ib_session_factory(), ib_session_factory()] and [], seq(both()), look, lambda: True)[0], C.UNKNOWN)


class Signed(unittest.TestCase):
    """Real keys and real signatures, made here with ``ssh-keygen``."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.keys = {}
        for who in ("operator", "assistant"):
            p = Path(cls.tmp.name) / who
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(p)], check=True, stdin=subprocess.DEVNULL)
            cls.keys[who] = " ".join(p.with_suffix(".pub").read_text().split()[:2])

    def setUp(self):
        self.a = C.approval_module()
        self.a.OPERATOR_KEY = self.keys["operator"]
        self.d = Path(tempfile.mkdtemp(dir=self.tmp.name))
        self.now = datetime.now(timezone.utc)

    def at(self, minutes):
        return (self.now + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def approval(self, who="operator", step="paper_short_check", number="2027-01-08-a", start=-5, end=60, subject=None, namespace="algo-trader-approval", change=None):
        p = self.d / "approval.txt"
        p.write_bytes(self.a.text(step, number, self.at(start), self.at(end), subject or C.subject()).encode())
        (self.d / "approval.txt.sig").unlink(missing_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(Path(self.tmp.name) / who), "-n", namespace, str(p)], check=True, stdin=subprocess.DEVNULL, capture_output=True)
        if change:
            p.write_bytes(change(p.read_bytes()))
        return str(p)

    def ask(self, path, **kw):
        return self.a.check(path, **dict(dict(step="paper_short_check", subject=C.subject()), **kw))


class Approval(Signed):
    def refused(self, why, path, **kw):
        with self.assertRaisesRegex(self.a.NotApproved, why):
            self.ask(path, **kw)

    def test_the_operators_signature_for_exactly_this(self):
        self.assertEqual(self.ask(self.approval()), "2027-01-08-a")
        import hashlib
        for name in ("paper_short_check.py", "operator_approval.py"):                              # both files, as they are on the disk
            self.assertEqual(C.subject()["sha256-" + name], hashlib.sha256(FILE.with_name(name).read_bytes()).hexdigest())

    def test_everything_else_is_refused(self):
        self.refused("not the operator's", self.approval(who="assistant"))
        self.refused("not the operator's", self.approval(namespace="file"))
        self.refused("not the operator's", self.approval(change=lambda b: b.replace(b"2027-01-08-a", b"2027-01-08-b")))
        self.refused("not the operator's", self.approval(change=lambda b: b.replace(self.at(60).encode(), self.at(61).encode())))
        self.refused("something else", self.approval(step="paper_gateway_start"))
        self.refused("something else", self.approval(subject=dict(C.subject(), account="ibkr_live")))
        self.refused("something else", self.approval(subject=dict(C.subject(), **{"sha256-paper_short_check.py": "0" * 64})))
        self.refused("something else", self.approval(change=lambda b: b + b"and everything else\n"))
        self.refused("not complete", self.approval(change=lambda b: b.replace(b"\n", b"\r\n")))
        for number in ("short", "2027.01.08", "a" * 41):
            self.refused("not complete", self.approval(number=number))
        self.refused("not complete", self.approval(change=lambda b: b""))
        for start, end in ((1, 60), (-60, -1), (-5, 48 * 60), (-1, -2)):
            self.refused("not valid now", self.approval(start=start, end=end))
        self.assertEqual(self.ask(self.approval(start=-5, end=48 * 60 - 5)), "2027-01-08-a")

    def test_missing_or_broken_files(self):
        p = self.approval()
        for bad in ("", None, "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-1", str(self.d), str(self.d / "nothing")):
            self.refused("missing", bad)
        Path(p + ".sig").write_text("-----BEGIN SSH SIGNATURE-----\n")
        self.refused("not the operator's", p)
        Path(p + ".sig").write_bytes(b"x" * 10001)
        self.refused("too long", p)
        Path(p + ".sig").unlink()
        self.refused("missing", p)
        self.approval()
        self.a.TOOL = "/nonexistent"
        self.refused("could not be checked", p)

    def test_without_a_key_everything_is_refused(self):
        p = self.approval()
        for key in ("", "ssh-ed25519 AAAA", self.keys["operator"] + "\n" + self.keys["assistant"], "ssh-rsa " + "A" * 68, self.keys["operator"] + " x"):
            self.a.OPERATOR_KEY = key
            self.refused("no key of the operator", p)

    def test_the_published_file_holds_the_operators_key_and_trusts_nobody_else(self):
        import base64
        import hashlib
        m = C.approval_module()
        b = base64.b64decode(m.OPERATOR_KEY.split()[1], validate=True)
        self.assertRegex(m.OPERATOR_KEY, r"\Assh-ed25519 [A-Za-z0-9+/]{68}\Z")                       # no comment: it would name a computer
        self.assertEqual("SHA256:" + base64.b64encode(hashlib.sha256(b).digest()).decode().rstrip("="), "SHA256:+m6WyHk9LbaFkdvNMBhDdGfbtLDRCUTTDwBnXfsTBms")
        for who in ("operator", "assistant"):                                                       # both are keys of these tests, not his
            self.a.OPERATOR_KEY = m.OPERATOR_KEY
            self.refused("the signature is not the operator's", self.approval(who))

    def test_nothing_unexpected_can_be_put_into_the_text(self):
        for kw in (dict(step="a\nb"), dict(number="a b"), dict(subject={"a": "b\nnumber: x"}), dict(subject={"A": "b"}), dict(subject={"a": ""}), dict(subject={"a": 1})):
            d = dict(dict(step="s", number="12345678", valid_from=self.at(0), valid_until=self.at(1), subject={}), **kw)
            self.assertRaises(self.a.NotApproved, self.a.text, d["step"], d["number"], d["valid_from"], d["valid_until"], d["subject"])

    def test_only_once(self):
        store = str(self.d / "deep" / "used")
        self.a.use_once(store, "2027-01-08-a")
        self.assertEqual(oct(os.stat(store).st_mode & 0o777), "0o700")
        with self.assertRaisesRegex(self.a.NotApproved, "used already"):
            self.a.use_once(store, "2027-01-08-a")
        self.a.use_once(store, "2027-01-08-b")
        with self.assertRaisesRegex(self.a.NotApproved, "could not be recorded"):
            self.a.use_once(os.path.join(store, "2027-01-08-a"), "x")


class Program(Signed):
    def main(self, raw=None, path=None, orders=(), key="operator"):
        """The program as it is started. Only the broker library, systemd and the operator's key are replaced."""
        import ib_insync
        ib = unittest.mock.Mock(spec=ib_insync.IB)
        ib.managedAccounts.return_value, ib.reqAllOpenOrders.return_value, ib.isConnected.return_value = [ACC], list(orders), True
        out, real = io.StringIO(), C.approval_module

        def with_key():
            m = real()
            m.OPERATOR_KEY = self.keys.get(key, "")
            return m
        with unittest.mock.patch.dict(os.environ, {C.APPROVAL: self.approval() if path is None else path}), contextlib.redirect_stdout(out), \
                unittest.mock.patch.object(R, "_read_portfolio_via_ib", side_effect=lambda **k: raw) as s, unittest.mock.patch.object(R, "_default_health_checker", return_value=GOOD), \
                unittest.mock.patch.object(ib_insync, "IB", return_value=ib), unittest.mock.patch.object(C, "APP", str(REPO)), unittest.mock.patch("sys.path", list(sys.path)), \
                unittest.mock.patch.object(C, "approval_module", with_key), unittest.mock.patch.object(C, "USED", str(self.d / "used")), unittest.mock.patch.object(C, "senders_are_off", return_value=True):
            return C.main(), out.getvalue(), s.call_count + ib.connect.call_count

    def test_only_one_word_allows_the_acceptance(self):
        for raw, orders, code, words in ((both(row(1, 5.0)), (), 0, "NO SHORT POSITION AND NO WORKING ORDER"), (both(row(1, -5.0)), (), 3, "SHORT POSITION FOUND. DO NOT ACCEPT"),
                                         (both(), (order(),), 4, "WORKING ORDERS FOUND. DO NOT ACCEPT"), (both(row(1, None)), (), 2, "UNKNOWN. DO NOT ACCEPT"), (None, (), 2, "UNKNOWN. DO NOT ACCEPT")):
            self.setUp()
            got, out, n = self.main(raw, orders=orders)
            self.assertEqual((got, words in out, n > 0, "may be accepted" in out), (code, True, True, code == 0), out)

    def test_without_the_signature_nothing_is_connected(self):
        for path in ("", "yes", "https://github.com/mikemitakidis/algotrading/issues/3#issuecomment-999999999999"):
            got, out, n = self.main(both(), path=path)
            self.assertEqual((got, n, "REFUSED" in out), (2, 0, True))
        for who, key in (("assistant", "operator"), ("operator", "")):
            got, out, n = self.main(both(), path=self.approval(who=who), key=key)
            self.assertEqual((got, n, "REFUSED" in out), (2, 0, True))

    def test_one_approval_is_one_run(self):
        """Also if the first run found nothing out."""
        p = self.approval()
        self.assertEqual(self.main(None, path=p)[0], 2)
        got, out, n = self.main(both(), path=p)
        self.assertEqual((got, n, "used already" in out), (2, 0, True))

    def test_an_order_that_could_open_a_short_is_noticed(self):
        """No position, but an order to sell is waiting: a short position as soon as it is filled."""
        code, out, _ = self.main(both(), orders=[order()])
        self.assertEqual((code, "working orders: 1, of them to sell or unclear: 1" in out), (4, True))

    def test_nothing_private_is_printed(self):
        for raw in (both(row(765432, -123.0, symbol="SECRET")), both(portfolio_items=[row(765432, 123.0, symbol="SECRET")], position_records=[]), both(row(765432, 123.0, symbol="SECRET"), row(2, 1.0, account="U9"))):
            self.setUp()
            out = self.main(raw, orders=[order()])[1]
            self.assertIn("RESULT", out)
            self.assertNotRegex(out, r"SECRET|765432|123|DU\d|U9")
        self.setUp()
        with unittest.mock.patch.object(C, "check", side_effect=RuntimeError("DU1234567 SECRET")):
            got, out, _ = self.main(both())
        self.assertEqual((got, "SECRET" in out, "UNKNOWN. DO NOT ACCEPT" in out), (2, False, True))

    def test_it_can_only_read(self):
        src, helper = FILE.read_text(), FILE.with_name("operator_approval.py").read_text()
        self.assertNotRegex(src + helper, r"placeOrder|cancelOrder|reqGlobalCancel|os\.system|shell=True")
        self.assertNotRegex(src, r"open\([^)]*[\"'][wax]|write\(")
        self.assertEqual(re.findall(r'subprocess\.run\(\["(\w+)", "(\w+)"', src), [("systemctl", "show")])
        self.assertEqual((src.count("subprocess.run"), helper.count("subprocess.run")), (1, 1))
        self.assertTrue(re.search(r"readonly=True", (REPO / "bot/risk_authority/ibkr_paper_reader.py").read_text()))


if __name__ == "__main__":
    unittest.main()

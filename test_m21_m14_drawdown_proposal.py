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
ORDER = ("engine", "m14_drawdown")                          # the second one is written on top of the first
COPIED = ("_test_isolation.py", "_test_operator.py", "test_m14_f_preflight.py", Path(__file__).name)
IN_TREE = os.environ.get("M14_PROPOSAL_TREE") == str(REPO)
UTC = timezone.utc


def tree(patches=ORDER):
    """A copy of the program with the proposed patches, as far as they exist."""
    root = Path(tempfile.mkdtemp(prefix="m14_proposal_"))
    for d in ("bot", "tools", "dashboard"):
        shutil.copytree(REPO / d, root / d, ignore=shutil.ignore_patterns("__pycache__"))
    (root / "data").mkdir()
    for f in COPIED:
        shutil.copy(REPO / f, root / f)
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


class Gateway:
    """What ib_insync.IB would be. ``values``: the rows of the account."""
    account, currency, value, accounts, connected = "DUP623346", "USD", 100_000.0, None, []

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
        return [SimpleNamespace(tag="NetLiquidation", value=str(self.value), currency=self.currency, account=self.account)]

    def portfolio(self, account=""):
        return []

    def positions(self, account=""):
        return []


class _Inside(unittest.TestCase):
    def setUp(self):
        import test_m14_f_preflight as F
        from bot.broker_allocation import save_policy
        self.F = F
        fx = F._DB()
        self.addCleanup(fx.cleanup)
        self.db = fx.path
        self.gw = type("G", (Gateway,), {})
        ready = dict(ready_for_ibkr_trading=True, login_error_detected=False, mode="paper", expected_port=4002, status="ready")
        for p in (mock.patch("ib_insync.IB", self.gw), mock.patch("bot.gateway_health.assemble_health", lambda *a, **k: dict(ready))):
            p.start()
            self.addCleanup(p.stop)
        with fx.conn() as c:
            save_policy(c, F._valid_policy(**{"ibkr_paper.auto_trading_enabled": True, "ibkr_paper.auto_trading_enabled_until_utc": F._future_utc_iso(), "global.max_auto_trading_capital": 50_000.0}))

    def read(self, value=None, day=0, **gw):
        """One run of the real ingestion command. ``day``: -1 = yesterday."""
        from tools import ingest_exposure_state as T
        if value is not None:
            self.gw.value = value
        for k, v in gw.items():
            setattr(self.gw, k, v)
        with contextlib.redirect_stdout(io.StringIO()):
            return T.main(["--scope", "ibkr_paper", "--db", self.db, "--today", (datetime.now(UTC) + timedelta(days=day)).strftime("%Y-%m-%d")])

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
            ingest_once(c, scope="ibkr_paper", adapter=SimpleNamespace(name="ibkr_paper", read=lambda **k: BrokerPnLReading("ibkr_paper", now.strftime("%Y-%m-%d"), now.isoformat(), True, realised_pnl_usd=0.0, realised_daily_loss=0.0, quality=ReadingQuality.FRESH)))
            r = run_risk_preflight(c, broker_scope="ibkr_paper", request=self.F._request(amount_usd=100.0), current_authority=Authority.AUTO_ALLOWED)
        return ("allow" if r.allowed else "block"), tuple(r.reason_codes)


@unittest.skipUnless(IN_TREE, "only in the patched copy")
class InsideTheFinding(_Inside):
    def test_it(self):
        self.assertEqual(self.read(100_000.0, day=-1), 0)
        result, codes = self.ask_after(80_000.0)
        self.assertEqual((result, [c for c in codes if not c.startswith("drawdown_")]), ("block", []))


if __name__ == "__main__":
    unittest.main()

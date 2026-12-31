"""test_m21_r56_corrections.py: the eight findings of the review of #56 at 024f8af (31 December 2026, R56-1 to R56-8).

The first class shows each finding through interfaces that existed at 024f8af; there every one of these tests fails. The rest tests the
corrections. EVIDENCE CLASS: OFFLINE. No broker, no network, no VPS. Keys and signatures are made here and belong to nobody.
"""
from __future__ import annotations

import os
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import _test_isolation  # noqa: E402
_test_isolation.install()

import test_m14_f_preflight as F  # noqa: E402
import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
import test_m21_a50_corrections as A50  # noqa: E402
import test_m21_a50_protected_proposals as P  # noqa: E402
import test_m21_paper_h_day_rule as H  # noqa: E402

UTC = timezone.utc


class TheFindings(unittest.TestCase):
    def test_r56_1_trading_stays_stopped_after_a_recovery(self):
        h = D23.LoopHarness(self)
        candidates, h.candidates = h.candidates, []
        for value in (100_000.0, 60_000.0):
            A50.TheLoop.snapshot(self, h, value)
            h.tick(15)
        h.candidates = candidates
        for value in (95_000.0, 100_000.0, 250_000.0):                            # a recovery, a full one, a deposit
            A50.TheLoop.snapshot(self, h, value)
            h.loop = h.make_loop()                                                # and a restart each time
            r = h.tick(15)
            self.assertEqual((h.submits(), r["entry"]), (0, None), value)

    def test_r56_2_a_daily_loss_limit_of_zero_allows_no_trade(self):
        class Q(P._Engine):
            patched = True
            addClassCleanup = classmethod(lambda cls, *a: self.addCleanup(*a))
        Q.setUpClass()
        self.assertEqual(Q().ask(Q.SET)[0], "allow")
        self.assertEqual(Q().ask(dict(Q.SET, **{"ibkr.max_daily_loss": 0.0}), realised_daily_loss=0.0)[0], "block")

    def test_r56_3_without_a_known_gateway_zone_no_look_is_complete(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        noon = datetime(2027, 1, 20, 14, 45, tzinfo=UTC)                          # 23:45 in Tokyo; the next minutes cross midnight there only
        with mock.patch.dict(os.environ):
            os.environ.pop("IBKR_GATEWAY_TZ", None)
            self.assertFalse(a.lookup(noon, noon + timedelta(minutes=30)).complete)

    def test_r56_4_a_damaged_policy_is_not_replaced_by_the_page(self):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        q = Q()
        q.setUp()
        self.addCleanup(q.doCleanups)
        db = q.root / "data" / "signals.db"
        for broken in ("{not json", "[1]", "null"):
            db.unlink(missing_ok=True)
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE portfolio_risk_state (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)")
                c.execute("INSERT INTO portfolio_risk_state VALUES ('broker_allocation_policy', ?, '')", (broken,))
            with mock.patch.object(q.D, "DB_PATH", db):
                code, _ = q.post("/api/broker-allocation", dict(q.FORM))
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("SELECT value FROM portfolio_risk_state").fetchone()[0], broken)
            self.assertNotEqual(code, 200, broken)

    def test_r56_5_symbols_and_times_are_text_too(self):
        class Q(P._Dashboard, unittest.TestCase):
            patched = True
            runTest = None
        Q.setUpClass()
        self.addCleanup(Q.doClassCleanups)
        for raw in ("'+r.symbol+'", "' + s.symbol + '", "+ fir[k] +", "+ las[k] +", "r.timestamp.substring(0,19)+'"):
            self.assertFalse(raw in Q.D.HTML, raw)

    def test_r56_6_the_entry_cannot_be_filled_above_the_approved_amount(self):
        a = A50.Adapter("test_a_look_across_midnight_is_never_complete")
        b = a.adapter()
        b.submit_bracket(a.REQ)
        parent = a.w.placed[0] if a.w.placed else None
        self.assertTrue(parent is None or parent.orderType == "LMT", parent)

    def test_r56_7_limits_need_the_operators_signature(self):
        s = A50.SetLimits("test_only_the_five_numbers_change")
        s.setUp()
        self.addCleanup(s.doCleanups)
        try:
            rc = s.run_it("--write")[0]
        except SystemExit as exc:
            rc = exc.code
        self.assertEqual((rc, s.stored()), (2, None))

    def test_r56_7_absurd_limits_are_refused(self):
        g = A50.Limits("test_every_limit_must_be_there")
        self.addCleanup(g.doCleanups)
        g.setUp()
        ok, why, _ = g.ask(g.gate({"ibkr.max_auto_trading_capital": 9e8, "global.max_auto_trading_capital": 9e9}))
        self.assertFalse(ok, why)

    def test_r56_8_a_day_with_a_drawdown_stop_does_not_qualify(self):
        for reason in ("drawdown_limit:0.1000", "risk:risk_authority_block:drawdown_throttle_hit"):
            self.assertNotEqual(H.judge(cycles=H.cycles(reason=reason))["verdict"], H.R.QUALIFIES, reason)


if __name__ == "__main__":
    unittest.main()

"""test_m23_d08_fill_twin.py: D08, part 1. The quote at the moment of sending is kept, and the fills are compared with the assumed costs.

EVIDENCE CLASS: OFFLINE. Invented prices, a simulated broker, no network. Nothing here is a result about a market.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
import unittest
from pathlib import Path

import numpy as np

import _test_isolation  # noqa: E402
_test_isolation.install()
import test_m21_1extra_d2_3_learning_loop as D23  # noqa: E402
from bot.paper_loop_d2.broker_port import Quote  # noqa: E402
from research.evidence.costs import CostModel  # noqa: E402
from research.twin import fills as F  # noqa: E402

REPO = Path(__file__).resolve().parent


class TheRecord(unittest.TestCase):
    """What the order loop writes down since this change."""

    def quoted(self, h, bid=99.98, ask=100.02, price=100.0):
        h.broker.quote_override = lambda s, now: Quote(symbol=s, price=price, as_of_utc=now.isoformat(), delayed=False, source="ibkr:mdt=1", bid=bid, ask=ask)

    def details(self, h):
        with sqlite3.connect(h.db) as c:
            return [json.loads(x) for x, in c.execute("SELECT details_json FROM loop_cycles ORDER BY started_at_utc")]

    def test_the_quote_of_the_last_look_is_kept(self):
        h = D23.LoopHarness(self)
        looks = iter(((99.0, 99.2, 99.1), (99.98, 100.02, 100.0)))                # the price moved while the risk was being asked
        real = []

        def quote(s, now):
            bid, ask, px = next(looks)
            real.append(now.isoformat())
            h.clock.advance(1)
            return Quote(symbol=s, price=px, as_of_utc=now.isoformat(), delayed=False, source="ibkr:mdt=1", bid=bid, ask=ask)
        h.broker.quote_override = quote
        self.assertIsNotNone(h.tick()["entry"])
        self.assertEqual(self.details(h)[0]["quote_at_send"], {"symbol": "AAA", "price": 100.0, "bid": 99.98, "ask": 100.02, "as_of_utc": real[1], "source": "ibkr:mdt=1"})

    def test_it_decides_nothing(self):
        """No bid, no ask, nonsense in them: the order goes as before and the side is unknown."""
        for bid, ask in ((None, None), (float("nan"), 100.02), (-1.0, True), ("x", 0.0)):
            h = D23.LoopHarness(self)
            self.quoted(h, bid, ask)
            self.assertEqual((h.tick()["entry"] is not None, h.submits()), (True, 1), (bid, ask))
            q = self.details(h)[0]["quote_at_send"]
            self.assertEqual((q["bid"], q["ask"]), (None, 100.02 if ask == 100.02 else None))

    def test_without_an_order_nothing_is_kept(self):
        h = D23.LoopHarness(self)
        self.quoted(h)
        h.risk = (False, "no", None)
        h.tick()
        self.assertIsNone(self.details(h)[0]["quote_at_send"])

    def test_from_the_loop_to_the_report(self):
        h = D23.LoopHarness(self, once=True)
        self.quoted(h)
        h.tick()
        h.tick(15)
        h.prices["AAA"] = h.orders()[0]["take_profit"] + 1.0
        for _ in range(4):
            h.tick(15)
        self.assertEqual([o["state"] for o in h.orders()], ["CLOSED"])
        self.assertEqual(F.read(h.db), {"trades": [], "left_out": {"not_the_paper_account": 1}})          # a simulated trade is never taken for one
        with sqlite3.connect(h.db) as c:
            c.execute("UPDATE loop_orders SET data_source='ibkr_paper'")
        before = hashlib.sha256(Path(h.db).read_bytes()).hexdigest()
        t, = F.read(h.db)["trades"]
        self.assertEqual(hashlib.sha256(Path(h.db).read_bytes()).hexdigest(), before)
        o, = h.orders()
        self.assertAlmostEqual(t["entry"], (o["entry_fill_price"] - 100.0) / 100.0 * 1e4)
        self.assertAlmostEqual(t["half_spread_bps"], 2.0)
        self.assertEqual((t["exit_leg"], t["qty"]), ("take_profit", o["qty"]))
        self.assertAlmostEqual(t["fees"], o["entry_fees"] + o["exit_fees"])


def order(n=0, **kw):
    return dict(dict(client_ref="k%d|AAA" % n, cycle_key="k%d" % n, symbol="AAA", direction="long", qty=1.0, entry_ref_price=100.0, stop_loss=95.0, take_profit=110.0, state="CLOSED", data_source="ibkr_paper",
                     planned_at_utc="2027-01-19T15:00:00+00:00", entry_fill_price=100.05, exit_fill_price=110.0, exit_reason="take_profit", entry_fees=1.0, exit_fees=1.0), **kw)


def details(bid=99.98, ask=100.02, symbol="AAA"):
    return json.dumps({"quote_at_send": {"symbol": symbol, "price": 100.0, "bid": bid, "ask": ask}})


class OneTrade(unittest.TestCase):
    def test_each_number(self):
        t = F.trade(order(entry_ref_price=99.0), details())
        self.assertAlmostEqual(t["entry"], 5.0)                                     # 0.05 above the middle of 100
        self.assertAlmostEqual(t["drift"], 1.0 / 99.0 * 1e4)                        # waiting, not the broker
        self.assertAlmostEqual(t["exit"], 0.0)
        self.assertAlmostEqual(F.trade(order(exit_reason="stop_loss", exit_fill_price=94.905), details())["exit"], 10.0)
        self.assertAlmostEqual(F.trade(order(exit_fill_price=110.11), details())["exit"], -10.0)               # better than the limit

    def test_unknown_stays_unknown(self):
        for d in (None, "", "{", "[]", "{}", '{"quote_at_send": null}', details(None), details(ask=None), details(bid=100.1), details(symbol="BBB"), details(bid=0), details(ask="100")):
            t = F.trade(order(), d)
            self.assertEqual((t["entry"], t["drift"], t["half_spread_bps"]), (None, None, None), d)
            self.assertIsNotNone(t["exit"])
        for why in ("time_stop", "manual", "unclassified_exit", None):
            self.assertEqual((F.trade(order(exit_reason=why), details())["exit_leg"], F.trade(order(exit_reason=why), details())["exit"]), (None, None))
        self.assertIsNone(F.trade(order(exit_fees=None), details())["fees"])
        self.assertEqual(F.trade(order(exit_fees=0.0), details())["fees"], 1.0)     # reported as 0 is known


class TheReport(unittest.TestCase):
    def sample(self, cost, n=60, days=20, noise=3.0, seed=1, leg="take_profit", exit_cost=0.0):
        rng, out = np.random.default_rng(seed), []
        for i in range(n):
            px = 100.0 * (1 + (cost + noise * rng.standard_normal()) / 1e4)
            stop = {"exit_reason": "stop_loss", "exit_fill_price": 95.0 * (1 - (exit_cost + noise * rng.standard_normal()) / 1e4)}
            out.append(F.trade(order(i, entry_fill_price=px, planned_at_utc="2027-02-%02dT15:00:00+00:00" % (1 + i % days), **(stop if leg == "stop_loss" else {})), details()))
        return {"trades": out, "left_out": {}}

    def test_a_known_cost_is_found_again(self):
        for cost, want in ((1.0, F.NOT_WORSE), (5.1, F.UNDECIDED), (12.0, F.WORSE)):
            r = F.report(self.sample(cost))["legs"]["entry"]
            self.assertEqual(r["verdict"], want, r)
            self.assertLess(abs(r["mean_bps"] - cost), 1.5)
            self.assertEqual(r["assumed_bps"], 5.0)

    def test_an_average_alone_proves_nothing(self):
        a = np.r_[np.full(30, -2.0), np.full(30, 13.0)]                             # on average 5.5, above the 5 assumed
        r = F.judge(a, ["d%d" % (i // 4) for i in range(60)], 5.0)                   # good days and bad days
        self.assertEqual((r["mean_bps"] > 5.0, r["verdict"]), (True, F.UNDECIDED), r)

    def test_what_is_assumed_for_each_leg(self):
        self.assertEqual(F.assumed(CostModel()), {"entry": 5.0, "take_profit": 0.0, "stop_loss": 5.0})

    def test_a_good_entry_does_not_hide_a_bad_stop(self):
        r = F.report(self.sample(1.0, leg="stop_loss", exit_cost=40.0))
        self.assertEqual((r["legs"]["entry"]["verdict"], r["legs"]["stop_loss"]["verdict"], r["legs"]["take_profit"]["verdict"]), (F.NOT_WORSE, F.WORSE, F.TOO_FEW))
        self.assertNotIn("total", json.dumps(r))

    def test_few_trades_or_few_days_give_no_verdict(self):
        for n, days in ((29, 20), (60, 9), (0, 1)):
            r = F.report(self.sample(50.0, n=n, days=days))["legs"]["entry"]
            self.assertEqual((r["verdict"], r["interval_bps"], r["n"]), (F.TOO_FEW, None, n))

    def test_trades_of_one_day_are_not_independent(self):
        """Ten days, each with its own luck. 20 trades a day must not make that look certain."""
        luck = np.random.default_rng(5).normal(5.0, 12.0, 10)
        v, d = np.repeat(luck, 20), np.repeat(["d%d" % i for i in range(10)], 20)
        low, high = F._interval(v, list(d))
        self.assertGreater(high - low, 8.0)
        self.assertLess(3.92 * v.std() / np.sqrt(len(v)), 5.0)                      # what 200 independent trades would have claimed

    def test_everything_left_out_is_counted(self):
        s = self.sample(1.0, n=2)
        s["trades"] += [F.trade(order(70), None), F.trade(order(71, exit_reason="time_stop"), details()), F.trade(order(72, entry_fees=None), details())]
        s["left_out"] = {"not_finished:NEEDS_REVIEW": 1}
        r = F.report(s)
        self.assertEqual(r["left_out"], {"entry_without_a_quote": 1, "exit_without_a_price_of_its_own": 1, "fees_unknown": 1, "not_finished:NEEDS_REVIEW": 1})
        self.assertEqual((r["fees_usd"]["n"], r["fees_usd"]["reported"]), (4, 8.0))
        self.assertAlmostEqual(r["fees_usd"]["modelled"], 0.04)
        self.assertEqual(r["cannot_say"], list(F.LIMITS))

    def test_a_trade_counts_once(self):
        s = self.sample(1.0, n=2)
        with self.assertRaises(ValueError):
            F.report(dict(s, trades=s["trades"] * 2))

    def test_the_assumption_is_the_one_given(self):
        r = F.report(self.sample(12.0), CostModel(name="high", half_spread_bps=10.0, slippage_bps=10.0))
        self.assertEqual((r["legs"]["entry"]["verdict"], r["cost_model"], r["legs"]["entry"]["assumed_bps"]), (F.NOT_WORSE, "high", 20.0))


class Reading(unittest.TestCase):
    def db(self, *orders):
        h = D23.LoopHarness(self)
        with sqlite3.connect(h.db) as c:
            have = {r[1] for r in c.execute("PRAGMA table_info(loop_orders)")}
            for o in orders:
                row = {k: v for k, v in dict(o, updated_at_utc="t").items() if k in have}
                c.execute("INSERT INTO loop_orders (%s) VALUES (%s)" % (",".join(row), ",".join("?" * len(row))), list(row.values()))
        return h.db

    def test_who_is_left_out(self):
        p = self.db(order(1), order(2, symbol="BBB", state="OPEN"), order(3, state="NEEDS_REVIEW", symbol="CCC"), order(4, direction="short"), order(5, data_source="simulated"), order(6, state="REJECTED"))
        r = F.read(p)
        self.assertEqual([t["client_ref"] for t in r["trades"]], ["k1|AAA"])
        self.assertEqual(r["left_out"], {"not_finished:OPEN": 1, "not_finished:NEEDS_REVIEW": 1, "not_finished:REJECTED": 1, "not_a_purchase": 1, "not_the_paper_account": 1})

    def test_a_missing_journal_is_an_error_and_is_not_created(self):
        p = os.path.join(os.path.dirname(self.db()), "nothing.db")
        self.assertRaises(sqlite3.OperationalError, F.read, p)
        self.assertFalse(os.path.exists(p))

    def test_it_only_reads(self):
        src = (REPO / "research/twin/fills.py").read_text()
        self.assertIn("?mode=ro", src)
        self.assertNotRegex(src, r"(?i)\b(insert|update|delete|create|drop|commit)\b\s")
        names = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
        self.assertFalse({n for n in names if n.startswith(("bot", "tools", "ib_insync", "requests", "urllib"))})


if __name__ == "__main__":
    unittest.main()

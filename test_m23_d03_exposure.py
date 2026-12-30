"""test_m23_d03_exposure.py: M23 D03, the portfolio seen as one bet. SHADOW ONLY.

EVIDENCE CLASS: SYNTHETIC. No broker, no network, no real position.
"""
from __future__ import annotations

import ast
import unittest
from datetime import date, timedelta
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from research.portfolio import exposure as X  # noqa: E402
from research.portfolio.exposure import BREACH, OK, UNKNOWN, Item, Limits  # noqa: E402

REPO = Path(__file__).resolve().parent
DAYS = [d.date() for d in pd.bdate_range("2026-06-01", "2026-12-30")]
AS_OF = DAYS[-1]
G = np.random.default_rng(5)
MKT = G.normal(0.0003, 0.01, len(DAYS))


def path(r):
    return 100 * np.cumprod(1 + r)


CLOSES = pd.DataFrame({"SPY": path(MKT), "AAA": path(1.5 * MKT + G.normal(0, 0.002, len(DAYS))), "AAB": path(1.4 * MKT + G.normal(0, 0.002, len(DAYS))),
                       "IND": path(G.normal(0, 0.012, len(DAYS))), "EUR1": path(G.normal(0, 0.01, len(DAYS)))}, index=DAYS)
META = {"SPY": dict(sector="Fund", country="US"), "AAA": dict(sector="Tech", country="US"), "AAB": dict(sector="Tech", country="US"), "IND": dict(sector="Energy", country="US"), "EUR1": dict(sector="Banks", country="DE")}
VOL = {k: 1e6 for k in META}
WIDE = Limits(gross=9, one_symbol=9, one_sector=9, one_country=9, foreign_currency=9, one_group=9, beta=9, bad_day=9, stress=9, exit_days=9)


def pos(symbol, share, broker="ibkr_paper", strategy="s1", price=100.0, **kw):
    return Item(broker, strategy, symbol, share * 10000.0 / price, price, **kw)


def rep(items, equity=10000.0, **kw):
    d = dict(as_of=AS_OF, closes=CLOSES, meta=META, fx={"EUR": 1.0}, daily_volume=VOL)
    d.update(kw)
    return X.report(items, equity, **d)


class Known(unittest.TestCase):
    def test_a_small_mixed_portfolio(self):
        r = rep([pos("AAA", 0.05), pos("IND", 0.08), pos("EUR1", 0.05, currency="EUR")])
        self.assertEqual((r["status"], r["unknown"], set(r["checks"].values())), (OK, [], {OK}))
        self.assertAlmostEqual(r["gross"], 0.18)
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["sector"].items()}, {"Tech": 0.05, "Energy": 0.08, "Banks": 0.05})
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["currency"].items()}, {"USD": 0.13, "EUR": 0.05})

    def test_foreign_money_is_converted(self):
        r = rep([pos("EUR1", 0.05, currency="EUR")], fx={"EUR": 1.2})
        self.assertAlmostEqual(r["gross"], 0.06)

    def test_an_empty_portfolio_is_known_to_be_empty(self):
        r = rep([])
        self.assertEqual((r["status"], r["gross"], set(r["checks"].values())), (OK, 0, {OK}))

    def test_the_same_company_at_two_brokers_is_one_position(self):
        r = rep([pos("AAA", 0.06), pos("AAA", 0.06, broker="etoro", strategy="s2")])
        self.assertAlmostEqual(r["symbols"]["AAA"], 0.12)
        self.assertEqual(r["checks"]["one_symbol"], BREACH)
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["broker"].items()}, {"ibkr_paper": 0.06, "etoro": 0.06})
        self.assertAlmostEqual(rep([pos("AAA", 0.06), pos("AAA", -0.06, broker="etoro")])["gross"], 0.0)

    def test_open_orders_count_where_they_hurt(self):
        self.assertAlmostEqual(rep([pos("AAA", 0.06), pos("AAA", 0.05, is_order=True)])["symbols"]["AAA"], 0.11)
        self.assertAlmostEqual(rep([pos("AAA", 0.06), pos("AAA", -0.06, is_order=True)])["symbols"]["AAA"], 0.06)           # a sell order protects nothing yet
        self.assertAlmostEqual(rep([pos("AAA", 0.02), pos("AAA", -0.09, is_order=True)])["symbols"]["AAA"], -0.07)          # it would turn the position round
        self.assertAlmostEqual(rep([pos("AAA", 0.05, is_order=True), pos("AAA", -0.04, is_order=True)])["symbols"]["AAA"], 0.05)
        self.assertAlmostEqual(rep([pos("AAA", 0.05, is_order=True)])["gross"], 0.05)
        self.assertEqual(rep([pos("AAA", 0.05, is_order=True)])["exit_days"], {})

    def test_every_limit_can_break(self):
        base = [pos("AAA", 0.05)]
        self.assertEqual(rep(base)["status"], OK)
        for name, items, kw in (("gross", [pos("AAA", 1.2)], {}), ("one_symbol", [pos("AAA", 0.11)], {}), ("one_sector", [pos("AAA", 0.16), pos("AAB", 0.16)], {}), ("one_country", [pos("AAA", 0.6), pos("IND", 0.5)], {}),
                                ("foreign_currency", [pos("EUR1", 0.31, currency="EUR")], {}), ("one_group", [pos("AAA", 0.13), pos("AAB", 0.13)], {}), ("beta", [pos("AAA", 0.8)], {}), ("bad_day", [pos("AAA", 1.2)], {}),
                                ("stress", [pos("AAA", 1.0), pos("IND", -1.0)], {}), ("exit_days", base, dict(daily_volume={"AAA": 10.0}))):
            r = rep(items, **kw)
            self.assertEqual((r["checks"][name], r["status"]), (BREACH, BREACH), name)
            only = dict(vars(WIDE), **{name: getattr(Limits(), name)})
            r = rep(items, limits=Limits(**only), **kw)
            self.assertEqual([k for k, v in r["checks"].items() if v == BREACH], [name])

    def test_twins_are_one_bet_and_a_hedge_is_not(self):
        gs = [g["symbols"] for g in rep([pos("AAA", 0.05), pos("AAB", 0.04), pos("IND", 0.05)])["groups"]]
        self.assertEqual(gs, [["AAA", "AAB"], ["IND"]])
        gs = [g["symbols"] for g in rep([pos("AAA", 0.05), pos("AAB", -0.04), pos("IND", 0.05)])["groups"]]
        self.assertEqual(sorted(gs), [["AAA"], ["AAB"], ["IND"]])
        gs = [g["symbols"] for g in rep([pos("AAA", -0.05), pos("AAB", -0.04)])["groups"]]
        self.assertEqual(gs, [["AAA", "AAB"]])
        flat = CLOSES.assign(IND=100.0)
        self.assertEqual([g["symbols"] for g in rep([pos("AAA", 0.05), pos("IND", 0.05)], closes=flat)["groups"]], [["AAA", "IND"]])       # no movement, no knowledge

    def test_the_numbers(self):
        r = rep([pos("SPY", 0.5)])
        self.assertAlmostEqual(r["beta"], 0.5)
        self.assertAlmostEqual(r["stress_market"], 0.05)
        x = CLOSES["SPY"].iloc[-121:].pct_change().dropna().to_numpy() * 0.5
        self.assertAlmostEqual(r["volatility"], float(np.std(x, ddof=1)))
        self.assertAlmostEqual(r["bad_day"], float(-np.sort(x)[:6].mean()))
        self.assertAlmostEqual(r["stress_all_against"], 3 * float(np.std(x, ddof=1)))
        self.assertAlmostEqual(rep([pos("SPY", -0.5)])["stress_market"], 0.05)                                       # a short loses when the market rises
        h = rep([pos("AAA", 0.5), pos("AAB", -0.5)])
        self.assertLess(h["volatility"], 0.2 * rep([pos("AAA", 0.5), pos("AAB", 0.5)])["volatility"])
        self.assertGreater(h["stress_all_against"], 0.02)                                                            # the hedge is not trusted in a crisis
        self.assertAlmostEqual(rep([pos("AAA", 0.05)], daily_volume={"AAA": 100.0})["exit_days"]["AAA"], 0.5)


class NotKnown(unittest.TestCase):
    def check(self, r, word, *names, status=UNKNOWN):
        self.assertEqual(r["status"], status, r["checks"])
        self.assertTrue(any(word in u for u in r["unknown"]), r["unknown"])
        for n in names:
            self.assertEqual(r["checks"][n], UNKNOWN, n)

    def test_no_positions_or_no_equity(self):
        for items, eq in ((None, 10000.0), ([], None), ([], 0.0), ([], -1.0), ([], float("nan")), ([], True), ([], "10000")):
            self.assertEqual(rep(items, eq)["status"], UNKNOWN)

    def test_a_position_without_a_value(self):
        for bad in (dict(price=None), dict(price=0.0), dict(price=float("nan")), dict(currency="CHF"), dict(currency="GBP")):
            i = Item(**dict(dict(broker="b", strategy="s", symbol="IND", qty=1.0, price=100.0), **bad))
            r = rep([pos("AAA", 0.05), i], fx={"EUR": 1.0, "GBP": float("nan")})
            self.check(r, "the value of IND", *r["checks"])
        r = rep([pos("AAA", 0.2), Item("b", "s", "IND", 1.0, None)])
        self.check(r, "the value of IND", "gross", status=BREACH)                                                    # the known part is too large already
        self.assertEqual(r["checks"]["one_symbol"], BREACH)
        self.check(rep([Item("b", "s", "IND", float("nan"), 1.0)]), "the value of IND")

    def test_an_unknown_sector_may_be_the_largest_one(self):
        meta = dict(META, IND={})
        r = rep([pos("AAA", 0.05), pos("AAB", 0.05), pos("IND", 0.08)], meta=meta)
        self.assertEqual((r["checks"]["one_sector"], r["status"]), (OK, OK))                                         # even together below 30%
        self.assertIn("the sector of IND", r["unknown"])
        lim = Limits(**dict(vars(WIDE), one_sector=0.15))
        self.check(rep([pos("AAA", 0.05), pos("AAB", 0.05), pos("IND", 0.08)], meta=meta, limits=lim), "the sector of IND", "one_sector")
        self.assertEqual(rep([pos("AAA", 0.08), pos("AAB", 0.08), pos("IND", 0.08)], meta=meta, limits=lim)["checks"]["one_sector"], BREACH)
        self.check(rep([pos("IND", 0.08)], meta={}, limits=Limits(**dict(vars(WIDE), one_country=0.05))), "the country of IND", "one_country")

    def test_missing_stale_or_broken_history(self):
        last = CLOSES.copy()
        last.loc[AS_OF, "IND"] = np.nan
        neg = CLOSES.copy()
        neg.loc[DAYS[-3], "IND"] = -1.0
        for closes in (CLOSES.drop(columns="IND"), last, neg, CLOSES.assign(IND=CLOSES["IND"].where([d > DAYS[-50] for d in DAYS]))):
            r = rep([pos("AAA", 0.05), pos("IND", 0.05)], closes=closes)
            self.check(r, "the price history of IND", "beta", "bad_day", "stress")
            self.assertAlmostEqual(r["without_history"], 0.05)
            self.assertAlmostEqual(r["gross"], 0.10)                                                                 # it still counts
        r = rep([pos("AAA", 0.05)], as_of=AS_OF + timedelta(days=6))
        self.check(r, "the price history of AAA", "beta", "one_group")
        self.assertEqual(rep([pos("AAA", 0.05)], as_of=AS_OF + timedelta(days=5))["status"], OK)
        other = CLOSES.copy()                                                                                         # each long enough, but hardly ever on the same days
        for x, gone in (("AAA", (1, 2, 3)), ("IND", (5, 6, 7))):
            other.loc[[d for k, d in enumerate(DAYS[::-1]) if k % 8 in gone], x] = np.nan
            self.assertEqual(rep([pos(x, 0.05)], closes=other)["unknown"], [])
        self.check(rep([pos("AAA", 0.05), pos("IND", 0.05)], closes=other), "the price history of AAA", "beta", "bad_day", "stress", "one_group")

    def test_without_the_market_there_is_no_beta(self):
        self.check(rep([pos("AAA", 0.05)], closes=CLOSES.drop(columns="SPY")), "the price history of SPY", "beta", "stress")
        self.assertEqual(rep([pos("AAA", 0.05)], closes=CLOSES.assign(SPY=100.0))["checks"]["beta"], UNKNOWN)

    def test_a_part_without_history_could_be_the_hedge(self):
        r = rep([pos("AAA", 0.9), pos("AAB", -0.9)], closes=CLOSES.drop(columns="AAB"), limits=Limits(**dict(vars(WIDE), beta=0.5, bad_day=0.001)))
        self.assertEqual((r["checks"]["beta"], r["checks"]["bad_day"]), (UNKNOWN, UNKNOWN))
        r = rep([pos("AAA", 0.05), pos("IND", 0.22)], closes=CLOSES.drop(columns="IND"), limits=Limits(**dict(vars(WIDE), one_group=0.25)))
        self.assertEqual(r["checks"]["one_group"], UNKNOWN)                                                            # it might belong to the largest group

    def test_missing_volume(self):
        for v in ({}, {"AAA": 0.0}, {"AAA": float("nan")}):
            self.check(rep([pos("AAA", 0.05)], daily_volume=v), "the trading volume of AAA", "exit_days")

    def test_nothing_after_the_day_is_used(self):
        d = DAYS[-20]
        a = rep([pos("AAA", 0.05), pos("IND", 0.05)], as_of=d)
        later = CLOSES.copy()
        later.loc[[x > d for x in DAYS]] = 1e6
        self.assertEqual(rep([pos("AAA", 0.05), pos("IND", 0.05)], as_of=d, closes=later), a)
        self.assertEqual(rep([pos("AAA", 0.05), pos("IND", 0.05)], as_of=d, closes=CLOSES.iloc[:-19]), a)
        with self.assertRaises(ValueError):
            rep([pos("AAA", 0.05)], closes=CLOSES.iloc[::-1])
        with self.assertRaises(ValueError):
            rep([pos("AAA", 0.05)], closes=pd.concat([CLOSES, CLOSES.tail(1)]))


class ShadowOnly(unittest.TestCase):
    def test_nothing_uses_it_and_it_can_do_nothing(self):
        src = (REPO / "research/portfolio/exposure.py").read_text()
        mods = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(mods, {"__future__", "math", "dataclasses", "datetime", "typing", "numpy", "pandas"})
        self.assertNotRegex(src, r"open\(|write|environ|sqlite|connect")
        users = [p for r in ("bot", "tools", "dashboard") for p in (REPO / r).rglob("*.py") if "research.portfolio" in p.read_text(errors="replace")]
        self.assertEqual(users, [])


if __name__ == "__main__":
    unittest.main()

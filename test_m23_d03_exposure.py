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
from research.portfolio.combine import BY_HAND, NO_STRATEGY, combine  # noqa: E402
from research.portfolio.exposure import BREACH, OK, UNKNOWN, Item, Limits  # noqa: E402
from research.portfolio.identity import IdentityMap, Listing, broker_number, isin_ok, valid  # noqa: E402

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
WIDE = Limits(gross=9, one_symbol=9, one_sector=9, one_country=9, foreign_currency=9, one_group=9, direction_group=9, beta=9, bad_day=9, stress=9, exit_days=9)


def isin(body):
    return next(body + str(k) for k in range(10) if isin_ok(body + str(k)))


ISIN = dict({x: isin("ZZ" + x.rjust(9, "0")) for x in ("AAA", "AAB", "IND", "EUR1", "TWIN")}, SPY="US78462F1030")        # invented, only SPY is real
ID = {x: "%s@%s" % (v, "ARCX" if x == "SPY" else "XTST") for x, v in ISIN.items()}


def pos(symbol, share, broker="ibkr_paper", strategy="s1", price=100.0, instrument="proven", **kw):
    return Item(broker, strategy, symbol, share * 10000.0 / price, price, instrument=ID.get(symbol) if instrument == "proven" else instrument, **kw)


def rep(items, equity=10000.0, **kw):
    """The report works with proven identities; here they are translated so that a person can read the test."""
    d = dict(as_of=AS_OF, closes=CLOSES, meta=META, fx={"EUR": 1.0}, daily_volume=VOL)
    d.update(kw)
    d.update(closes=d["closes"].rename(columns=ID), meta={ID[k]: v for k, v in d["meta"].items()}, daily_volume={ID[k]: v for k, v in d["daily_volume"].items()})
    out = X.report(items, equity, **d)
    back = {v: k for k, v in ID.items()}
    for k in ("symbols", "gross_by_symbol", "exit_days"):
        if k in out:
            out[k] = {back.get(x, x): v for x, v in out[k].items()}
    for k in ("groups", "clusters"):
        out[k] = out.get(k) and [dict(g, symbols=sorted(back[x] for x in g["symbols"])) for g in out[k]]
    for x, name in back.items():
        out["unknown"] = [u.replace(" (%s)" % x, "").replace(x, name) for u in out["unknown"]]
    if out["status"] == OK or "gross" in out:                                       # always true, whatever the test is about
        for k, v in out["shares_by"].items():
            assert abs(sum(v.values()) - out["gross"]) < 1e-9, (k, v, out["gross"])
        assert out["gross"] >= abs(out["net"]) - 1e-9
    return out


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
                                ("foreign_currency", [pos("EUR1", 0.31, currency="EUR")], {}), ("one_group", [pos("AAA", 0.16), pos("AAB", -0.16)], {}), ("direction_group", [pos("AAA", 0.13), pos("AAB", 0.13)], {}), ("beta", [pos("AAA", 0.8)], {}), ("bad_day", [pos("AAA", 1.2)], {}),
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


class Review30December(unittest.TestCase):
    """The two findings of the independent review of 30 December, and what belongs to them."""

    def test_long_here_and_short_there_is_not_nothing(self):
        r = rep([pos("AAA", 0.5), pos("AAA", -0.5, broker="etoro")])
        self.assertAlmostEqual(r["gross"], 1.0)
        self.assertAlmostEqual(r["net"], 0.0)
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["broker"].items()}, {"ibkr_paper": 0.5, "etoro": 0.5})
        self.assertEqual(r["checks"]["one_symbol"], BREACH)

    def test_size_uses_gross_and_direction_uses_net(self):
        r = rep([pos("AAA", 0.5), pos("AAA", -0.5, broker="etoro")])
        self.assertEqual((r["symbols"], r["groups"]), ({}, []))
        self.assertAlmostEqual(r["gross_by_symbol"]["AAA"], 1.0)
        self.assertEqual({k for k, v in r["checks"].items() if v == BREACH}, {"one_symbol", "one_sector", "one_group"})                  # size
        self.assertAlmostEqual(r["stress_all_against"], rep([pos("AAA", 1.0)])["stress_all_against"])                        # a crisis is not trusted to spare the hedge
        self.assertEqual([r["checks"][k] for k in ("direction_group", "beta", "bad_day")], [OK] * 3)                               # no direction, no bet on the price
        self.assertEqual((r["beta"], r["bad_day"], r["volatility"]), (0.0, 0.0, 0.0))
        self.assertEqual(rep([pos("AAA", 0.5), pos("AAA", -0.5, broker="etoro")], limits=Limits(**dict(vars(WIDE), stress=0.01)))["checks"]["stress"], BREACH)
        self.assertAlmostEqual(r["exit_days"]["AAA"], 100 / 1e5)                                                             # both sides have to be closed
        r = rep([pos("AAA", 0.08), pos("AAA", -0.03, broker="etoro"), pos("AAB", 0.05)])
        self.assertEqual((round(r["gross"], 6), round(r["net"], 6), {k: round(v, 6) for k, v in r["symbols"].items()}), (0.16, 0.10, {"AAA": 0.05, "AAB": 0.05}))
        self.assertEqual([(g["symbols"], round(g["share"], 6), round(g["gross"], 6)) for g in r["groups"]], [(["AAA", "AAB"], 0.10, 0.16)])
        self.assertEqual(r["checks"]["one_symbol"], BREACH)
        self.assertAlmostEqual(rep([pos("AAA", 0.06), pos("AAA", -0.02, strategy="s2")])["gross"], 0.08)                     # two strategies against each other at one broker: never understated

    def test_a_group_can_be_too_large_without_any_direction(self):
        """Second review of 30 Dec: 50% long and 50% short of one paper, or of two twins, is 100% in one group. ``one_group`` is a limit on size."""
        for other in ("AAA", "AAB"):
            r = rep([pos("AAA", 0.5), pos(other, -0.5, broker="etoro")], limits=Limits(**dict(vars(WIDE), one_group=0.25, direction_group=0.25)))
            self.assertEqual((r["checks"]["one_group"], r["status"]), (BREACH, BREACH), other)
            self.assertEqual((r["checks"]["direction_group"], round(r["clusters"][0]["gross"], 6)), (OK if other == "AAA" else BREACH, 1.0))     # twins held against each other: two single bets of 50%

    def test_two_groups_for_two_dangers(self):
        r = rep([pos("AAA", 0.05), pos("AAB", -0.04), pos("IND", 0.03)])
        self.assertEqual([(c["symbols"], round(c["gross"], 6)) for c in r["clusters"]], [(["AAA", "AAB"], 0.09), (["IND"], 0.03)])
        self.assertEqual(sorted(g["symbols"] for g in r["groups"]), [["AAA"], ["AAB"], ["IND"]])
        r = rep([pos("AAA", 0.05), pos("IND", 0.20)], limits=Limits(**dict(vars(WIDE), one_group=0.15)))
        self.assertEqual(([c["symbols"] for c in r["clusters"]], r["checks"]["one_group"]), ([["IND"], ["AAA"]], BREACH))      # the largest group decides
        mirror = CLOSES.assign(IND=1e4 / CLOSES["AAA"])                                         # falls when AAA rises
        r = rep([pos("AAA", 0.05), pos("IND", 0.04)], closes=mirror)
        self.assertEqual(([c["symbols"] for c in r["clusters"]], sorted(g["symbols"] for g in r["groups"])), ([["AAA", "IND"]], [["AAA"], ["IND"]]))
        r = rep([pos("AAA", 0.05), pos("IND", -0.04)], closes=mirror)
        self.assertEqual([g["symbols"] for g in r["groups"]], [["AAA", "IND"]])                 # held so that both win together
        r = rep([pos("AAA", 0.05), pos("IND", 0.22)], closes=CLOSES.drop(columns="IND"), limits=Limits(**dict(vars(WIDE), one_group=0.25)))
        self.assertEqual((r["checks"]["one_group"], r["checks"]["direction_group"]), (UNKNOWN, OK))      # IND might belong to it
        r = rep([pos("AAA", 0.05), pos("IND", 0.22)], closes=CLOSES.drop(columns="IND"), limits=Limits(**dict(vars(WIDE), direction_group=0.25)))
        self.assertEqual(r["checks"]["direction_group"], UNKNOWN)

    def test_an_order_works_only_at_its_own_broker(self):
        sell = lambda broker, share=-0.06, **kw: pos("AAA", share, broker=broker, is_order=True, **kw)                       # noqa: E731
        self.assertAlmostEqual(rep([pos("AAA", 0.06), sell("ibkr_paper")])["gross"], 0.06)                                   # the stop of this position
        r = rep([pos("AAA", 0.06), sell("other")])
        self.assertAlmostEqual(r["gross"], 0.12)                                                                             # there it opens a short
        self.assertAlmostEqual(r["symbols"]["AAA"], 0.06)
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["strategy"].items()}, {"s1": 0.06, X.ORDERS: 0.06})
        self.assertAlmostEqual(rep([pos("AAA", 0.06, broker="etoro"), sell("etoro", opens=True)])["gross"], 0.12)            # eToro keeps both sides open
        self.assertAlmostEqual(rep([pos("AAA", 0.06, broker="etoro"), sell("etoro", 0.02, opens=True)])["gross"], 0.08)
        self.assertAlmostEqual(rep([pos("AAA", 0.02), sell("ibkr_paper", -0.09)])["gross"], 0.07)

    def test_the_same_ticker_is_not_the_same_company(self):
        r = rep([pos("AAA", 0.05, instrument=None), pos("AAA", -0.05, broker="etoro", price=7.0, instrument=None)])
        self.assertAlmostEqual(r["gross"], 0.10)
        self.assertEqual((r["status"], len(r["symbols"])), (UNKNOWN, 2))                                                     # listed one by one, not set against each other
        self.assertTrue(any("AAA" in u for u in r["unknown"]), r["unknown"])
        two = [pos("AAA", 0.05), pos("AAA", -0.05, broker="etoro", price=7.0, instrument=ID["IND"])]                         # proven to be two companies with the same letters
        r = rep(two)
        self.assertEqual(({k: round(v, 6) for k, v in r["symbols"].items()}, r["status"], r["unknown"]), ({"AAA": 0.05, "IND": -0.05}, OK, []))
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["sector"].items()}, {"Tech": 0.05, "Energy": 0.05})

    def test_without_a_proof_nothing_is_netted_and_no_limit_is_kept(self):
        for bad in (None, "", "AAA", "AAA@XNAS", ISIN["AAA"], ISIN["AAA"] + "@", ISIN["AAA"][:-1] + "x@XTST", ID["AAA"].lower(), 5, ID["AAA"] + "@XTST", " " + ID["AAA"]):
            r = rep([pos("AAA", 0.04), pos("AAA", -0.04, broker="etoro", instrument=bad)])
            self.assertEqual((round(r["gross"], 6), len(r["symbols"]), r["status"], set(r["checks"].values())), (0.08, 2, UNKNOWN, {UNKNOWN}), bad)
            self.assertEqual(r["unknown"], ["the identity of AAA at etoro"])
        r = rep([pos("AAA", 0.04, instrument=None), pos("AAA", 0.09, broker="b", instrument=None), pos("AAB", 0.6), pos("AAB", 0.5, broker="b")])
        self.assertEqual((r["checks"]["gross"], r["checks"]["one_symbol"], r["checks"]["one_country"]), (BREACH, BREACH, BREACH))      # the proven part is too large already
        self.assertEqual(rep([])["status"], OK)

    def test_brokers_that_contradict_each_other_about_one_paper(self):
        r = rep([pos("AAA", 0.02), pos("AAA", 0.02, broker="etoro", price=106.0)])
        self.assertEqual((r["status"], r["unknown"]), (UNKNOWN, ["the price of AAA, the brokers contradict each other"]))
        self.assertEqual(rep([pos("AAA", 0.02), pos("AAA", 0.02, broker="etoro", price=104.0)])["status"], OK)
        self.assertEqual(rep([pos("AAA", 0.02), pos("AAA", 0.02, price=50.0, is_order=True)])["status"], OK)                 # the limit of an order is no market price
        r = rep([pos("AAA", 0.02, price=120.0), pos("AAA", 0.02, broker="etoro", currency="EUR")], fx={"EUR": 1.2})          # the same price in two currencies
        self.assertEqual((r["status"], r["unknown"]), (UNKNOWN, ["the currency of AAA"]))

    def test_random_portfolios_never_understate(self):
        """Gross is never below the plain sum of the positions, and every breakdown adds up to it (checked in ``rep``)."""
        g = np.random.default_rng(11)
        for _ in range(150):
            items = [pos(str(g.choice(["AAA", "AAB", "IND"])), float(g.uniform(-0.2, 0.2)), broker=str(g.choice(["a", "b", "c"])), strategy=str(g.choice(["s", "t"])),
                         instrument="proven" if g.random() < 0.8 else None, is_order=bool(g.random() < 0.4), opens=bool(g.random() < 0.3)) for _ in range(int(g.integers(1, 9)))]
            r = rep(items, limits=WIDE)
            held_ = sum(abs(i.qty) * i.price / 10000 for i in items if not i.is_order)
            every = sum(abs(i.qty) * i.price / 10000 for i in items)
            self.assertTrue(held_ - 1e-9 <= r["gross"] <= every + 1e-9, (held_, r["gross"], every))
            self.assertEqual(r["status"] == OK, all(i.instrument for i in items))
            for bet in r["groups"] or []:                                                       # every group by direction lies inside one group by size, and is never larger
                around = [c for c in r["clusters"] if set(bet["symbols"]) <= set(c["symbols"])]
                self.assertEqual(len(around), 1)
                self.assertLessEqual(bet["share"], around[0]["gross"] + 1e-9)
            if r["clusters"]:
                self.assertAlmostEqual(sum(c["gross"] for c in r["clusters"]), r["gross"] - r["without_history"])


class Identity(unittest.TestCase):
    ROW = dict(broker="ib", broker_id="265598", symbol="AAA", currency="USD", isin=ISIN["AAA"], mic="XTST", source="contract details, read by hand", checked_on=AS_OF)

    def test_the_check_digit(self):
        for good in ("US78462F1030", "US0378331005", "US5949181045", "GB0002634946", "DE0007164600"):
            self.assertTrue(isin_ok(good))
            self.assertFalse(isin_ok(good[:-1] + str((int(good[-1]) + 1) % 10)))
        self.assertFalse(isin_ok("US0373831005"))                                                                             # two digits exchanged
        for bad in (None, "", "AAPL", "us0378331005", "US037833100", "US03783310055", 378331005, "US037833100\u0665"):
            self.assertFalse(isin_ok(bad))
        self.assertTrue(valid(X.MARKET))
        for bad in ("US0378331005", "US0378331005@NYSE@X", "US0378331005@XNA", "US0378331005@xnas", "US0378331004@XNAS", None):
            self.assertFalse(valid(bad))

    def test_the_number_of_the_broker(self):
        self.assertEqual([broker_number(v) for v in (265598, "265598", " 7 ", 0, "0", "", None, True, 1.0, "000")], ["265598", "265598", "7", None, None, None, None, None, None, None])

    def test_everything_must_fit(self):
        m = IdentityMap([Listing(**self.ROW), Listing(**dict(self.ROW, broker="etoro", broker_id="1001"))])
        self.assertEqual(m.find("ib", 265598, "AAA", "USD", AS_OF), (ID["AAA"], ""))
        self.assertEqual(m.find("ib", 265598, "AAA", "USD", AS_OF + timedelta(30))[0], ID["AAA"])
        self.assertEqual(m.find("etoro", 1001, "AAA", "USD", AS_OF)[0], ID["AAA"])
        for args, why in ((("ib", None, "AAA", "USD", AS_OF), "missing"), (("ib", 1001, "AAA", "USD", AS_OF), "not in the checked list"), (("ib", 265598, "AAB", "USD", AS_OF), "do not fit"), (("ib", 265598, "AAA", "EUR", AS_OF), "do not fit"),
                          (("ib", 265598, "AAA", "USD", AS_OF + timedelta(31)), "too old"), (("ib", 265598, "AAA", "USD", AS_OF - timedelta(1)), "future")):
            got = m.find(*args)
            self.assertEqual((got[0], why in got[1]), (None, True), (args, got))

    def test_a_bad_list_is_refused(self):
        for bad in (dict(broker=""), dict(broker_id="0"), dict(broker_id=265598), dict(symbol=" "), dict(currency=""), dict(isin="AAA"), dict(mic="X"), dict(source=""), dict(checked_on=None)):
            with self.assertRaises(ValueError):
                Listing(**dict(self.ROW, **bad))
        with self.assertRaises(ValueError):
            IdentityMap([Listing(**self.ROW), Listing(**dict(self.ROW, isin=ISIN["IND"], symbol="IND"))])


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
            i = Item(**dict(dict(broker="b", strategy="s", symbol="IND", qty=1.0, price=100.0, instrument=ID["IND"]), **bad))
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


NUM = {x: str(1000 + k) for k, x in enumerate(ISIN)}
KNOWN = IdentityMap([Listing(b, NUM[x], x, "USD", ISIN[x], ID[x][-4:], "test", AS_OF) for b in ("ib", "etoro") for x in ISIN])


def held(symbol="AAA", qty=10.0, side="long", mark=50.0, **kw):
    return dict(dict(symbol=symbol, broker_id=NUM.get(symbol), side=side, qty=qty, mark_price=mark, currency="USD", exposure_usd=(qty if side == "long" else -qty) * mark), **kw)


def trade(symbol="AAA", qty=10.0, state="OPEN", strategy="trend", direction="long"):
    return dict(client_ref="r", symbol=symbol, qty=qty, state=state, strategy_id=strategy, direction=direction)


def order(symbol="AAA", side="sell", qty=10.0, **kw):
    return dict(dict(symbol=symbol, broker_id=NUM.get(symbol), side=side, qty=qty, filled=0.0, price=45.0, currency="USD"), **kw)


class Combine(unittest.TestCase):
    def one(self, pos=(), orders=(), trades=()):
        return self.all(dict(ib=pos), dict(ib=orders), dict(ib=trades))

    def all(self, *a, identity=KNOWN):
        return combine(*a, identity=identity, as_of=AS_OF)

    def short(self, items):
        return sorted((i.strategy, i.symbol, i.qty, i.is_order) for i in items)

    def rep(self, items):
        return rep(items)

    def test_the_same_position_is_not_counted_twice(self):
        items, said = self.one([held()], [], [trade()])
        self.assertEqual((self.short(items), said), ([("trend", "AAA", 10.0, False)], []))
        self.assertAlmostEqual(self.rep(items)["gross"], 0.05)

    def test_two_strategies_and_a_part_bought_by_hand(self):
        items, said = self.one([held(qty=10.0)], [], [trade(qty=4.0), trade(qty=3.0, strategy="breakout")])
        self.assertEqual((self.short(items), said), ([("breakout", "AAA", 3.0, False), (BY_HAND, "AAA", 3.0, False), ("trend", "AAA", 4.0, False)], []))
        items, said = self.one([held("IND", 2.0, "short")])
        self.assertEqual((self.short(items), said), ([(BY_HAND, "IND", -2.0, False)], []))
        self.assertEqual(self.one([held()], [], [trade(strategy=None)])[0][0].strategy, NO_STRATEGY)

    def test_contradictions_are_unknown_not_guessed(self):
        for pos, tr in (([], [trade()]), ([held(qty=5.0)], [trade(qty=10.0)]), ([held(side="short")], [trade()]), ([held()], [trade(direction="short")])):
            items, said = self.one(pos, [], tr)
            self.assertEqual(len(said), 1, said)
            self.assertIn("our journal holds", said[0])
            r = self.rep(items)
            self.assertEqual(r["status"], UNKNOWN)
            self.assertAlmostEqual(r["gross"], sum(p["qty"] for p in pos) * 50 / 10000)                              # the broker's amount still counts
        for state in ("NEEDS_REVIEW", None, "a new state"):
            items, said = self.one([held()], [], [trade(), trade("IND", 1.0, state)])
            self.assertEqual((self.rep(items)["status"], "needs review" in said[0]), (UNKNOWN, True))
        for state in ("CLOSED", "REJECTED", "NOT_SUBMITTED", "PENDING_SUBMIT", "SUBMITTED"):
            self.assertEqual(self.one([held()], [], [trade(), trade("IND", 1.0, state)])[1], [])

    def test_every_state_of_the_loop_is_known_here(self):
        import re
        src = (REPO / "bot/paper_loop_d2/journal.py").read_text()
        doc = set(re.findall(r"\b(PENDING_SUBMIT|SUBMITTED|OPEN|CLOSED|REJECTED|NOT_SUBMITTED|NEEDS_REVIEW|CANCELLED|EXPIRED)\b", src))
        from research.portfolio import combine as K
        self.assertEqual(doc - {*K.WAITING, *K.HELD, *K.CLEAR}, {"NEEDS_REVIEW"})

    def test_what_cannot_be_read(self):
        for pos, od, tr, word in ((None, [], [], "positions cannot be read"), ([], None, [], "open orders cannot be read")):
            items, said = self.one(pos, od, tr)
            self.assertEqual((self.rep(items)["status"], any(word in x for x in said)), (UNKNOWN, True))
        items, said = self.one([held()], [], None)                                                                   # the amount is known, only the reason is not
        self.assertEqual((self.short(items), self.rep(items)["status"], len(said)), ([(NO_STRATEGY, "AAA", 10.0, False)], OK, 1))
        self.assertEqual(self.rep(self.all({}, {}, {})[0])["status"], UNKNOWN)
        self.assertEqual(self.rep(self.all(dict(ib=[]), {}, dict(ib=[]))[0])["status"], UNKNOWN)                       # orders were not asked for
        self.assertEqual(self.rep(self.all(dict(ib=[]), dict(ib=[], etoro=[]), dict(ib=[], etoro=[]))[0])["status"], UNKNOWN)   # a second broker without positions
        self.assertEqual(self.rep(self.one()[0])["status"], OK)
        items, _ = self.one(None, [], [trade()])
        self.assertEqual(len(items), 1)

    def test_incomplete_rows(self):
        for bad in (dict(symbol=None), dict(side=None), dict(qty=0.0), dict(qty=-1.0), dict(qty=None), dict(qty=True, exposure_usd=None), dict(mark_price=None), dict(mark_price=float("nan")), dict(currency=None), dict(exposure_usd=900.0)):
            self.assertEqual(self.rep(self.one([dict(held(), **bad)])[0])["status"], UNKNOWN, bad)
        self.assertEqual(self.rep(self.one([held(exposure_usd=None)])[0])["status"], OK)
        self.assertEqual(self.rep(self.one([held(), held()])[0])["status"], UNKNOWN)
        for bad in (dict(symbol=""), dict(side="?"), dict(qty=None), dict(filled=None), dict(filled=11.0), dict(filled=-1.0), dict(qty=0.0)):
            self.assertEqual(self.rep(self.one([held()], [order(**bad)])[0])["status"], UNKNOWN, bad)
        for lost in (dict(price=None), dict(price=0.0), dict(currency=None)):
            items, said = self.one([], [order("IND", "buy", **lost)])
            self.assertEqual((self.rep(items)["status"], said), (UNKNOWN, ["ib: an order is incomplete (IND)"]))
        i = self.one([held()], [order(price=None, currency=None)])[0][1]
        self.assertEqual((i.price, i.currency), (50.0, "USD"))                                                        # a market order: the price of the position

    def test_stop_and_target_can_only_fill_once(self):
        both = [order(price=45.0, group="oca1"), order(price=60.0, group="oca1")]
        items, said = self.one([held()], both, [trade()])
        self.assertEqual(([i.price for i in items if i.is_order], said), ([60.0], []))
        self.assertAlmostEqual(self.rep(items)["symbols"]["AAA"], 0.05)
        self.assertEqual(sum(i.is_order for i in self.one([held()], [order(), order()], [trade()])[0]), 2)              # without a group both could fill
        self.assertEqual(sum(i.is_order for i in self.one([held()], [order(group="g"), order(side="buy", group="g")], [trade()])[0]), 2)
        part = self.one([held()], [order("IND", "buy", 10.0, filled=4.0)])[0]
        self.assertEqual([i.qty for i in part if i.is_order], [6.0])
        self.assertEqual(len(self.one([held()], [order(filled=10.0)])[0]), 1)

    def test_two_brokers_one_company(self):
        items, said = self.all(dict(ib=[held()], etoro=[held(qty=6.0)]), dict(ib=[], etoro=[]), dict(ib=[trade()], etoro=[trade(qty=6.0, strategy="copy")]))
        self.assertEqual(said, [])
        r = self.rep(items)
        self.assertAlmostEqual(r["symbols"]["AAA"], 0.08)
        self.assertEqual({k: round(v, 6) for k, v in r["shares_by"]["strategy"].items()}, {"trend": 0.05, "copy": 0.03})

    def test_long_and_short_at_two_brokers(self):
        items, said = self.all(dict(ib=[held()], etoro=[held(side="short")]), dict(ib=[], etoro=[]), dict(ib=[trade()], etoro=[]))
        r = self.rep(items)
        self.assertEqual((said, round(r["gross"], 6), round(r["net"], 6), r["status"]), ([], 0.10, 0.0, OK))

    def test_what_is_not_identified_counts_but_proves_nothing(self):
        full = (dict(ib=[held()], etoro=[held(side="short")]), dict(ib=[], etoro=[]), dict(ib=[trade()], etoro=[]))
        for row in (dict(broker_id=None), dict(broker_id=0), dict(broker_id="77"), dict(broker_id=NUM["IND"]), dict(currency="EUR")):
            items, said = self.all(dict(full[0], etoro=[held(side="short", **row)]), *full[1:])
            r = self.rep(items)
            self.assertEqual((round(r["gross"], 6), r["status"], [("etoro: AAA cannot be identified" in x) for x in said]), (0.10, UNKNOWN, [True]), row)
        items, said = self.all(*full, identity=IdentityMap([]))
        self.assertEqual((len(said), self.rep(items)["status"]), (2, UNKNOWN))
        for tr in ([], None, [trade(qty=4.0)], [trade(qty=99.0)]):                                                    # every way to build a position keeps the identity
            self.assertEqual({i.instrument for i in self.one([held()], [], tr)[0] if i.price}, {ID["AAA"]})

    def test_an_order_for_another_paper_with_the_same_ticker(self):
        o = order(price=None, currency=None, broker_id="77")
        items, said = self.one([held()], [o], [trade()])
        self.assertEqual((self.rep(items)["status"], said), (UNKNOWN, ["ib: an order is incomplete (AAA)"]))           # the price of the position is not its price
        items, said = self.one([held()], [order(broker_id="77")], [trade()])
        self.assertEqual((items[-1].instrument, self.rep(items)["status"]), (None, UNKNOWN))
        self.assertEqual(self.one([held()], [order()], [trade()])[0][-1].instrument, ID["AAA"])

    def test_where_an_order_opens_a_second_position(self):
        for b, row, want in (("ib", {}, 0.05), ("etoro", {}, 0.095), ("ib", dict(opens=True), 0.095), ("etoro", dict(opens=False), 0.05), ("etoro_paper", dict(opens=None), 0.095)):
            items = self.all({b: [held()]}, {b: [order(**row)]}, {b: [trade()]})[0]
            self.assertAlmostEqual(self.rep(items)["gross"], want, msg=(b, row))


class ShadowOnly(unittest.TestCase):
    def test_nothing_uses_it_and_it_can_do_nothing(self):
        for f, allowed in (("exposure", {"__future__", "math", "dataclasses", "datetime", "typing", "numpy", "pandas", "research.portfolio.identity"}), ("combine", {"__future__", "math", "datetime", "typing", "research.portfolio.exposure", "research.portfolio.identity"}),
                           ("identity", {"__future__", "re", "dataclasses", "datetime", "typing"})):
            src = (REPO / ("research/portfolio/%s.py" % f)).read_text()
            mods = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
            self.assertEqual(mods, allowed)
            self.assertNotRegex(src, r"open\(|write|environ|sqlite|connect")
        users = [p for r in ("bot", "tools", "dashboard") for p in (REPO / r).rglob("*.py") if "research.portfolio" in p.read_text(errors="replace")]
        self.assertEqual(users, [])


if __name__ == "__main__":
    unittest.main()

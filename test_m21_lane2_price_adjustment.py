"""test_m21_lane2_price_adjustment.py: M21 A17/B01, splits, dividends and longer bars without knowledge of the future.

EVIDENCE CLASS: SYNTHETIC FIXTURES. No download, no key, no network.
"""
from __future__ import annotations

import unittest
from datetime import date, timedelta

import _test_isolation  # noqa: E402
_test_isolation.install()

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from bot.data import resample_to_4h  # noqa: E402
from research.dataqa import adjustment as J  # noqa: E402
from research.dataqa.calendar import calendar_from_rows  # noqa: E402

D = date
HOLIDAY = D(2025, 1, 9)
DAYS = [d.date() for d in pd.bdate_range("2025-01-02", "2025-04-30") if d.date() != HOLIDAY]
CAL = calendar_from_rows([dict(date=d.isoformat(), open="09:30", close="13:00" if d == D(2025, 1, 24) else "16:00") for d in DAYS])


def daily(value, splits=(), volume=1000.0, days=DAYS):
    """Raw bars of a company whose value per ORIGINAL share is ``value(k)``: this is what the tape shows after each split."""
    rows = []
    for k, d in enumerate(days):
        s = np.prod([a.factor for a in splits if a.ex_date <= d] or [1.0])
        p = value(k) * s
        rows.append(dict(ts_utc=pd.Timestamp(d, tz=J.NY).tz_convert("UTC"), open=p * 0.999, high=p * 1.01, low=p * 0.99, close=p, volume=volume / s))
    return pd.DataFrame(rows)


def smooth(k):
    return 100.0 + k + 3 * np.sin(k)


S4 = J.Action(D(2025, 2, 10), factor=0.25)
R10 = J.Action(D(2025, 3, 10), factor=10.0)
CASH = J.Action(D(2025, 3, 3), cash=0.5)


class AsKnown(unittest.TestCase):
    def test_after_a_split_the_past_is_on_the_new_scale(self):
        raw = daily(smooth, [S4])
        x = J.as_known(raw, [S4], DAYS[-1])
        np.testing.assert_allclose(x["close"], [smooth(k) * 0.25 for k in range(len(DAYS))])
        np.testing.assert_allclose(x["volume"], 4000.0)
        np.testing.assert_allclose(x["high"] / x["low"], 1.01 / 0.99)
        two = J.as_known(daily(smooth, [S4, R10]), [R10, S4], DAYS[-1])
        np.testing.assert_allclose(two["close"], [smooth(k) * 2.5 for k in range(len(DAYS))])

    def test_a_later_split_changes_nothing(self):
        """For every day: the view with all data and all actions equals the view of somebody who has only seen data and actions up to that day."""
        acts = [S4, CASH, R10]
        raw = daily(smooth, [S4, R10])
        for k in range(5, len(DAYS), 3):
            d = DAYS[k]
            seen = J.as_known(raw.iloc[:k + 1], [a for a in acts if a.ex_date <= d], d)
            pd.testing.assert_frame_equal(J.as_known(raw, acts, d), seen)
            self.assertEqual(float(seen["close"].iloc[-1]), float(raw["close"].iloc[k]))                         # the last price is the real one
        d = D(2025, 2, 7)                                                                                       # the evening before the split
        np.testing.assert_allclose(J.as_known(raw, acts, d)["close"], [smooth(k) for k in range(DAYS.index(d) + 1)])

    def test_dividends_do_not_move_prices_and_the_raw_data_stay(self):
        raw = daily(smooth)
        before = raw.copy(deep=True)
        pd.testing.assert_frame_equal(J.as_known(raw, [CASH], DAYS[-1]), raw)
        J.as_known(raw, [S4], DAYS[-1])
        pd.testing.assert_frame_equal(raw, before)

    def test_short_bars_change_on_the_new_york_day(self):
        t = pd.to_datetime(["2025-02-07T20:45Z", "2025-02-08T00:30Z", "2025-02-10T04:59Z", "2025-02-10T05:00Z", "2025-02-10T14:30Z"], format="ISO8601")
        raw = pd.DataFrame(dict(ts_utc=t, open=100.0, high=100.0, low=100.0, close=100.0, volume=8.0))
        x = J.as_known(raw, [S4], D(2025, 2, 10))
        self.assertEqual((x["close"].tolist(), x["volume"].tolist()), ([25.0, 25.0, 25.0, 100.0, 100.0], [32.0, 32.0, 32.0, 8.0, 8.0]))
        self.assertEqual(len(J.as_known(raw, [S4], D(2025, 2, 9))), 3)


class Holding(unittest.TestCase):
    def test_split_shares_and_dividends(self):
        raw = daily(lambda k: 100.0, [S4])
        r = J.holding_result(raw, [S4, CASH], D(2025, 2, 7), D(2025, 3, 5))
        self.assertAlmostEqual(r["price"], 0.0)                                                                 # not -75%
        self.assertAlmostEqual(r["dividends"], 4 * 0.5 / 100)                                                   # paid on four shares
        self.assertAlmostEqual(r["total"], 0.02)
        early = J.Action(D(2025, 2, 5), cash=0.5)
        self.assertAlmostEqual(J.holding_result(raw, [S4, early], D(2025, 2, 4), D(2025, 3, 5))["dividends"], 0.5 / 100)

    def test_the_right_goes_to_who_owned_it_the_day_before(self):
        raw = daily(lambda k: 100.0)
        last = DAYS[DAYS.index(CASH.ex_date) - 1]
        self.assertAlmostEqual(J.holding_result(raw, [CASH], last, CASH.ex_date)["total"], 0.005)
        self.assertAlmostEqual(J.holding_result(raw, [CASH], CASH.ex_date, D(2025, 3, 5))["total"], 0.0)

    def test_what_is_refused(self):
        raw = daily(smooth)
        for a, b in ((D(2025, 2, 8), D(2025, 3, 5)), (D(2025, 3, 5), D(2025, 3, 5)), (D(2025, 3, 5), D(2025, 3, 4)), (D(2025, 3, 5), D(2026, 1, 2))):
            with self.assertRaises(ValueError):
                J.holding_result(raw, [], a, b)
        with self.assertRaises(J.ActionsUnusable):
            J.holding_result(raw, [S4, J.Action(S4.ex_date, cash=1.0)], D(2025, 2, 7), D(2025, 3, 5))
        for bad in (dict(factor=0.0), dict(factor=-1.0), dict(factor=float("nan")), dict(cash=-1.0), dict(cash=float("inf")), dict(factor=0.5, cash=1.0), dict()):
            with self.assertRaises(J.ActionsUnusable):
                J.Action(D(2025, 1, 2), **bad)
        for f in (lambda: J.as_known(raw, [S4, J.Action(S4.ex_date, factor=0.5)], DAYS[-1]), lambda: J.check(raw, [S4, S4])):
            with self.assertRaises(J.ActionsUnusable):
                f()


class TheGate(unittest.TestCase):
    def test_actions_that_fit(self):
        raw = daily(smooth, [S4, R10])
        self.assertEqual(J.check(raw, [S4, R10, CASH]), [])
        self.assertEqual(list(J.usable(raw, [S4, R10], [], complete=True)), [S4, R10])
        self.assertEqual(J.check(raw, [S4, R10, J.Action(D(2024, 1, 2), factor=0.5), J.Action(D(2026, 1, 2), factor=0.5)]), [])     # outside the history
        self.assertEqual(J.check(raw, [S4, R10, J.Action(D(2025, 4, 1), factor=1 / 1.05)]), [])                                    # 5% stock dividend: too small to see

    def test_prices_that_are_adjusted_already(self):
        """The dangerous one: applying the split again would invent a gain of 300%."""
        got = J.check(daily(smooth), [S4])
        self.assertEqual(got, ["the prices do not show the split of 2025-02-10: are they adjusted already?"])
        with self.assertRaises(J.ActionsUnusable):
            J.usable(daily(smooth), [S4], [], complete=True)

    def test_a_missing_or_wrong_action(self):
        raw = daily(smooth, [S4])
        self.assertEqual(J.check(raw, []), ["a jump like a split on 2025-02-10 without an action"])
        self.assertEqual(J.check(raw, [J.Action(S4.ex_date, factor=0.1)]), ["the prices do not show the split of 2025-02-10"])
        late = J.check(raw, [J.Action(D(2025, 2, 11), factor=0.25)])                                                              # one day off
        self.assertEqual(len(late), 2)
        gone = raw[J._dates(raw) != S4.ex_date]
        self.assertIn("no bar on the split day 2025-02-10", J.check(gone, [S4]))
        self.assertEqual(J.check(pd.concat([raw, raw.tail(1)]), [S4]), ["a day appears twice"])
        self.assertEqual(J.check(raw, [S4, J.Action(D(2025, 3, 3), cash=500.0)]), ["a dividend is larger than the price"])

    def test_an_incomplete_or_unclear_list(self):
        raw = daily(smooth, [S4])
        with self.assertRaisesRegex(J.ActionsUnusable, "incomplete"):
            J.usable(raw, [S4], [], complete=False)
        with self.assertRaisesRegex(J.ActionsUnusable, "spin_offs"):
            J.usable(raw, [S4], ["spin_offs on 2025-03-03 is not supported"], complete=True)


class Parsing(unittest.TestCase):
    def test_the_documented_form(self):
        acts, bad = J.parse({"forward_splits": [dict(symbol="A", ex_date="2025-02-10", new_rate=4, old_rate=1), dict(symbol="B", ex_date="2025-02-11", new_rate=2, old_rate=1)],
                             "reverse_splits": [dict(symbol="A", ex_date="2025-03-10", new_rate=1, old_rate=10)], "cash_dividends": [dict(symbol="A", ex_date="2025-03-03", rate=0.5)],
                             "stock_dividends": [dict(symbol="A", ex_date="2025-04-01", rate=0.05)]}, "A")
        self.assertEqual((acts, bad), ([S4, CASH, R10, J.Action(D(2025, 4, 1), factor=1 / 1.05)], []))

    def test_what_is_not_understood_is_said(self):
        for kind, row in (("spin_offs", dict(source_symbol="A", ex_date="2025-03-03")), ("unit_splits", dict(old_symbol="A", ex_date="2025-03-03")), ("cash_mergers", dict(acquiree_symbol="A", ex_date="2025-03-03")), ("new_kind", dict(symbol="A", ex_date="2025-03-03")),
                          ("forward_splits", dict(symbol="A", ex_date=None, new_rate=4, old_rate=1)), ("forward_splits", dict(symbol="A", ex_date="2025-02-10", new_rate=1, old_rate=4)), ("reverse_splits", dict(symbol="A", ex_date="2025-02-10", new_rate=4, old_rate=1)),
                          ("forward_splits", dict(symbol="A", ex_date="2025-02-10", new_rate=0, old_rate=1)), ("cash_dividends", dict(symbol="A", ex_date="2025-02-10")), ("cash_dividends", dict(symbol="A", ex_date="2025-02-10", rate=-1)),
                          ("stock_dividends", dict(symbol="A", ex_date="2025-02-10", rate="x")), ("forward_splits", dict(symbol="A", ex_date="2025-02-10", new_rate=1, old_rate=1))):
            acts, bad = J.parse({kind: [row]}, "A")
            self.assertEqual((acts, len(bad)), ([], 1), (kind, row))
            self.assertEqual(J.parse({kind: [row]}, "Z"), ([], []))


def quarters(day, start="04:00", end="20:00"):
    t = pd.date_range("%s %s" % (day, start), "%s %s" % (day, end), freq="15min", inclusive="left", tz=J.NY).tz_convert("UTC")
    p = 100 + np.arange(len(t)) * 0.5
    return pd.DataFrame(dict(ts_utc=t, open=p, high=p + 1, low=p - 1, close=p + 0.25, volume=10.0))


class LongerBars(unittest.TestCase):
    def test_same_bars_as_the_scanner_makes_in_winter_and_summer(self):
        for day in ("2025-01-15", "2025-04-15"):
            q = quarters(day)
            t = q["ts_utc"].dt.tz_convert(J.NY).dt.time
            regular = q[(t >= pd.Timestamp("09:30").time()) & (t < pd.Timestamp("16:00").time())]
            want = resample_to_4h(regular.set_index("ts_utc"))
            got = J.build_bars(q, 4, CAL)
            self.assertEqual(got["ts_utc"].tolist(), want.index.tolist())
            for c in (*J.PRICES, "volume"):
                np.testing.assert_allclose(got[c], want[c])
            self.assertEqual(got["missing"].tolist(), [0] * len(got))
        one = J.build_bars(quarters("2025-01-15"), 1, CAL)
        self.assertEqual((len(one), one["volume"].tolist()[:2], one["volume"].tolist()[-1]), (7, [20.0, 40.0], 40.0))           # 14:30 is half an hour bar in winter

    def test_half_days_holidays_and_missing_quarters(self):
        self.assertEqual(J.build_bars(quarters("2025-01-24"), 1, CAL)["ts_utc"].iloc[-1], pd.Timestamp("2025-01-24T17:00Z"))
        self.assertEqual(len(J.build_bars(quarters(HOLIDAY.isoformat()), 1, CAL)), 0)
        q = quarters("2025-01-15")
        got = J.build_bars(q[~q["ts_utc"].isin(pd.to_datetime(["2025-01-15T15:15Z", "2025-01-15T15:30Z"]))], 1, CAL)
        self.assertEqual(got["missing"].tolist(), [0, 2, 0, 0, 0, 0, 0])

    def test_an_unfinished_bar_is_not_shown(self):
        q = quarters("2025-01-15")
        for now, n in (("2025-01-15T15:59:59Z", 1), ("2025-01-15T16:00Z", 2), ("2025-01-15T14:59Z", 0), ("2025-01-15T21:00Z", 7)):
            self.assertEqual(len(J.build_bars(q, 1, CAL, now=pd.Timestamp(now))), n, now)
        cut = q[q["ts_utc"] < pd.Timestamp("2025-01-15T15:45Z")]                                                                # the last quarter is not there yet
        self.assertEqual(len(J.build_bars(cut, 1, CAL, now=pd.Timestamp("2025-01-15T15:50Z"))), 1)

    def test_what_is_refused(self):
        q = quarters("2025-01-15")
        for bad in (lambda: J.build_bars(q, 2, CAL), lambda: J.build_bars(pd.concat([q, q.head(1)]), 1, CAL), lambda: J.build_bars(q.assign(ts_utc=q["ts_utc"] + timedelta(minutes=5)), 1, CAL)):
            with self.assertRaises(ValueError):
                bad()


if __name__ == "__main__":
    unittest.main()

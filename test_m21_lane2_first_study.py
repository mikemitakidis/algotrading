"""test_m21_lane2_first_study.py: from stored provider pages to a walk-forward result, checked against the truth. (M21 A17, B01, A15)

EVIDENCE CLASS: OFFLINE, INVENTED MARKET. No network, no real price. The invented market is turned into what the provider would send (unadjusted prices,
pages, lists of actions), and the result of the whole way must be the result on the market itself.
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

import _test_isolation  # noqa: E402
_test_isolation.install()

from research.common import synthetic as S  # noqa: E402
from research.dataqa import calendar as C, membership as M  # noqa: E402
from research.genome import engine as E, templates as T  # noqa: E402
from research.genome.schema import seed  # noqa: E402
from research.integrity.ledger import Ledger  # noqa: E402
from research.optimiser import walkforward as W  # noqa: E402
from research.study import prepare as P  # noqa: E402
from tools.historical_data import alpaca_history as A  # noqa: E402

CAL = C.synthetic_calendar(date(2018, 1, 1), date(2021, 12, 31))
CFG = W.WFConfig(templates=("mean_reversion",), axes={"mean_reversion": {"rsi_entry": (30.0, 35.0), "bb_std": (1.5, 2.0)}}, n_folds=2, min_oos_trades=5)


def ny(b):
    return pd.to_datetime(b["ts_utc"], utc=True).dt.tz_convert("America/New_York").dt.date


class World:
    """An invented market and everything a provider would say about it."""

    def __init__(self, n=8, sessions=280, seed_=5, ended=("S007",)):
        m = S.generate(S.MarketSpec(n_symbols=n, n_sessions=sessions, seed=seed_))
        self.truth = {s: b[["ts_utc", "open", "high", "low", "close", "volume"]].reset_index(drop=True) for s, b in m.bars.items()}
        for s in ended:
            self.truth[s] = self.truth[s].iloc[:sessions * 2 // 3].reset_index(drop=True)
        self.days = list(ny(self.truth["S000"]))
        self.start, self.end = self.days[0], self.days[-1]
        self.actions = {k: [] for k in P.CONVERTED + P.MERGERS + ("spin_offs",)}
        self.factor = {s: np.ones(len(b)) for s, b in self.truth.items()}
        self.changes = [dict(day=self.truth_end(s), removed=s, added="S%03d" % (n + k)) for k, s in enumerate(ended)]
        for k, s in enumerate(ended):                                                    # somebody takes the place
            new = "S%03d" % (n + k)
            self.truth[new] = self.truth["S000"].assign(**{c: self.truth["S000"][c] * 1.5 for c in ("open", "high", "low", "close")})
            self.factor[new] = np.ones(len(self.truth[new]))
            self.actions["cash_mergers"].append(dict(acquiree_symbol=s, effective_date=str(self.truth_end(s)), rate=10.0))

    def truth_end(self, s):
        return self.days[min(len(self.truth[s]), len(self.days) - 1)]

    def split(self, s, k, new, old):
        self.factor[s][:k] *= old / new
        self.actions["forward_splits" if new > old else "reverse_splits"].append(dict(symbol=s, ex_date=str(self.days[k]), new_rate=new, old_rate=old))

    def dividend(self, s, k, cash):
        self.actions["cash_dividends"].append(dict(symbol=s, ex_date=str(self.days[k]), rate=cash))

    def raw(self):
        out = {}
        for s, b in self.truth.items():
            f, r = self.factor[s], b.copy()
            for c in ("open", "high", "low", "close"):
                r[c] = b[c] / f
            r["volume"] = b["volume"] * f
            r["ts_utc"] = [pd.Timestamp(x, tz="America/New_York").tz_convert("UTC") for x in ny(b)]
            out[s] = r
        return out

    def membership(self, drop_second=False):
        now = sorted(set(self.truth) - {c["removed"] for c in self.changes})
        ch = lambda src: tuple(M.Change(day=c["day"], source=src, added=c["added"], removed=c["removed"]) for c in self.changes)      # noqa: E731
        first = sorted((set(now) | {c["removed"] for c in self.changes}) - {c["added"] for c in self.changes})
        return M.usable(now, self.end, M.Feed("one", self.start, self.end, ch("one")), lists={self.days[1]: first}, lists_origin="lists", size=range(1, 99), start=self.start,
                        second=None if drop_second else M.Feed("two", self.start, self.end, ch("two")), accept_blind_days=9999 if drop_second else 0)

    def prepare(self, raw=None, **kw):
        d = dict(actions_until=self.end, membership=kw.pop("membership") if "membership" in kw else self.membership(), cal=CAL, start=self.start, end=self.end, origin="synthetic", provider="invented")
        return P.prepare(self.raw() if raw is None else raw, self.actions, **dict(d, **kw))


def rich():
    w = World(sessions=420)
    w.split("S001", 200, 4, 1)
    w.split("S001", 300, 3, 2)
    w.split("S002", 150, 1, 10)
    w.dividend("S003", 100, 0.4)
    w.dividend("S001", 250, 0.3)
    return w


def same(a, b, path=""):
    """Equal up to the last digits that unadjusting and adjusting again costs."""
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        return all(same(a[k], b[k], path + "/" + str(k)) for k in a)
    if isinstance(a, (list, tuple, np.ndarray)):
        assert len(a) == len(b), path
        return all(same(x, y, path + "[]") for x, y in zip(a, b))
    if isinstance(a, float) and isinstance(b, float):
        assert (np.isnan(a) and np.isnan(b)) or abs(a - b) <= 1e-7 * max(1.0, abs(a)), (path, a, b)
        return True
    assert a == b, (path, a, b)
    return True


class TheWholeWay(unittest.TestCase):
    def stored(self, w, root):
        """Every page through the real download client, with an invented provider behind it."""
        raw = w.raw()
        jobs, names = [], {s: "".join(chr(65 + int(c)) for c in s[1:]) for s in raw}        # the client takes real tickers only: letters
        for s, b in raw.items():
            d = ny(b)
            jobs += A.make_jobs([A.Instrument(names[s], d.iloc[0], d.iloc[-1], source="x")], ["1Day"])

        def provider(params):
            s = {v: k for k, v in names.items()}[params["symbols"]]
            b = raw[s][(raw[s]["ts_utc"] >= pd.Timestamp(params["start"])) & (raw[s]["ts_utc"] <= pd.Timestamp(params["end"]))]
            k = int(params.get("page_token", 0))
            rows = [dict(t=r.ts_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), o=r.open, h=r.high, l=r.low, c=r.close, v=r.volume, n=10, vw=r.close) for r in b.iloc[k:k + 100].itertuples()]
            return 200, json.dumps(dict(bars={params["symbols"]: rows}, next_page_token=str(k + 100) if k + 100 < len(b) else None)).encode(), None
        out = {}
        for j in jobs:
            A.fetch_job(j, root, provider, A.RateLimiter(sleep=lambda s: None), now=lambda: datetime(2022, 1, 1, tzinfo=timezone.utc), sleep=lambda s: None)
            for s, df in A.load_job(root / j.timeframe / j.key).items():
                out.setdefault({v: k for k, v in names.items()}[s], []).append(df)
        return {s: pd.concat(v, ignore_index=True) for s, v in out.items()}

    def test_the_result_is_the_result_on_the_market_itself(self):
        w = rich()
        with tempfile.TemporaryDirectory() as t:
            p = w.prepare(self.stored(w, Path(t)))
        self.assertEqual((p.ready, p.why, p.report["refused"], p.report["lost"], p.report["cuts"]), (True, (), [], 0.0, []))
        self.assertEqual((p.report["companies"], p.report["ended"], p.report["survivorship"]["verdict"]), (9, {"S007": "cash_mergers"}, "PASS"))
        got = P.study(p, CFG, ledger=Ledger(), data_seed=1, name="one")
        truth = {s: b.assign(bar_open_ts=b["ts_utc"] - pd.Timedelta(hours=6.5)) for s, b in w.truth.items()}
        per = w.membership().periods
        from research.dataqa.readiness import membership_arrays
        acts = {s: p.actions[s] for s in truth}
        want = W.run(truth, CFG, ledger=Ledger(), data_seed=1, membership=membership_arrays(per, truth), actions=acts)
        a, b = got["templates"]["mean_reversion"], want["templates"]["mean_reversion"]
        for r in (a, b):                                                                  # names of data and ledger entries differ, results must not
            for k in [k for k in r if "digest" in k or "hash" in k or "seq" in k or "trial" in k]:
                r.pop(k)
        self.assertTrue(same(a, b))
        self.assertGreater(sum(f["oos_trades"] for f in a["folds"]), 20)                     # not equal because nothing happened
        self.assertEqual(got["seal_ts_utc"], want["seal_ts_utc"])

    def test_the_form_of_the_actions_is_the_right_way_round(self):
        p = rich().prepare()
        a = p.actions["S001"]
        self.assertEqual([(s.ratio, str(s.ex_date)) for s in a.splits], [(4.0, str(rich().days[200])), (1.5, str(rich().days[300]))])
        self.assertAlmostEqual(p.actions["S002"].splits[0].ratio, 0.1)
        self.assertEqual([d.amount for d in a.dividends], [0.3])
        w = rich()
        raw, d = w.raw()["S001"], w.days
        for k in (10, 199, 200, 250, 299, 300, 350):                                      # scaled price times factor is the price that was really paid
            self.assertAlmostEqual(float(p.bars["S001"]["close"].iloc[k]) * a.factor_after(d[k]), float(raw["close"].iloc[k]), places=8)
        self.assertTrue(all(x.complete for x in p.actions.values()))

    def test_a_later_split_changes_no_decision(self):
        """Rule 3 of the module: what the templates decide on the last scale is what they would have decided on the scale of the day."""
        from research.dataqa import adjustment as AD
        w = rich()
        raw = w.raw()["S001"]
        acts, _ = AD.parse(w.actions, "S001")
        for t in T.STARTER_TEMPLATES:
            g, late = seed(t), T.signals(seed(t), AD.as_known(raw, acts, w.end).reset_index(drop=True))
            for k in (190, 199, 200, 201, 260, 299, 300, 330):
                then = T.signals(g, AD.as_known(raw, acts, w.days[k]).reset_index(drop=True))
                self.assertEqual((bool(then["entry"].iloc[k]), bool(then["exit"].iloc[k])), (bool(late["entry"].iloc[k]), bool(late["exit"].iloc[k])), (t, k))


class TheCuts(unittest.TestCase):
    def spun(self):
        w = World()
        k = 210
        w.truth["S004"].loc[k:, ["open", "high", "low", "close"]] *= 0.8                  # a fifth of the company leaves
        w.actions["spin_offs"].append(dict(source_symbol="S004", new_symbol="NEW", ex_date=str(w.days[k])))
        return w, k

    def test_a_spin_off_makes_two_papers_and_no_loss(self):
        w, k = self.spun()
        p = w.prepare()
        self.assertTrue(p.ready, p.why)
        self.assertEqual(p.report["cuts"], [dict(symbol="S004", day=str(w.days[k]), kind="spin_offs")])
        self.assertNotIn("S004", p.bars)
        one, two = p.bars["S004#1"], p.bars["S004#2"]
        self.assertEqual((len(one), len(two)), (k, len(w.days) - k))
        self.assertEqual((ny(one).iloc[-1], ny(two).iloc[0]), (w.days[k - 1], w.days[k]))
        self.assertEqual(p.report["lost"], 0.0)
        # a position bought before the cut ends with the last close before it, not with the fall
        sig = {"S004#1": T.signals(seed("mean_reversion"), one).assign(entry=False, exit=False, score=1.0)}
        sig["S004#1"].loc[k - 5, "entry"] = True
        other = {"S000": p.bars["S000"]}
        sig["S000"] = T.signals(seed("mean_reversion"), other["S000"]).assign(entry=False)
        g = seed("mean_reversion")
        res = E.run({"S004#1": one, **other}, sig, g.exits, g.risk, E.EngineConfig(fee_bps=0, slippage_bps=0))
        t = [x for x in res.trades if x.symbol == "S004#1"]
        self.assertEqual(len(t), 1)
        self.assertTrue(t[0].exit_reason in ("delisted", "stop_loss", "take_profit", "signal") and pd.Timestamp(t[0].exit_bar_close_ts) <= one["ts_utc"].iloc[-1])

    def test_a_short_piece_is_refused_and_counted(self):
        w = World()
        w.actions["spin_offs"].append(dict(source_symbol="S004", ex_date=str(w.days[P.MIN_BARS - 1])))
        p = w.prepare(max_lost=0.5)
        self.assertEqual(p.report["refused"], [dict(paper="S004#1", reason="only %d days" % (P.MIN_BARS - 1))])
        self.assertAlmostEqual(p.report["lost"], (P.MIN_BARS - 1) / p.report["member_days"])
        w.actions["spin_offs"][0]["ex_date"] = str(w.days[P.MIN_BARS])
        self.assertEqual(w.prepare().report["refused"], [])

    def test_the_event_of_another_company_cuts_nothing(self):
        w = World()
        w.actions["spin_offs"].append(dict(source_symbol="OTHER", new_symbol="S004", ex_date=str(w.days[210])))
        w.actions["cash_mergers"].append(dict(acquirer_symbol="S004", acquiree_symbol="OTHER", effective_date=str(w.days[210])))
        self.assertEqual(w.prepare().report["cuts"], [])

    def test_prices_after_a_takeover_belong_to_nobody(self):
        w = World()
        w.actions["stock_mergers"].append(dict(acquiree_symbol="S004", effective_date=str(w.days[210])))
        p = w.prepare(max_lost=0.5)
        self.assertEqual(([r["paper"] for r in p.report["refused"]], "S004#1" in p.bars, "S004#2" in p.bars), (["S004#2"], True, False))
        self.assertFalse(w.prepare().ready)

    def test_an_event_without_a_day(self):
        w = World()
        for bad in (dict(source_symbol="S004"), dict(source_symbol="S004", ex_date="soon")):
            w.actions["spin_offs"] = [bad]
            self.assertIn("without a usable day", w.prepare().report["refused"][0]["reason"])


class TheRefusals(unittest.TestCase):
    def refused(self, w, raw=None, **kw):
        p = w.prepare(raw, **kw)
        self.assertFalse(p.ready)
        self.assertRaisesRegex(ValueError, "not ready", P.study, p, CFG, ledger=Ledger(), data_seed=1, name="x")
        return p

    def test_a_company_without_prices_is_missing_and_not_forgotten(self):
        w, raw = World(), World().raw()
        del raw["S003"]
        p = self.refused(w, raw)
        self.assertEqual(p.report["refused"], [dict(paper="S003", reason="no prices")])
        self.assertAlmostEqual(p.report["lost"], len(w.days) / p.report["member_days"])
        self.assertRegex(p.why[0], r"^12\.5% of the member days are missing or refused, 2\.0% are allowed$")
        self.assertTrue(w.prepare(raw, max_lost=0.13).ready)

    def test_a_split_that_the_prices_do_not_show_or_the_list_does_not_name(self):
        w = World()
        w.actions["forward_splits"].append(dict(symbol="S004", ex_date=str(w.days[200]), new_rate=4, old_rate=1))
        self.assertIn("the prices do not show the split", self.refused(w).report["refused"][0]["reason"])
        w = rich()
        w.actions["forward_splits"] = [a for a in w.actions["forward_splits"] if a["new_rate"] != 4]
        self.assertIn("a jump like a split", self.refused(w).report["refused"][0]["reason"])

    def test_entries_that_cannot_be_read(self):
        w = World()
        w.actions["cash_dividends"].append(dict(symbol="S004", ex_date=str(w.days[9]), rate="much"))
        self.assertIn("unusable entry", self.refused(w).report["refused"][0]["reason"])
        w = rich()
        w.dividend("S001", 200, 0.1)
        self.assertIn("split and dividend on the same day", self.refused(w).report["refused"][0]["reason"])

    def test_impossible_prices(self):
        for col, v in (("close", -1.0), ("high", 0.01), ("close", float("inf")), ("low", float("nan"))):
            raw = World().raw()
            raw["S004"].loc[50, col] = v
            self.assertTrue(self.refused(World(), raw).report["refused"][0]["reason"], (col, v))

    def test_days_that_are_missing(self):
        w, raw = World(), World().raw()
        raw["S004"] = raw["S004"].drop(range(100, 130)).reset_index(drop=True)
        self.assertIn("coverage", self.refused(w, raw).report["refused"][0]["reason"])

    def test_the_lists_must_reach_the_end(self):
        w = World()
        for until in (None, w.days[-2]):
            p = w.prepare(actions_until=until)
            self.assertEqual((p.ready, p.why[0], p.bars), (False, "the list of actions does not reach the end of the window", {}))

    def test_membership(self):
        w = World()
        p = self.refused(w, membership=w.membership(drop_second=True))
        self.assertIn("would not be seen", p.why[0])
        for table in (w.membership().periods, None):
            self.assertRaisesRegex(ValueError, "a proven membership", w.prepare, membership=table)
        self.assertIn("does not cover the whole window", self.refused(w, start=date(2018, 1, 1)).why[0])

    def test_an_index_that_nobody_ever_left(self):
        w = World(ended=())
        self.assertIn("survivorship", self.refused(w).why[0])

    def test_an_end_without_a_reason_is_named(self):
        w = World()
        w.actions["cash_mergers"] = []
        p = w.prepare()
        self.assertEqual((p.ready, p.report["ended"], p.report["ended_unknown"]), (True, {"S007": "unknown"}, 1))

    def test_who_may_be_bought_when(self):
        w = World()
        p = w.prepare()
        k = len(w.truth["S007"])
        self.assertEqual((int(p.member["S007"].sum()), int(p.member["S008"].sum()), bool(p.member["S008"][k - 1]), bool(p.member["S008"][k])), (k, len(w.days) - k, False, True))

    def test_nothing_from_outside_the_window(self):
        w = World()
        p = w.prepare(start=w.days[20], end=w.days[-10])
        self.assertTrue(p.ready, p.why)
        self.assertEqual({(ny(b).iloc[0], ny(b).iloc[-1]) for s, b in p.bars.items() if s != "S007"}, {(w.days[20], w.days[-10])})
        self.assertEqual(p.report["member_days"], 8 * (len(w.days) - 29))

    def test_settings(self):
        w = World()
        for kw in (dict(origin="true"), dict(start=w.end), dict(max_lost=1.0), dict(max_lost=-0.1)):
            self.assertRaises(ValueError, w.prepare, **kw)


class TheStudy(unittest.TestCase):
    def test_once_and_only_with_every_list(self):
        p, led = World().prepare(), Ledger()
        order = []
        with mock.patch.object(W, "run", side_effect=lambda *a, **k: order.append(len(led.entries("data_access", "a"))) or {}) as run:
            P.study(p, CFG, ledger=led, data_seed=1, name="a")
            self.assertEqual(order, [1])                                                 # written down before the first result
            self.assertRaisesRegex(ValueError, "already", P.study, p, CFG, ledger=led, data_seed=1, name="a")
            import dataclasses
            less = dataclasses.replace(p, actions={k: v for k, v in p.actions.items() if k != "S003"})
            self.assertRaisesRegex(ValueError, "no list of actions for S003", P.study, less, CFG, ledger=Ledger(), data_seed=1, name="b")
            self.assertEqual(run.call_count, 1)
            self.assertEqual(led.entries("data_access", "a")[0].payload["report_digest"], p.report["digest"])

    def test_the_digest_sees_every_change(self):
        one = World().prepare().report["digest"]
        self.assertEqual(one, World().prepare().report["digest"])
        raw = World().raw()
        raw["S004"].loc[50, "volume"] += 1
        self.assertNotEqual(one, World().prepare(raw).report["digest"])
        w = World()
        w.dividend("S004", 50, 0.01)
        self.assertNotEqual(one, w.prepare().report["digest"])
        self.assertNotEqual(one, World().prepare(max_lost=0.03).report["digest"])

    def test_the_input_is_left_alone(self):
        w = rich()
        raw = w.raw()
        before, acts = {k: v.copy() for k, v in raw.items()}, copy.deepcopy(w.actions)
        w.prepare(raw)
        self.assertEqual(acts, w.actions)
        for k in raw:
            pd.testing.assert_frame_equal(before[k], raw[k])

    def test_real_data_need_the_corrected_driver(self):
        """FS-2: on main the last test of the driver forgets who was in the index."""
        import dataclasses
        p = World().prepare()
        p = dataclasses.replace(p, report=dict(p.report, origin="real"))
        with mock.patch.object(W, "run", return_value={}) as run:
            for driver, ok in ((lambda template, bars, *, membership=None: None, False), (lambda template, bars, *, membership=None, full_membership=None: None, True)):
                with mock.patch.object(W, "run_template", driver):
                    if ok:
                        P.study(p, CFG, ledger=Ledger(), data_seed=1, name="a")
                    else:
                        self.assertRaisesRegex(ValueError, "not for real data", P.study, p, CFG, ledger=Ledger(), data_seed=1, name="a")
            self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()

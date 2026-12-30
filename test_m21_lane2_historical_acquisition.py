"""test_m21_lane2_historical_acquisition.py: M21 B01/A17/E05, historical data acquisition on fixtures.

EVIDENCE CLASS: SYNTHETIC FIXTURES. No download, no key, no network. The fake provider answers in the documented form
(paging over all symbols, a token until the last page). What the real provider contains is measured by the pilot.
"""
from __future__ import annotations

import gzip
import io
import json
import shutil
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import _test_isolation  # noqa: E402
_test_isolation.install()

import pandas as pd  # noqa: E402

from research.dataqa import acquisition as Q  # noqa: E402
from research.dataqa.calendar import calendar_from_rows  # noqa: E402
from tools.historical_data import alpaca_history as H  # noqa: E402

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
D = date
REF = "https://github.com/mikemitakidis/algotrading/issues/43#issuecomment-1"


def bar(t, c=10.0, **kw):
    return dict(dict(t=t, o=c, h=c, l=c, c=c, v=100, n=5, vw=c), **kw)


class Provider:
    """Pages of `size` bars over all symbols, symbol first. `faults`: call number -> (status, body, retry-after) or exception."""
    def __init__(self, data, size=3, faults=None):
        self.data, self.size, self.faults, self.calls = data, size, faults or {}, []

    def __call__(self, params):
        self.calls.append(dict(params))
        f = self.faults.get(len(self.calls))
        if isinstance(f, Exception):
            raise f
        if f:
            return f
        rows = [(s, b) for s in sorted(params["symbols"].split(",")) for b in self.data.get(s, []) if params["start"] <= b["t"] <= params["end"]]
        k = int(params.get("page_token") or 0)
        out = {}
        for s, b in rows[k:k + self.size]:
            out.setdefault(s, []).append(b)
        more = k + self.size < len(rows)
        return 200, json.dumps({"bars": out, "next_page_token": str(k + self.size) if more else None}).encode(), None


DATA = {"AAA": [bar("2025-01-0%dT05:00:00Z" % d, d) for d in (2, 3, 6, 7)], "BBB": [bar("2025-01-0%dT05:00:00Z" % d, d) for d in (2, 3)]}


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.store = Path(t.name) / "store"
        self.store.mkdir()
        self.slept = []

    def job(self, syms=("AAA", "BBB"), start="2025-01-02", end="2025-01-31"):
        return H.Job(tuple(syms), "1Day", start, end, "2025-01-31")

    def fetch(self, provider, job=None, now=NOW):
        clock = [0.0]
        lim = H.RateLimiter(150, lambda: clock[0], lambda s: clock.__setitem__(0, clock[0] + s))
        return H.fetch_job(job or self.job(), self.store, provider, lim, now=lambda: now, sleep=self.slept.append)

    def folder(self, job=None):
        j = job or self.job()
        return self.store / j.timeframe / j.key

    def stops(self, text, provider, **kw):
        with self.assertRaises(H.HistoryError) as c:
            self.fetch(provider, **kw)
        self.assertIn(text, str(c.exception))
        self.assertIsNone(H.verify_job(self.folder()))


class Fetch(Base):
    def test_all_pages_are_stored_as_received(self):
        p = Provider(DATA)
        r = self.fetch(p)
        self.assertEqual((r["bars"], len(r["pages"]), r["symbols_without_bars"], r["reused"]), ({"AAA": 4, "BBB": 2}, 2, [], False))
        for c in p.calls:
            self.assertEqual({k: c[k] for k in ("adjustment", "feed", "sort", "limit", "asof")},
                             dict(adjustment="raw", feed="sip", sort="asc", limit=10000, asof="2025-01-31"))
        self.assertEqual(p.calls[1]["page_token"], "3")
        body = gzip.decompress((self.folder() / "page_00000.json.gz").read_bytes())
        self.assertEqual(body, Provider(DATA)(dict(self.job().params))[1])
        df = H.load_job(self.folder())
        self.assertEqual(list(df["AAA"]["close"]), [2, 3, 6, 7])
        self.assertEqual(str(df["AAA"]["ts_utc"].dt.tz), "UTC")

    def test_repeating_a_job_uses_the_store_and_is_byte_identical(self):
        self.fetch(Provider(DATA))
        before = {p.name: p.read_bytes() for p in self.folder().iterdir()}
        self.assertEqual(before["page_00000.json.gz"][4:8], b"\0" * 4)                # no time of day inside the file
        p = Provider(DATA)
        self.assertTrue(self.fetch(p)["reused"])
        self.assertEqual(p.calls, [])
        shutil.rmtree(self.folder())
        self.fetch(Provider(DATA))
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder().iterdir()})

    def test_symbols_without_bars_are_named(self):
        r = self.fetch(Provider({"AAA": DATA["AAA"]}))
        self.assertEqual(r["symbols_without_bars"], ["BBB"])
        for empty in (None, {}):
            shutil.rmtree(self.folder())
            r = self.fetch(lambda p: (200, json.dumps({"bars": empty, "next_page_token": None}).encode(), None))
            self.assertEqual(r["symbols_without_bars"], ["AAA", "BBB"])

    def test_an_interrupted_job_never_counts_and_starts_again(self):
        self.stops("gave up", Provider(DATA, faults={n: (500, b"", None) for n in range(2, 9)}))
        self.assertTrue((self.folder() / "page_00000.json.gz").exists())
        with self.assertRaises(H.HistoryError):
            H.load_job(self.folder())
        r = self.fetch(Provider(DATA, size=10))
        self.assertEqual((r["bars"], len(r["pages"])), ({"AAA": 4, "BBB": 2}, 1))

    def test_an_altered_store_is_never_replaced(self):
        for change in (lambda f: (f / "page_00000.json.gz").write_bytes(b"x"), lambda f: (f / "extra").write_text(""), lambda f: (f / "page_00001.json.gz").unlink()):
            shutil.rmtree(self.folder(), ignore_errors=True)
            self.fetch(Provider(DATA))
            change(self.folder())
            p = Provider(DATA)
            self.stops("altered", p)
            self.assertEqual(p.calls, [])

    def test_a_job_not_marked_complete_is_not_used(self):
        self.fetch(Provider(DATA))
        f = self.folder() / "job.json"
        f.write_text(f.read_text().replace('"complete": true', '"complete": false'))
        self.assertIsNone(H.verify_job(self.folder()))

    def test_retries(self):
        r = self.fetch(Provider(DATA, faults={1: (429, b"", 30.0), 2: (503, b"", None), 3: TimeoutError("key=SECRET"), 5: (429, b"", 9999.0)}))
        self.assertEqual((r["bars"]["AAA"], self.slept), (4, [30.0, 4.0, 8.0, 120.0]))
        for status in (400, 401, 403, 302, 404):
            p = Provider(DATA, faults={1: (status, b"SECRET", None)})
            shutil.rmtree(self.store)
            self.store.mkdir()
            self.stops("refused by the provider: HTTP %d" % status, p)
            self.assertEqual(len(p.calls), 1)
        p = Provider(DATA, faults={n: TimeoutError("SECRET") for n in range(1, 20)})
        with self.assertRaises(H.HistoryError) as c:
            self.fetch(p)
        self.assertEqual((len(p.calls), "SECRET" in str(c.exception)), (H.MAX_TRIES, False))

    def test_unusable_answers_are_refused(self):
        ok = bar("2025-01-02T05:00:00Z")
        def ans(bars, token=None, **kw):
            return lambda p: (200, json.dumps(dict({"bars": bars, "next_page_token": token}, **kw)).encode(), None)
        noc = {k: v for k, v in ok.items() if k != "c"}
        for text, t in (("form", lambda p: (200, b"<html>", None)), ("form", lambda p: (200, b"[]", None)), ("form", lambda p: (200, b'{"bars": {}}', None)),
                        ("form", ans([])), ("form", ans({}, token=5)), ("form", ans({}, token="")), ("not requested", ans({"ZZZ": [ok]})), ("not requested", ans({"AAA": {}})),
                        ("field", ans({"AAA": [noc]})), ("field", ans({"AAA": [dict(ok, c="10")]})), ("field", ans({"AAA": [dict(ok, v=True)]})), ("field", ans({"AAA": ["x"]})),
                        ("field", ans({"AAA": [dict(ok, t="2025-01-02")]})), ("form", lambda p: (200, json.dumps({"bars": {"AAA": [dict(ok, c=float("nan"))]}, "next_page_token": None}).encode(), None)),
                        ("order", ans({"AAA": [ok, ok]})), ("order", ans({"AAA": [bar("2025-01-03T05:00:00Z"), ok]})),
                        ("outside", ans({"AAA": [bar("2024-12-31T05:00:00Z")]})), ("outside", ans({"AAA": [bar("2025-02-02T05:00:00Z")]})),
                        ("repeated a page token", ans({}, token="same"))):
            with self.subTest(text=text):
                self.stops(text, t)

    def test_a_repeated_page_is_refused(self):
        page = {"AAA": [bar("2025-01-02T05:00:00Z")]}
        n = [0]
        def t(p):
            n[0] += 1
            return 200, json.dumps({"bars": page, "next_page_token": str(n[0])}).encode(), None
        self.stops("repeated or out of order", t)

    def test_a_period_that_has_not_ended_is_refused(self):
        j = self.job(end="2026-12-28")
        with self.assertRaises(H.HistoryError):
            self.fetch(Provider(DATA), job=j, now=datetime(2026, 12, 29, 5, 19, 58, tzinfo=timezone.utc))
        self.assertEqual(self.fetch(Provider(DATA), job=j, now=datetime(2026, 12, 29, 5, 19, 59, tzinfo=timezone.utc))["bars"]["AAA"], 4)

    def test_the_first_and_the_last_session_are_complete(self):
        """New York days, in winter, in summer and across both changes of the clock. The evening bars of the last day carry the
        next UTC date; the first bars of the next day must stay out."""
        ny = H.NEW_YORK
        for first, last, a, z in (("2025-01-02", "2025-01-31", "2025-01-02T05:00:00Z", "2025-02-01T04:59:59Z"), ("2025-07-01", "2025-07-31", "2025-07-01T04:00:00Z", "2025-08-01T03:59:59Z"),
                                  ("2025-03-07", "2025-03-10", "2025-03-07T05:00:00Z", "2025-03-11T03:59:59Z"), ("2025-10-31", "2025-11-03", "2025-10-31T04:00:00Z", "2025-11-04T04:59:59Z"),
                                  ("2025-03-09", "2025-03-09", "2025-03-09T05:00:00Z", "2025-03-10T03:59:59Z"), ("2025-11-02", "2025-11-02", "2025-11-02T04:00:00Z", "2025-11-03T04:59:59Z")):
            with self.subTest(first=first):
                self.setUp()
                f, l = date.fromisoformat(first), date.fromisoformat(last)
                at = lambda d, h, m=0: datetime(d.year, d.month, d.day, h, m, tzinfo=ny).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
                inside = [at(f, 0), at(f, 4)] + ([at(l, 9, 30)] if l > f else []) + [at(l, 16), at(l, 19, 45), at(l, 23, 59)]
                outside = [at(f - timedelta(1), 19, 45), at(f - timedelta(1), 23, 59), at(l + timedelta(1), 0), at(l + timedelta(1), 4)]
                p = Provider({"AAA": [bar(t) for t in sorted(inside + outside)]}, size=2)
                j = self.job(("AAA",), first, last)
                rec = self.fetch(p, job=j)
                self.assertEqual({(c["start"], c["end"]) for c in p.calls}, {(a, z)})
                self.assertEqual([t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in H.load_job(self.folder(j))["AAA"]["ts_utc"]], sorted(inside))
                self.assertEqual(rec["bars"], {"AAA": len(inside)})
                for t in outside:                                                  # a provider that ignores the limits is refused
                    self.setUp()
                    with self.assertRaises(H.HistoryError):
                        self.fetch(lambda _, t=t: (200, json.dumps({"bars": {"AAA": [bar(t)]}, "next_page_token": None}).encode(), None), job=j)

    def test_neighbouring_jobs_neither_overlap_nor_leave_a_gap(self):
        js = H.make_jobs([H.Instrument("AAA", D(2016, 1, 4), D(2025, 12, 31))], ["1Day"])
        t = lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))  # noqa: E731
        for x, y in zip(js, js[1:]):
            self.assertEqual(t(y.limits[0]) - t(x.limits[1]), timedelta(seconds=1))

    def test_rate(self):
        t, waits = [0.0], []
        lim = H.RateLimiter(150, lambda: t[0], lambda s: (waits.append(s), t.__setitem__(0, t[0] + s)))
        for _ in range(301):
            lim.wait()
        self.assertGreaterEqual(t[0], 120.0 - 1e-6)
        t[0] += 60
        n = len(waits)
        lim.wait()
        self.assertEqual(len(waits), n)


class Plan(Base):
    I = H.Instrument

    def test_jobs(self):
        js = H.make_jobs([self.I("AAA", D(2016, 1, 4), D(2017, 6, 30)), self.I("BBB", D(2016, 1, 4), D(2017, 6, 30)), self.I("WFM", D(2016, 1, 4), D(2017, 6, 30), D(2017, 6, 1))],
                         ["1Day", "15Min"], batch=2)
        self.assertEqual([(j.symbols, j.timeframe, j.start, j.end, j.asof) for j in js if j.timeframe == "1Day"],
                         [(("WFM",), "1Day", "2016-01-04", "2016-12-31", "2017-06-01"), (("AAA", "BBB"), "1Day", "2016-01-04", "2016-12-31", "2017-06-30"),
                          (("WFM",), "1Day", "2017-01-01", "2017-06-30", "2017-06-01"), (("AAA", "BBB"), "1Day", "2017-01-01", "2017-06-30", "2017-06-30")])
        self.assertEqual((len(js), len({j.key for j in js})), (8, 8))

    def test_one_ticker_of_two_companies_is_two_requests(self):
        js = H.make_jobs([self.I("Q", D(2016, 1, 4), D(2017, 1, 31)), self.I("Q", D(2025, 11, 3), D(2025, 12, 31))], ["1Day"])
        self.assertEqual([(j.start, j.asof) for j in js], [("2016-01-04", "2017-01-31"), ("2017-01-01", "2017-01-31"), ("2025-11-03", "2025-12-31")])

    def test_bad_plans(self):
        a, z = D(2020, 1, 2), D(2020, 2, 1)
        for ins, tf in (([self.I("aaa", a, z)], "1Day"), ([self.I("AAA&x=1", a, z)], "1Day"), ([self.I("AAA", z, a)], "1Day"), ([self.I("AAA", D(2015, 1, 2), z)], "1Day"),
                        ([self.I("AAA", a, z, D(2020, 2, 2))], "1Day"), ([self.I("AAA", a, z, D(2020, 1, 1))], "1Day"), ([self.I("AAA", a, z, D(2026, 1, 1))], "1Day"),
                        ([self.I("AAA", a, z), self.I("AAA", a, z)], "1Day"), ([self.I("AAA", a, z)], "5Min"), ([self.I("AAA", a, z), self.I("AAA", D(2019, 1, 2), z)], "1Day")):
            if len(ins) == 2 and ins[0].first != ins[1].first:
                continue
            with self.assertRaises(ValueError):
                H.make_jobs(ins, [tf])

    def test_estimate(self):
        e = H.estimate(H.make_jobs([self.I("S%s" % chr(65 + k), D(2025, 1, 1), D(2025, 12, 31)) for k in range(20)], ["1Day", "15Min"]))
        self.assertEqual(e, dict(jobs=2, bars_regular_hours=20 * 261 * 27, bars_upper=20 * 261 * 65, calls_upper=1 + 34, minutes_upper=0.2, gib_upper=0.01))


class Command(Base):
    LIST = [{"symbol": "AAA", "first": "2025-01-02", "last": "2025-01-31", "source": "index notices 2025"},
            {"symbol": "BBB", "first": "2025-01-02", "last": "2025-01-31", "source": "exchange delisting notice", "ended": True}]

    def go(self, *a, provider=None, env=None):
        f = self.store.parent / "i.json"
        f.write_text(json.dumps(self.LIST))
        o = io.StringIO()
        with redirect_stdout(o):
            rc = H.main([a[0], "--instruments", str(f), "--timeframes", "1Day", "--store", str(self.store), *a[1:]], transport=provider, env=env or {}, now=lambda: NOW)
        return rc, o.getvalue()

    def test_nothing_is_fetched_without_every_approval(self):
        p = Provider(DATA)
        for a in ((), ("--approval-ref", "yes"), ("--approval-ref", REF), ("--approval-ref", REF, "--max-jobs", "0"), ("--max-jobs", "9"), ("--approval-ref", REF + "x", "--max-jobs", "9")):
            self.assertEqual(self.go("download", *a, provider=p)[0], 2, a)
        self.assertEqual((p.calls, list(self.store.iterdir())), ([], []))
        self.assertEqual(self.go("plan", provider=p)[0], 0)
        self.assertEqual(p.calls, [])

    def test_a_list_of_survivors_or_without_a_source_is_refused(self):
        p, a, b = Provider(DATA), *self.LIST
        for bad, why in (([a, dict(b, ended=False)], "survivors"), ([a, {k: v for k, v in b.items() if k != "ended"}], "survivors"),
                         ([a, dict(b, source="")], "source"), ([a, dict(b, source="  ")], "source"), ([dict(a, source="Alpaca assets list"), b], "source"),
                         ([{k: v for k, v in a.items() if k != "source"}, b], "source")):
            self.LIST = bad
            rc, out = self.go("download", "--approval-ref", REF, "--max-jobs", "9", provider=p)
            self.assertEqual((rc, why in out.splitlines()[-1]), (2, True), out)
            self.assertIn(why, self.go("plan")[1])                               # the plan already says so
        for bad in (dict(b, ended="yes"), dict(b, ended=1), dict(b, source=7)):
            self.LIST = [a, bad]
            with self.assertRaises(ValueError):
                self.go("plan")
        self.assertEqual((p.calls, list(self.store.iterdir())), ([], []))

    def test_missing_keys_or_disk(self):
        ok = ("--approval-ref", REF, "--max-jobs", "1")
        rc, out = self.go("download", *ok, env={"ALPACA_KEY": "SECRETKEY"})
        self.assertEqual((rc, "SECRETKEY" in out, "not set" in out), (2, False, True))
        with unittest.mock.patch.object(H.shutil, "disk_usage", lambda p: type("U", (), dict(free=5 * 2 ** 30 - 1))()):
            self.assertIn("not enough free disk", self.go("download", *ok, provider=Provider(DATA))[1])

    def test_approved_run_and_verify(self):
        self.assertEqual(self.go("verify")[0], 1)
        rc, out = self.go("download", "--approval-ref", REF, "--max-jobs", "1", provider=Provider(DATA))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.go("verify")[0], 0)
        next(self.store.glob("*/*/page_00000.json.gz")).write_bytes(b"")
        self.assertEqual(self.go("verify")[0], 1)


# ─── what the provider leaves out ───────────────────────────────────────────
def calendar():
    rows, d = [], D(2024, 1, 2)
    while d <= D(2025, 12, 31):
        if d.weekday() < 5 and d not in (D(2024, 7, 4), D(2024, 12, 25), D(2025, 1, 1), D(2025, 7, 4), D(2025, 12, 25)):
            rows.append({"date": d.isoformat(), "open": "09:30", "close": "16:00"})
        d += timedelta(1)
    return calendar_from_rows(rows)


CAL = calendar()


def daily(a, b, drop=()):
    """Daily bars stamped at New York midnight, as the provider does."""
    ds = [d.date() for d in pd.date_range(a, b) if CAL.is_session(d.date()) and d.date() not in drop]
    return pd.DataFrame({"ts_utc": [pd.Timestamp(d, tz="America/New_York").tz_convert("UTC") for d in ds], "close": [float(i) for i in range(len(ds))]})


class Completeness(unittest.TestCase):
    E = Q.Expected("XYZ", D(2024, 1, 2), D(2024, 6, 28))

    def test_classes(self):
        c = lambda df: Q.classify(self.E, df, CAL)
        self.assertEqual(c(daily("2024-01-02", "2024-06-28")), "complete")
        self.assertEqual(c(daily("2024-01-04", "2024-06-26")), "complete")               # two sessions either way: a dating difference
        self.assertEqual(c(daily("2024-01-02", "2024-07-02")), "complete")
        self.assertEqual(c(None), "missing")
        self.assertEqual(c(daily("2024-01-02", "2024-06-28").iloc[:0]), "missing")
        self.assertEqual(c(daily("2025-01-02", "2025-06-28")), "missing")                # only another period
        self.assertEqual(c(daily("2024-01-02", "2024-06-25")), "cut_short")
        self.assertEqual(c(daily("2024-01-05", "2024-06-28")), "late_start")
        self.assertEqual(c(daily("2024-01-02", "2024-07-03")), "continues")
        self.assertEqual(c(daily("2024-01-02", "2024-06-28", [D(2024, 3, d) for d in (4, 5, 6)])), "gaps")

    def test_coverage(self):
        exp = [self.E, Q.Expected("AAA", D(2024, 1, 2), D(2024, 6, 28)), Q.Expected("BBB", D(2024, 1, 2), D(2024, 6, 28))]
        r = Q.delisted_coverage(exp, {"XYZ": daily("2024-01-02", "2024-06-28"), "AAA": daily("2024-01-02", "2024-03-01")}, CAL)
        self.assertEqual((r["companies"], r["complete"], r["counts"]), (3, 1, {"complete": 1, "cut_short": 1, "missing": 1}))
        with self.assertRaises(ValueError):
            Q.delisted_coverage([self.E, self.E], {}, CAL)

    def test_reused_ticker(self):
        two = pd.concat([daily("2024-01-02", "2024-03-01"), daily("2025-11-03", "2025-12-31")])
        self.assertEqual(Q.identity_segments(two, CAL), [(D(2024, 1, 2), D(2024, 3, 1)), (D(2025, 11, 3), D(2025, 12, 31))])
        halt = pd.concat([daily("2024-01-02", "2024-03-01"), daily("2024-03-29", "2024-05-01")])           # 20 sessions
        self.assertEqual(len(Q.identity_segments(halt, CAL)), 1)
        self.assertEqual(len(Q.identity_segments(pd.concat([daily("2024-01-02", "2024-03-01"), daily("2024-04-01", "2024-05-01")]), CAL)), 2)
        self.assertEqual(Q.identity_segments(two.iloc[:0], CAL), [])

    def test_rename(self):
        a, b, ch = daily("2024-01-02", "2024-06-07"), daily("2024-06-10", "2024-12-31"), D(2024, 6, 10)
        self.assertEqual(Q.rename_continuity(a, b, ch, CAL), [])
        self.assertEqual(Q.rename_continuity(a, daily("2024-06-12", "2024-12-31"), ch, CAL), ["2 session(s) missing at the change"])
        self.assertEqual(Q.rename_continuity(a.iloc[:0], b, ch, CAL), ["no bars before the change"])
        self.assertEqual(Q.rename_continuity(a, b.iloc[:0], ch, CAL), ["no bars after the change"])
        self.assertIn("a long silence inside the history", Q.rename_continuity(a, pd.concat([daily("2024-06-10", "2024-06-14"), daily("2024-10-01", "2024-12-31")]), ch, CAL))

    def test_rewritten_history(self):
        a, b = daily("2024-01-02", "2024-01-31"), daily("2024-01-02", "2024-02-02")
        self.assertEqual(Q.compare_downloads(a, b), dict(same=len(a), changed=0, removed=0, added=2))
        b.loc[3, "close"] = 99.0
        self.assertEqual(Q.compare_downloads(a, b.drop(index=[5]))["changed"], 1)
        self.assertEqual(Q.compare_downloads(a, b.drop(index=[5]))["removed"], 1)
        with self.assertRaises(ValueError):
            Q.compare_downloads(pd.concat([a, a]), b)
        v = a.assign(volume=1.0)
        self.assertEqual(Q.compare_downloads(v, v.assign(volume=2.0))["changed"], len(a))          # one field is enough

    def test_days_are_new_york_days(self):
        late = pd.DataFrame({"ts_utc": [pd.Timestamp("2024-01-03T00:30:00Z")], "close": [1.0]})     # 19:30 on 2 January in New York
        self.assertEqual(Q.identity_segments(late, CAL), [(D(2024, 1, 2), D(2024, 1, 2))])

    def test_verdict_rule(self):
        r = lambda n, share: dict(companies=n, share=share)
        v = lambda d, c=r(20, 1.0), n=0: Q.provider_verdict(d, c, rewritten_bars=n)
        self.assertEqual(v(r(40, 0.95))["verdict"], "KEEP")
        self.assertEqual(v(r(40, 0.94))["verdict"], "RECOMMEND_PAID")
        self.assertEqual(v(r(39, 1.0))["verdict"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(v(r(0, None))["verdict"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(v(r(40, 1.0), r(100, 0.98))["verdict"], "RECOMMEND_PAID")
        self.assertEqual(v(r(40, 1.0), r(0, None))["verdict"], "RECOMMEND_PAID")
        self.assertEqual((v(r(40, 1.0), n=3)["verdict"], len(v(r(40, 1.0), n=3)["notes"])), ("KEEP", 1))


if __name__ == "__main__":
    unittest.main()

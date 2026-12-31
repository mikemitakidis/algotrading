"""tools/historical_data/alpaca_history.py — M21 B01/A17/E05: historical bars from Alpaca, for research only.

What it guarantees, so that a study can rely on the files:
  * Every page is stored exactly as received (gzip, SHA-256) and never rewritten. Everything later is derived from it.
  * A job counts only when its LAST page arrived (no next_page_token). A partial job is discarded and fetched again.
  * Prices are requested raw (``adjustment=raw``) from the full US tape (``feed=sip``). Split and dividend adjustment is
    done later with dated corporate actions, so nothing known only afterwards enters a past price.
  * The company is pinned by ``asof``: a ticker is resolved on a stated date inside the company's own dates, never later, so
    a later owner of the ticker or a later rename cannot enter an earlier history.
  * Days are New York days with exact limits: from midnight to 23:59:59 New York time, sent as UTC instants. A bare date
    would leave it to the provider whether the last session is included, and the UTC day ends at 19:00 or 20:00 in New York.
  * A download needs a list that names an independent source for every company and contains companies that have ended. A
    list of survivors is refused.
  * Each request leaves at least MIN_AGE between its end and now (free plan: no SIP data younger than 15 minutes).

``plan`` is offline: jobs, bars, pages, time and disk. ``download`` refuses to start without an approval reference, a
job limit and enough free disk. NO DOWNLOAD IS AUTHORISED YET (Issue #43). Keys come from ALPACA_KEY / ALPACA_SECRET and
are never printed or stored.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import time as clock
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

URL = "https://data.alpaca.markets/v2/stocks/bars"
FIRST_DAY = date(2016, 1, 4)                    # the provider's coverage begins in January 2016
PAGE_LIMIT = 10000                              # bars per page over ALL symbols (documented maximum)
CALLS_PER_MIN = 150                             # free plan: 200; the rest is headroom
MIN_AGE = timedelta(minutes=20)
RETRY = (429, 500, 502, 503, 504)
MAX_TRIES = 6
APPROVAL = r"https://github\.com/mikemitakidis/algotrading/issues/(3|43)#issuecomment-[0-9]+"
# Bars per full session with extended hours (upper bound) and in regular hours only.
BARS_PER_DAY = {"1Day": (1, 1), "15Min": (64, 26), "1Min": (960, 390)}
STORED_BYTES_PER_BAR = 30                       # gzip JSON estimate; the pilot replaces it with a measured figure
NEW_YORK = ZoneInfo("America/New_York")
FIELDS = ("t", "o", "h", "l", "c", "v", "n", "vw")


class HistoryError(RuntimeError):
    """The job cannot be completed as requested. str() never contains a credential."""


@dataclass(frozen=True)
class Instrument:
    symbol: str
    first: date          # first and last day wanted for this company
    last: date
    asof: Optional[date] = None      # day on which the ticker meant this company; None = the last day
    ended: bool = False              # the company stopped trading under this ticker on `last`
    source: str = ""                 # where the dates come from: not the provider whose coverage is being judged


@dataclass(frozen=True)
class Job:
    symbols: Tuple[str, ...]
    timeframe: str
    start: str
    end: str
    asof: str

    @property
    def limits(self) -> Tuple[str, str]:
        """First and last second of the New York days start..end, in UTC. The provider's `end` is inclusive."""
        z = lambda d, t: datetime.combine(date.fromisoformat(d), t, NEW_YORK).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        return z(self.start, clock(0, 0, 0)), z(self.end, clock(23, 59, 59))

    @property
    def params(self) -> Dict[str, Any]:
        a, z = self.limits
        return dict(symbols=",".join(self.symbols), timeframe=self.timeframe, start=a, end=z, asof=self.asof,
                    adjustment="raw", feed="sip", sort="asc", limit=PAGE_LIMIT)

    @property
    def key(self) -> str:
        return hashlib.sha256(json.dumps(self.params, sort_keys=True).encode()).hexdigest()[:20]


def make_jobs(instruments: Sequence[Instrument], timeframes: Sequence[str], *, batch: int = 20) -> List[Job]:
    """One job per calendar year, timeframe and group of symbols that share dates and asof."""
    seen, jobs = set(), []
    for i in instruments:
        if not re.fullmatch(r"[A-Z]{1,5}(\.[A-Z]{1,2})?", i.symbol):
            raise ValueError("unusable symbol")
        if i.first > i.last or i.first < FIRST_DAY:
            raise ValueError("%s: dates outside the provider's coverage or reversed" % i.symbol)
        if i.asof is not None and not i.first <= i.asof <= i.last:
            raise ValueError("%s: asof lies outside the company's own dates" % i.symbol)
        if (i.symbol, i.first, i.last) in seen:
            raise ValueError("%s is listed twice for the same dates" % i.symbol)
        seen.add((i.symbol, i.first, i.last))
    for tf in timeframes:
        if tf not in BARS_PER_DAY:
            raise ValueError("timeframe %s is not planned" % tf)
        groups: Dict[Tuple[str, str, str], List[str]] = {}
        for i in instruments:
            for y in range(i.first.year, i.last.year + 1):
                a, z = max(i.first, date(y, 1, 1)), min(i.last, date(y, 12, 31))
                groups.setdefault((a.isoformat(), z.isoformat(), (i.asof or i.last).isoformat()), []).append(i.symbol)
        for (a, z, asof), syms in sorted(groups.items()):
            syms = sorted(syms)
            if len(set(syms)) != len(syms):
                raise ValueError("one ticker is wanted twice for the same days")
            jobs += [Job(tuple(syms[k:k + batch]), tf, a, z, asof) for k in range(0, len(syms), batch)]
    return jobs


def estimate(jobs: Iterable[Job]) -> Dict[str, Any]:
    """Upper (extended hours) and regular-hours volumes. Weekdays stand for sessions, so both are slightly high."""
    hi = lo = pages = n = 0
    for j in jobs:
        a, z = date.fromisoformat(j.start), date.fromisoformat(j.end)
        days = sum((a + timedelta(d)).weekday() < 5 for d in range((z - a).days + 1))
        up, reg = BARS_PER_DAY[j.timeframe]
        h = len(j.symbols) * days * up
        n, hi, lo, pages = n + 1, hi + h, lo + len(j.symbols) * days * reg, pages + max(1, -(-h // PAGE_LIMIT))
    return dict(jobs=n, bars_regular_hours=lo, bars_upper=hi, calls_upper=pages, minutes_upper=round(pages / CALLS_PER_MIN, 1),
                gib_upper=round(hi * STORED_BYTES_PER_BAR / 2 ** 30, 2))


class RateLimiter:
    def __init__(self, per_minute: int = CALLS_PER_MIN, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.gap, self.clock, self.sleep, self.next = 60.0 / per_minute, clock, sleep, None

    def wait(self) -> None:
        now = self.clock()
        if self.next is not None and now < self.next:
            self.sleep(self.next - now)
            now = self.next
        self.next = now + self.gap


# transport(params) -> (HTTP status, body bytes, Retry-After seconds or None)
Transport = Callable[[Mapping[str, Any]], Tuple[int, bytes, Optional[float]]]


def _not_json(name: str) -> None:
    raise ValueError("%s is not a number" % name)               # NaN and Infinity are not JSON


def _parse_page(body: bytes, job: Job, last: Dict[str, str]) -> Tuple[Dict[str, int], Optional[str]]:
    """Bars per symbol and the next token. Anything unexpected refuses the page."""
    try:
        d = json.loads(body, parse_constant=_not_json)
        bars, token = d["bars"], d["next_page_token"]
    except (ValueError, KeyError, TypeError):
        raise HistoryError("the response has an unexpected form")
    if bars is None:
        bars = {}
    if not isinstance(bars, dict) or not (token is None or (isinstance(token, str) and token)):
        raise HistoryError("the response has an unexpected form")
    n = {}
    for sym, rows in bars.items():
        if sym not in job.symbols or not isinstance(rows, list):
            raise HistoryError("the response contains a symbol that was not requested")
        for b in rows:
            t = b.get("t") if isinstance(b, dict) else None
            if not isinstance(t, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", t) or any(
                    not isinstance(b.get(k), (int, float)) or isinstance(b.get(k), bool) for k in FIELDS[1:]):
                raise HistoryError("a bar has a missing or unusable field")
            if t <= last.get(sym, ""):
                raise HistoryError("bars are repeated or out of order")
            if not job.limits[0] <= t <= job.limits[1]:
                raise HistoryError("a bar lies outside the requested dates")
            last[sym] = t
        n[sym] = len(rows)
    return n, token


def _write(p: Path, data: bytes) -> None:
    t = p.with_name(p.name + ".tmp")
    with open(t, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(t, p)


def verify_job(folder: Path) -> Optional[Dict[str, Any]]:
    """The record of a complete job whose files are all unchanged, else None."""
    try:
        rec = json.loads((folder / "job.json").read_text())
        names = [p["file"] for p in rec["pages"]]
        ok = (rec["complete"] is True and sorted(names + ["job.json"]) == sorted(p.name for p in folder.iterdir())
              and all(hashlib.sha256((folder / p["file"]).read_bytes()).hexdigest() == p["sha256"] for p in rec["pages"]))
        return rec if ok else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def fetch_job(job: Job, store: Path, transport: Transport, limiter: RateLimiter, *, now: Callable[[], datetime],
              sleep: Callable[[float], None] = time.sleep) -> Dict[str, Any]:
    folder = store / job.timeframe / job.key
    if folder.exists():
        rec = verify_job(folder)
        if rec is not None and rec["params"] == job.params:
            return dict(rec, reused=True)
        if (folder / "job.json").exists():
            raise HistoryError("a stored job was altered; it is kept for inspection and not replaced")
        shutil.rmtree(folder)                                    # an interrupted job: start again
    if datetime.fromisoformat(job.limits[1].replace("Z", "+00:00")) > now() - MIN_AGE:
        raise HistoryError("the period has not ended yet")
    folder.mkdir(parents=True)
    pages, counts, last, tokens, token = [], {s: 0 for s in job.symbols}, {}, set(), None
    while True:
        params = dict(job.params, **({"page_token": token} if token else {}))
        for attempt in range(1, MAX_TRIES + 1):
            limiter.wait()
            try:
                status, body, after = transport(params)
            except Exception as e:
                status, body, after = 0, b"", None
                why = "no answer (%s)" % type(e).__name__
            else:
                why = "HTTP %s" % status
            if status == 200:
                break
            if status and status not in RETRY:
                raise HistoryError("refused by the provider: %s" % why)
            if attempt == MAX_TRIES:
                raise HistoryError("gave up after %d tries: %s" % (MAX_TRIES, why))
            sleep(min(120.0, max(float(after or 0), 2.0 ** attempt)))
        n, token = _parse_page(body, job, last)
        name, gz = "page_%05d.json.gz" % len(pages), gzip.compress(body, 6, mtime=0)
        _write(folder / name, gz)
        pages.append(dict(file=name, sha256=hashlib.sha256(gz).hexdigest(), body_sha256=hashlib.sha256(body).hexdigest(), bars=sum(n.values())))
        for s, k in n.items():
            counts[s] += k
        if token is None:
            break
        if token in tokens:
            raise HistoryError("the provider repeated a page token")
        tokens.add(token)
    rec = dict(complete=True, job=asdict(job), params=job.params, url=URL, fetched_at_utc=now().isoformat(), pages=pages, bars=counts,
               symbols_without_bars=sorted(s for s, k in counts.items() if not k))
    _write(folder / "job.json", json.dumps(rec, indent=1, sort_keys=True).encode())
    return dict(rec, reused=False)


def load_job(folder: Path):
    """The bars of a verified job: symbol -> DataFrame (ts_utc, open … vwap)."""
    import pandas as pd
    rec = verify_job(folder)
    if rec is None:
        raise HistoryError("the stored job is incomplete or altered")
    rows: Dict[str, List[dict]] = {}
    for p in rec["pages"]:
        for s, r in (json.loads(gzip.decompress((folder / p["file"]).read_bytes()))["bars"] or {}).items():
            rows.setdefault(s, []).extend(r)
    names = dict(zip(FIELDS, ("ts_utc", "open", "high", "low", "close", "volume", "trades", "vwap")))
    out = {}
    for s, r in rows.items():
        df = pd.DataFrame(r)[list(FIELDS)].rename(columns=names)
        df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
        out[s] = df
    return out


def http_transport(key: str, secret: str, timeout: float = 60.0) -> Transport:
    import requests
    s = requests.Session()
    s.headers.update({"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept-Encoding": "gzip"})

    def get(params):
        r = s.get(URL, params=params, timeout=timeout, allow_redirects=False)
        try:
            after: Optional[float] = float(r.headers.get("Retry-After", ""))
        except ValueError:
            after = None
        return r.status_code, r.content, after
    return get


def read_instruments(path: str) -> List[Instrument]:
    """JSON list of {symbol, first, last, asof?, ended?, source?}."""
    d = lambda v: date.fromisoformat(v) if v else None  # noqa: E731
    rows = json.loads(Path(path).read_text())
    if any(not isinstance(r.get("ended", False), bool) or not isinstance(r.get("source", ""), str) for r in rows):
        raise ValueError("ended must be true or false, and source a text")
    return [Instrument(r["symbol"], d(r["first"]), d(r["last"]), d(r.get("asof")), r.get("ended", False), r.get("source", "").strip()) for r in rows]


def cohort_problem(instruments: Sequence[Instrument]) -> Optional[str]:
    """Why this list cannot be used for a study, or None. It cannot prove that the list is complete; the review does that."""
    if any(not i.source or "alpaca" in i.source.lower() for i in instruments):
        return "every company needs a source for its dates that is not the provider itself"
    if not any(i.ended for i in instruments):
        return "the list holds no company that has ended: a history of survivors looks better than it was"
    return None


def main(argv: Optional[Sequence[str]] = None, *, transport: Optional[Transport] = None, env: Optional[Mapping[str, str]] = None,
         now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> int:
    ap = argparse.ArgumentParser(description="historical bars for research")
    ap.add_argument("action", choices=("plan", "download", "verify"))
    ap.add_argument("--instruments")
    ap.add_argument("--timeframes", default="1Day,15Min")
    ap.add_argument("--store")
    ap.add_argument("--approval-ref", default="")
    ap.add_argument("--max-jobs", type=int, default=0, help="the number of jobs that was approved")
    a = ap.parse_args(argv)
    env = os.environ if env is None else env
    if a.action == "verify":
        folders = sorted(p for p in Path(a.store).glob("*/*") if p.is_dir())
        bad = [p for p in folders if verify_job(p) is None]
        print("%d job(s), %d incomplete or altered" % (len(folders), len(bad)))
        return 1 if bad or not folders else 0
    instruments = read_instruments(a.instruments)
    jobs = make_jobs(instruments, a.timeframes.split(","))
    est = estimate(jobs)
    print(json.dumps(dict(est, companies=len(instruments), ended=sum(i.ended for i in instruments), list_problem=cohort_problem(instruments))))
    if a.action == "plan":
        return 0
    store = Path(a.store or "")
    try:
        if not re.fullmatch(APPROVAL, a.approval_ref):
            raise HistoryError("a download needs --approval-ref <the approval comment>")
        if cohort_problem(instruments):
            raise HistoryError(cohort_problem(instruments))
        if not 0 < len(jobs) <= a.max_jobs:
            raise HistoryError("the plan has %d jobs; %d are approved" % (len(jobs), a.max_jobs))
        if not a.store or not store.is_dir():
            raise HistoryError("--store must be an existing folder")
        if shutil.disk_usage(store).free < est["gib_upper"] * 2 ** 30 * 2 + 5 * 2 ** 30:
            raise HistoryError("not enough free disk (twice the estimate plus 5 GiB)")
        if transport is None:
            if not env.get("ALPACA_KEY") or not env.get("ALPACA_SECRET"):
                raise HistoryError("ALPACA_KEY and ALPACA_SECRET are not set")
            transport = http_transport(env["ALPACA_KEY"], env["ALPACA_SECRET"])
        lim, done = RateLimiter(), 0
        for j in jobs:
            fetch_job(j, store, transport, lim, now=now)
            done += 1
        print("COMPLETE: %d job(s)" % done)
        return 0
    except HistoryError as e:
        print("STOPPED: %s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())

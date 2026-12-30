"""tools/operations/market_calendar.py — M21 C-4: the frozen US exchange calendar for the paper period.

The file lists the CLOSED days, not the trading days: every other weekday is a trading day. Two sources must agree, or nothing
is judged at all:
  * the file, taken from the exchange's published list; its digest is part of the registration;
  * ``exchange_days``, the exchange's own holiday rules, calculated here for the year.
So neither a forgotten entry nor an invented one can hide a day. A closure that follows no rule (a day of mourning, a storm)
has no place here on purpose: such a day simply does not count, and it ends a row of unattended days.
Offline, read-only.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Set, Tuple

FILE = Path(__file__).resolve().with_name("us_market_calendar_2027.json")


def exchange_days(year: int) -> Tuple[Set[str], Dict[str, str]]:
    """Closed weekdays and early closes of the New York Stock Exchange by its rules (as they are since 2022)."""
    if year < 2022:
        raise ValueError("the rules are known only from 2022 on")

    def nth(month: int, weekday: int, n: int) -> date:
        d = date(year, month, 1)
        return d + timedelta((weekday - d.weekday()) % 7 + 7 * (n - 1))

    def seen(d: date) -> date:                                  # Saturday: the Friday before; Sunday: the Monday after
        return d - timedelta(1) if d.weekday() == 5 else d + timedelta(1) if d.weekday() == 6 else d
    a, b, c = year % 19, year // 100, year % 100                # Easter Sunday (Meeus, Jones, Butcher)
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    k = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    x = h + k - 7 * ((a + 11 * h + 22 * k) // 451) + 114
    good_friday = date(year, x // 31, x % 31 + 1) - timedelta(2)
    memorial = nth(5, 0, 5) if nth(5, 0, 5).month == 5 else nth(5, 0, 4)
    thanksgiving = nth(11, 3, 4)
    closed = {nth(1, 0, 3), nth(2, 0, 3), good_friday, memorial, seen(date(year, 6, 19)), seen(date(year, 7, 4)), nth(9, 0, 1), thanksgiving, seen(date(year, 12, 25))}
    if date(year, 1, 1).weekday() != 5:                         # a New Year's Day on a Saturday is not made up for
        closed.add(seen(date(year, 1, 1)))
    early = {thanksgiving + timedelta(1)} | {d for d in (date(year, 7, 3), date(year, 12, 24)) if d.weekday() < 5 and d not in closed}
    return {d.isoformat() for d in closed}, {d.isoformat(): "13:00" for d in early}


def verify(c: Mapping[str, Any]) -> None:
    """The calendar must be one full year and say exactly what the exchange's rules say."""
    try:
        year = date.fromisoformat(c["first"]).year
        closed, early = exchange_days(year)
        frame = (c["first"], c["last"], c["open"], c["close"]) == ("%d-01-01" % year, "%d-12-31" % year, "09:30", "16:00")
        wrong = sorted(set(c["closed"]) ^ closed | {d for d in {*c["early_close"], *early} if c["early_close"].get(d) != early.get(d)})
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError("the calendar is incomplete (%s)" % type(e).__name__)
    if not frame:
        raise ValueError("the calendar must cover one full year with the exchange's normal hours")
    if wrong:
        raise ValueError("the calendar differs from the exchange's rules on %s" % ", ".join(wrong[:5]))


def load(path: Path = FILE) -> Tuple[Dict[str, Any], str]:
    """The checked calendar and its digest. Raises ValueError if the file is not usable."""
    raw = path.read_bytes()

    def once(pairs):
        d = dict(pairs)
        if len(d) != len(pairs):
            raise ValueError("the calendar names something twice")
        return d
    c = json.loads(raw, object_pairs_hook=once)
    try:
        first, last = date.fromisoformat(c["first"]), date.fromisoformat(c["last"])
        full = time.fromisoformat(c["open"]) < time.fromisoformat(c["close"])
        for d in list(c["closed"]) + list(c["early_close"]):
            day = date.fromisoformat(d)
            if day.isoformat() != d or not first <= day <= last or day.weekday() > 4:
                raise ValueError("%s is not a weekday of the calendar" % d)
        good = first <= last and full and all(isinstance(v, str) and v.strip() for v in c["closed"].values()) and not set(c["closed"]) & set(c["early_close"]) \
            and all(time.fromisoformat(c["open"]) < time.fromisoformat(v) < time.fromisoformat(c["close"]) for v in c["early_close"].values())
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError("the calendar is incomplete (%s)" % type(e).__name__)
    if not good:
        raise ValueError("the calendar contradicts itself")
    verify(c)
    return c, hashlib.sha256(raw).hexdigest()


def sessions(c: Mapping[str, Any], start: date, end: date) -> List[Dict[str, str]]:
    """Every trading day from start to end. Refuses dates the calendar does not cover: an unknown day is never "no session"."""
    if start < date.fromisoformat(c["first"]) or end > date.fromisoformat(c["last"]):
        raise ValueError("the calendar does not cover the whole period")
    out, d = [], start
    while d <= end:
        k = d.isoformat()
        if d.weekday() < 5 and k not in c["closed"]:
            out.append(dict(date=k, open=c["open"], close=c["early_close"].get(k, c["close"])))
        d += timedelta(1)
    return out

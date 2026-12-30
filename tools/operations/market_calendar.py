"""tools/operations/market_calendar.py — M21 C-4: the frozen US exchange calendar for the paper period.

The file lists the CLOSED days, not the trading days: every other weekday is a trading day. A forgotten entry therefore shows up
as a day without scans, which does not count; it can never disappear silently. Its digest is part of the registration.
Offline, read-only.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, Collection, Dict, List, Mapping, Tuple

FILE = Path(__file__).resolve().with_name("us_market_calendar_2027.json")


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
    return c, hashlib.sha256(raw).hexdigest()


def sessions(c: Mapping[str, Any], start: date, end: date, without: Collection[str] = ()) -> List[Dict[str, str]]:
    """Every trading day from start to end. Refuses dates the calendar does not cover: an unknown day is never "no session"."""
    if start < date.fromisoformat(c["first"]) or end > date.fromisoformat(c["last"]):
        raise ValueError("the calendar does not cover the whole period")
    out, d = [], start
    while d <= end:
        k = d.isoformat()
        if d.weekday() < 5 and k not in c["closed"] and k not in without:
            out.append(dict(date=k, open=c["open"], close=c["early_close"].get(k, c["close"])))
        d += timedelta(1)
    return out

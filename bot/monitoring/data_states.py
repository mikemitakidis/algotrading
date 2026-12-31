"""M21 A14 (RD-12b) - the data states the paper loop actually used, for the freshness check.

The loop saves one record per scan in its own journal (table ``loop_data_states``): for
every symbol it scanned, the WP5 state (VALID / STALE / MISSING ...) of the bar it used on
each timeframe (``tools.signal_scoring.evidence.cycle_data_states``). The monitor reads the newest record, read-only. It downloads no prices,
so it judges the same data the loop traded on.

A missing, old, future-dated, unreadable or malformed record is UNKNOWN, never "fresh".
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from bot.monitoring.checks import MAX_CLOCK_LEAD, _parse

STATES = ("VALID", "INCOMPLETE", "STALE", "UNVERIFIED", "INVALID", "MISSING")
States = Dict[str, Dict[str, str]]


def _valid(states: Any) -> bool:
    return (isinstance(states, dict) and bool(states)
            and all(isinstance(k, str) and isinstance(per, dict) and per
                    and all(isinstance(t, str) and s in STATES for t, s in per.items())
                    for k, per in states.items()))


def read_states(journal_db: str, *, now: datetime, max_age: timedelta
                ) -> Tuple[Optional[States], str]:
    """(states, "") from the newest record, or (None, reason)."""
    path = str(journal_db).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    try:
        c = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
        try:
            row = c.execute("SELECT decided_at_utc, states_json, reason FROM loop_data_states "
                            "ORDER BY id DESC LIMIT 1").fetchone()
        finally:
            c.close()
    except sqlite3.Error as e:
        return None, ("the loop has saved no data record" if "no such table" in str(e)
                      else "the loop's data record is unreadable")
    if row is None:
        return None, "the loop has saved no data record"
    at = _parse(row[0])
    if at is None or at - now > MAX_CLOCK_LEAD:
        return None, "the loop's data record has an unusable time"
    if now - at > max_age:
        return None, "the loop's newest data record is %d min old" % ((now - at).total_seconds() // 60)
    if row[1] is None:
        return None, "the loop could not judge its data: %s" % row[2]
    try:
        states = json.loads(row[1])
    except ValueError:
        states = None
    if not _valid(states):
        return None, "the loop's data record is malformed"
    return states, ""


__all__ = ["STATES", "read_states"]

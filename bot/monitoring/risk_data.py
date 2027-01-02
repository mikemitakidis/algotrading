"""M21 PR-d — monitoring check: is the paper loop blocked by missing or stale risk data?

Since PR-c the loop refreshes the paper account's exposure and P&L before every M14
call, and M14 blocks when that data is missing or too old. Both failures are safe (no
trade) but silent: the loop just keeps recording a blocked entry. This check reads the
loop journal's cycle reasons (already loaded read-only by bot.monitoring.probe) and
alarms when the most recent cycles were all blocked for a data reason.

Pure functions, no I/O. Severity WARN: stale data can stop trading, never cause it.

R56-1: ``check_permanent_stop`` is CRITICAL and ignores the market hours: the loop has stopped for good and only the
operator's signature starts it again. It asks the record that the loop itself obeys (``read_stop``: bot.paper_loop_d2.risk_halt and
stop_witness, read-only, signatures checked), not the last scan: a stop can exist without any scan, and a scan proves nothing about
later. What cannot be read, was never there or is old is UNKNOWN, never OK.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, Mapping, Optional, Sequence

from bot.monitoring.checks import ALARM, CRITICAL, OK, UNKNOWN, WARN, CheckResult, _parse

CHECK = "risk_data_blocks"
STOP_CHECK = "permanent_stop"
M14_STOP_CHECK = "m14_permanent_stop"
DATA_BLOCK_REASONS = (
    "exposure_stale", "exposure_unknown", "daily_pnl_unknown",
    "combined_exposure_unknown", "global_open_positions_unknown",
    "global_daily_loss_unknown",
)


def is_data_block(reason: Any) -> bool:
    """``reason`` is a loop_cycles.reason; the loop records a risk-gate refusal
    as ``risk:<gate reason>`` (bot.paper_loop_d2.scheduler)."""
    if not isinstance(reason, str):
        return False
    if reason.startswith("risk:"):
        reason = reason[len("risk:"):]
    if reason.startswith(("risk_refresh_block:", "risk_refresh_error:")):
        return True
    if reason.startswith("risk_authority_block:"):
        codes = reason.split(":", 1)[1].split(",")
        return any(c in DATA_BLOCK_REASONS for c in codes)
    return False


def check_risk_data_blocks(cycles: Sequence[Mapping[str, Any]], *,
                           market_open: Optional[bool], consecutive: int = 2) -> CheckResult:
    """ALARM when the ``consecutive`` most recent cycles were all blocked by missing or
    stale risk data (refresh refused, or M14 data/freshness reasons)."""
    if market_open is False:
        return CheckResult(CHECK, OK, WARN, "market closed")
    recent = sorted((c for c in cycles if c.get("started_at_utc")),
                    key=lambda c: str(c.get("started_at_utc")), reverse=True)[:consecutive]
    if len(recent) == consecutive and all(is_data_block(c.get("reason")) for c in recent):
        return CheckResult(CHECK, ALARM, WARN,
                           "last %d cycles blocked by risk data: %s"
                           % (consecutive, "; ".join(str(c.get("reason")) for c in recent)))
    return CheckResult(CHECK, OK, WARN, "recent cycles not blocked by risk data")


def read_stop(journal_db: str, *, m14: bool = False) -> Dict[str, Any]:
    """The loop's record in its journal, or M14's own in signals.db (``m14``).
    {"blocked": why the loop opens no new trade or None, "as_of": time of its latest reading of the account, "error": why nothing is known or None}."""
    from bot.paper_loop_d2 import risk_halt, stop_witness
    store = risk_halt.M14 if m14 else risk_halt.LOOP
    path = str(journal_db).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    try:
        c = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=10)
        try:
            who = risk_halt.real_accounts(c, store)
            if len(who) != 1:
                return dict(blocked=None, as_of=None, error="no reading of the account yet" if not who else "readings of %d accounts" % len(who))
            me = risk_halt.own_id(c, store)
            s = risk_halt.look(c, account=who[0][0], data_source=who[0][1], limit=risk_halt.MAX_DRAWDOWN, is_signed=lambda e, before: risk_halt.signed(e, before, me, store), store=store)
            lost = stop_witness.why_not_latest(c, stop_witness.place(journal_db), store)
        finally:
            c.close()
    except (sqlite3.Error, TypeError) as e:
        return dict(blocked=None, as_of=None, error="the record of permanent stops cannot be read: %s" % type(e).__name__)
    blocked = s["blocked"]
    if lost and not str(blocked).startswith("risk_halt:"):
        blocked = "risk_halt_unknown:%s:%s" % (stop_witness.NOT_LATEST, lost)
    return dict(blocked=blocked, as_of=s["as_of"], error=None)


def check_permanent_stop(stop: Mapping[str, Any], *, now: datetime, market_open: Optional[bool], max_age: Optional[timedelta], name: str = STOP_CHECK) -> CheckResult:
    """``max_age`` None: readings come only when they are needed (M14 reads before each new trade), so an old one is normal."""
    if stop.get("error"):
        return CheckResult(name, UNKNOWN, CRITICAL, str(stop["error"]))
    blocked = stop.get("blocked")
    if blocked:
        return CheckResult(name, ALARM, CRITICAL, "the paper loop opens no new trade until the operator signs: %s" % blocked)
    at = _parse(stop.get("as_of"))
    if at is None or at - now > timedelta(minutes=5):
        return CheckResult(name, UNKNOWN, CRITICAL, "the time of the latest reading of the account is not usable")
    if max_age is not None and market_open is not False and now - at > max_age:
        return CheckResult(name, UNKNOWN, CRITICAL, "no reading of the account since %s" % at.strftime("%d %b %H:%M UTC"))
    return CheckResult(name, OK, CRITICAL, "no permanent stop; latest reading %s" % at.strftime("%d %b %H:%M UTC"))


__all__ = ["check_permanent_stop", "read_stop", "STOP_CHECK", "M14_STOP_CHECK", "check_risk_data_blocks", "is_data_block", "CHECK", "DATA_BLOCK_REASONS"]

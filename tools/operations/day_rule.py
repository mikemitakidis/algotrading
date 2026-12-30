"""tools/operations/day_rule.py — M21 C-4/B-3 (RD-11): which paper-trading days count, decided by a rule fixed BEFORE day 1.

PROPOSAL, not yet agreed. The numbers in ``Rule`` are decisions for the operator and the reviewer. Once agreed, the digest
printed by ``register`` is posted on GitHub before the first day; its server time proves that the rule came first.

A day QUALIFIES only if every point holds; what cannot be read is UNKNOWN and does not count:
  1. it is a US trading day of the exchange calendar (half days count with their own hours);
  2. the loop ran in nearly every 15-minute slot of the session, and none of its runs was interrupted;
  3. it was able to trade: almost no slot was blocked for a technical reason (no authorisation, no data, no broker, open review).
     "No good candidate" and "a trade is already open" are normal results, not failures. An unknown reason counts as technical;
  4. the monitor is PROVEN to have run through the session (a dead monitor raises no alarm);
  5. no critical alarm was open or raised in the session, planned drills included: do drills on other days;
  6. the running system is the registered one. A change starts both counts again from zero.
The 10 unattended days in a row may be among the 20 qualifying days (RD-11). Profit or loss never decides whether a day counts.

  python -m tools.operations.day_rule register --setup <digest> --start YYYY-MM-DD
  python -m tools.operations.day_rule judge --data data --monitor-log logs/monitoring.log --calendar rows.json --setups setups.json --setup <digest> --start YYYY-MM-DD
Read-only. No broker, no network. Exit 0 = both targets reached; 1 = not yet; 2 = could not run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
QUALIFIES, FAILS, UNKNOWN = "QUALIFIES", "DOES NOT QUALIFY", "UNKNOWN"
# Results of a scan that worked. Everything else is technical, also a reason this rule has never seen.
NORMAL = ("no_candidate", "max_open_trades", "daily_entry_cap", "entry_drift", "price_outside_bracket", "notional_cap")
# M14 said no because a limit was reached: also a normal result. Any other answer of M14 (unknown, old, switched off) is technical.
RISK_LIMITS = ("amount_below_min", "broker_capital_cap_exceeded", "broker_daily_loss_exceeded", "broker_open_positions_exceeded", "combined_exposure_cap_exceeded",
               "concentration_cap_exceeded", "daily_loss_block_active", "drawdown_throttle_hit", "global_capital_cap_exceeded", "global_daily_loss_exceeded",
               "global_open_positions_exceeded", "single_trade_cap_exceeded", "spread_too_wide")


@dataclass(frozen=True)
class Rule:
    version: int = 1
    slot_minutes: int = 15
    max_missing_slots: int = 1             # of 26 on a full day
    max_technical_slots: int = 2           # half an hour
    max_monitor_gap_minutes: int = 15      # it runs every 5 minutes
    days_in_a_row: int = 10
    qualifying_days: int = 20
    # The question about the result. It is asked once, and only when there is enough evidence.
    metric: str = "lower 95% confidence limit of the mean net result per trade in R, after all fees"
    better_than: float = 0.0
    min_closed_trades: int = 200

    @property
    def digest(self) -> str:
        return digest(asdict(self))


def digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def registration(rule: Rule, setup: str, start: date) -> Dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{64}", setup):
        raise ValueError("setup must be a sha256 digest")
    body = dict(rule=asdict(rule), normal_reasons=list(NORMAL), risk_limits=list(RISK_LIMITS), setup=setup, first_day=start.isoformat())
    return dict(body, digest=digest(body))


def session(row: Mapping[str, str]) -> Tuple[datetime, datetime]:
    """Open and close of one calendar row (New York times) in UTC."""
    d = date.fromisoformat(row["date"])
    a, z = (datetime.combine(d, time.fromisoformat(row[k]), NY).astimezone(timezone.utc) for k in ("open", "close"))
    if not a < z:
        raise ValueError("the calendar row is not usable")
    return a, z


def slots(a: datetime, z: datetime, minutes: int) -> List[str]:
    """The loop's own cycle keys for every slot that begins inside the session."""
    step, t = timedelta(minutes=minutes), a.replace(minute=0, second=0, microsecond=0)
    while t < a:
        t += step
    out = []
    while t < z:
        out.append("slot:" + t.strftime("%Y-%m-%dT%H:%MZ"))
        t += step
    return out


def technical(outcome: Any, reason: Any) -> bool:
    if not reason:
        return outcome != "entry_submitted"
    kind, _, rest = str(reason).partition(":")
    if kind == "risk":
        who, _, codes = rest.partition(":")
        return who != "risk_authority_block" or not codes or any(c not in RISK_LIMITS for c in codes.split(","))
    return kind not in NORMAL


def _t(v: Any) -> datetime:
    t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("a time without a zone")
    return t.astimezone(timezone.utc)


def judge_day(row: Mapping[str, str], *, rule: Rule, now: datetime, cycles: Optional[Sequence[Mapping[str, Any]]], alarms: Optional[Sequence[Mapping[str, Any]]],
              monitor_runs: Optional[Sequence[datetime]], setup: Optional[str], registered: str) -> Dict[str, Any]:
    """One day. ``cycles``: loop_cycles; ``alarms``: monitor_alarms; ``monitor_runs``: times of finished runs; None = unreadable."""
    a, z = session(row)
    bad, unknown = [], []
    if now < z:
        unknown.append("the session is not over")
    if setup is None:
        unknown.append("the running system was not recorded")
    elif setup != registered:
        bad.append("the system was changed")
    want = slots(a, z, rule.slot_minutes)
    if cycles is None:
        unknown.append("the trade journal cannot be read")
    else:
        got = {c["cycle_key"]: c for c in cycles if c["cycle_key"] in set(want)}
        done = [c for c in got.values() if c["state"] == "DONE"]
        cut = sum(c["state"] != "DONE" for c in got.values())
        missing, stuck = len(want) - len(got), [c for c in done if technical(c["outcome"], c["reason"])]
        if missing > rule.max_missing_slots:
            bad.append("%d of %d scans did not run" % (missing, len(want)))
        if cut:
            bad.append("%d scan(s) interrupted" % cut)
        if len(stuck) > rule.max_technical_slots:
            why = sorted({str(c["reason"]).split(":")[0] for c in stuck})
            bad.append("%d scans could not trade (%s)" % (len(stuck), ", ".join(why[:4])))
    if monitor_runs is None:
        unknown.append("the monitor's log cannot be read")
    else:
        gap = timedelta(minutes=rule.max_monitor_gap_minutes)
        seen = [a - gap] + sorted(t for t in monitor_runs if a - gap <= t <= z + gap) + [z + gap]
        if len(seen) == 2 or seen[1] > a or seen[-2] < z or any(y - x > gap for x, y in zip(seen[1:-1], seen[2:-1])):
            bad.append("the monitor is not proven for the whole session")
    if alarms is None:
        unknown.append("the alarms cannot be read")
    else:
        try:
            hot = sorted({x["check_name"] for x in alarms if x["severity"] == "CRITICAL" and _t(x["raised_at_utc"]) <= z and (x["closed_at_utc"] is None or _t(x["closed_at_utc"]) >= a)})
            if hot:
                bad.append("critical alarm: " + ", ".join(hot))
        except (KeyError, ValueError):
            unknown.append("the alarms cannot be read")
    return dict(day=row["date"], verdict=FAILS if bad else UNKNOWN if unknown else QUALIFIES, reasons=bad + unknown, changed=setup is not None and setup != registered)


def judge_run(days: Sequence[Mapping[str, Any]], rule: Rule, open_reviews: Optional[int]) -> Dict[str, Any]:
    """All days since the start, in order. A trade that still needs review leaves the whole result open."""
    total = row = best = 0
    for d in days:
        if d["changed"]:
            total = row = best = 0
        ok = d["verdict"] == QUALIFIES
        total, row = total + ok, row + 1 if ok else 0
        best = max(best, row)
    settled = open_reviews == 0
    return dict(qualifying=total, in_a_row=best, reached=settled and total >= rule.qualifying_days and best >= rule.days_in_a_row,
                note="" if settled else "trades that need review, or an unreadable journal: nothing is final")


def _rows(db: Path, sql: str) -> Optional[List[Dict[str, Any]]]:
    if not db.is_file():
        return None
    try:
        c = sqlite3.connect("file:%s?mode=ro" % str(db).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(sql)]
        finally:
            c.close()
    except sqlite3.Error:
        return None


def monitor_runs(logs: Sequence[Path]) -> Optional[List[datetime]]:
    """Times of the runs that finished. The log is written in UTC, as the server runs. Rotated logs may be given too."""
    out = []
    try:
        for p in logs:
            for line in p.read_text(errors="replace").splitlines():
                m = re.match(r"(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d).*\brun done: ", line)
                if m:
                    out.append(datetime.fromisoformat("%sT%s+00:00" % m.groups()))
    except OSError:
        return None
    return sorted(out)


def main(argv: Optional[Sequence[str]] = None, *, now: Optional[datetime] = None) -> int:
    ap = argparse.ArgumentParser(description="which paper days count (proposal)")
    ap.add_argument("action", choices=("register", "judge"))
    ap.add_argument("--setup", required=True, help="digest of the registered system")
    ap.add_argument("--start", required=True)
    ap.add_argument("--data", default="data")
    ap.add_argument("--monitor-log", action="append", default=[])
    ap.add_argument("--calendar", help="JSON rows {date, open, close} of the exchange calendar")
    ap.add_argument("--setups", help="JSON {day: digest} recorded each day")
    a = ap.parse_args(argv)
    now, rule = now or datetime.now(timezone.utc), Rule()
    try:
        start = date.fromisoformat(a.start)
        reg = registration(rule, a.setup, start)
        if a.action == "register":
            print(json.dumps(reg, indent=1, sort_keys=True))
            return 0
        rows = sorted((r for r in json.loads(Path(a.calendar or "").read_text()) if start.isoformat() <= r["date"] and session(r)[0] <= now), key=lambda r: r["date"])
        if len({r["date"] for r in rows}) != len(rows):
            raise ValueError("a day is listed twice")
        setups = json.loads(Path(a.setups or "").read_text())
        data = Path(a.data)
        cycles = _rows(data / "paper_lifecycles.db", "SELECT cycle_key, state, outcome, reason FROM loop_cycles")
        review = _rows(data / "paper_lifecycles.db", "SELECT 1 FROM loop_orders WHERE state='NEEDS_REVIEW'")
        alarms = _rows(data / "monitor_alarms.db", "SELECT check_name, severity, raised_at_utc, closed_at_utc FROM monitor_alarms")
        runs = monitor_runs([Path(p) for p in a.monitor_log]) if a.monitor_log else None
        days = [judge_day(r, rule=rule, now=now, cycles=cycles, alarms=alarms, monitor_runs=runs, setup=setups.get(r["date"]), registered=a.setup) for r in rows]
        res = judge_run(days, rule, None if review is None else len(review))
    except (OSError, ValueError, KeyError, TypeError) as e:
        print("COULD NOT JUDGE (%s)" % type(e).__name__)
        return 2
    print("registration %s" % reg["digest"])
    for d in days:
        print("%s  %-17s %s" % (d["day"], d["verdict"], "; ".join(d["reasons"])))
    print("qualifying days: %d of %d; longest run without a break: %d of %d. %s" % (res["qualifying"], rule.qualifying_days, res["in_a_row"], rule.days_in_a_row,
                                                                                       "BOTH TARGETS REACHED" if res["reached"] else "NOT YET" + (": " + res["note"] if res["note"] else "")))
    return 0 if res["reached"] else 1


if __name__ == "__main__":
    sys.exit(main())

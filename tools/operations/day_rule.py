"""tools/operations/day_rule.py — M21 C-4/B-3 (RD-11): which paper-trading days count, decided by a rule fixed BEFORE day 1.

PROPOSAL, not yet agreed. The numbers in ``Rule`` are decisions for the operator and the reviewer. ``register`` freezes them
together with the calendar, the running system and the question about profit; its digest is posted on GitHub before the first day.

A day QUALIFIES only if every point holds; what cannot be read is UNKNOWN and does not count:
  1. it is a trading day of the frozen exchange calendar (half days count with their own hours). The calendar must say exactly
     what the exchange's holiday rules say, otherwise nothing is judged. A closure outside these rules ends a row of days;
  2. the loop ran in nearly every 15-minute slot of the session, and none of its runs was interrupted;
  3. it was able to trade: almost no slot was blocked for a technical reason (no authorisation, no data, no broker, open review).
     "No good candidate" and "a trade is already open" are normal results, not failures. An unknown reason counts as technical;
  4. the monitor is PROVEN to have run through the session (a dead monitor raises no alarm);
  5. no critical alarm was open or raised in the session, planned drills included: do drills on other days;
  6. every record of the session shows the registered system. A change starts both counts again from zero;
  7. trading was not stopped by the drawdown limit or another permanent stop, not even for one slot (R56-8). A stop that worked is
     good operational evidence, but the account has lost 10 percent or something was not as believed: the day does not qualify,
     both counts start again from zero, and no day counts until the operator has ended the stop.
A qualifying day is also UNATTENDED if nobody had to touch the system, from the end of the previous session to the end of this
one. Allowed by hand: the paper authorisation before the session, and one gateway login between two trading weeks. See ``touched``.
Targets: 20 qualifying days, among them 10 unattended ones in a row (RD-11), and at least 5 trades completed in that time: a loop
that never trades would pass every other point. Profit or loss never decides whether a day or a trade counts.

  python -m tools.operations.day_rule register --start YYYY-MM-DD     freeze everything; prints the text to post
  python -m tools.operations.day_rule judge                           the days so far
``judge`` is read-only. No broker, no network. Exit 0 = all targets reached (or registered); 1 = not yet; 2 = could not run.
"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tools.operations import day_evidence, market_calendar  # noqa: E402
from tools.operations.day_evidence import digest  # noqa: E402
from tools.operations.result_plan import FINAL, Plan, answer_once, as_dict, evaluate  # noqa: E402

NY = ZoneInfo("America/New_York")
QUALIFIES, FAILS, UNKNOWN = "QUALIFIES", "DOES NOT QUALIFY", "UNKNOWN"
# Results of a scan that worked. Everything else is technical, also a reason this rule has never seen.
NORMAL = ("no_candidate", "max_open_trades", "daily_entry_cap", "entry_drift", "price_outside_bracket", "notional_cap")
# R56-8: the loop's permanent stop, and M14's own answer for the same thing. One is enough.
STOPPED, STOPPED_M14 = "risk_halt", "drawdown_throttle_hit"
# The loop checks these before it asks the exchange's clock ("d1"). Any other reason proves that the clock said "open".
BEFORE_THE_CLOCK = ("risk_halt", "risk_halt_unknown", "maintenance_incomplete", "journal_needs_review", "unresolved_pending_submit", "kill_switch_active", "kill_switch_error", "d0_blocked", "d0_error", "d1_blocked", "d1_error", "internal_error")
# M14 said no because a limit was reached: also a normal result. Any other answer of M14 (unknown, old, switched off) is technical.
RISK_LIMITS = ("amount_below_min", "broker_capital_cap_exceeded", "broker_daily_loss_exceeded", "broker_open_positions_exceeded", "combined_exposure_cap_exceeded",
               "concentration_cap_exceeded", "daily_loss_block_active", "global_capital_cap_exceeded", "global_daily_loss_exceeded",
               "global_open_positions_exceeded", "single_trade_cap_exceeded", "spread_too_wide")


@dataclass(frozen=True)
class Rule:
    version: int = 4
    slot_minutes: int = 15
    max_missing_slots: int = 1             # of 26 on a full day
    max_technical_slots: int = 2           # half an hour
    max_monitor_gap_minutes: int = 15      # it runs every 5 minutes
    days_in_a_row: int = 10                # unattended
    qualifying_days: int = 20
    min_closed_trades: int = 5             # in the same period: days without any trade prove little


REGISTRATION = "paper_registration.json"


def registration(rule: Rule, plan: Plan, parts: Mapping[str, Any], calendar: str, start: date) -> Dict[str, Any]:
    body = dict(rule=asdict(rule), plan=as_dict(plan), normal_reasons=list(NORMAL), risk_limits=list(RISK_LIMITS), before_the_clock=list(BEFORE_THE_CLOCK), stopped=[STOPPED, STOPPED_M14], system=dict(parts), setup=digest(parts),
                calendar=calendar, first_day=start.isoformat())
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


def stopped(reason: Any) -> bool:
    kind, _, rest = str(reason).partition(":")
    return kind == STOPPED or kind == "risk" and rest.startswith("risk_authority_block:") and STOPPED_M14 in rest.partition(":")[2].split(",")


def day_time(v: Any) -> datetime:
    t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("a time without a zone")
    return t.astimezone(timezone.utc)


def window(records: Sequence[Mapping[str, Any]], a: datetime, z: datetime, gap: timedelta) -> Optional[List[Mapping[str, Any]]]:
    """The service's records from the last one before the open to the first one after the close; None = a gap, so nothing is proven."""
    r = [x for x in records if x["by_service"] is True and a - gap <= x["at"] <= z + gap]
    first, last = [k for k, x in enumerate(r) if x["at"] <= a], [k for k, x in enumerate(r) if x["at"] >= z]
    if not first or not last:
        return None
    r = r[first[-1]:last[0] + 1]
    return None if any(y["at"] - x["at"] > gap for x, y in zip(r, r[1:])) else r


def touched(records: Sequence[Mapping[str, Any]], before: Optional[datetime], a: datetime, z: datetime, new_week: bool) -> Tuple[List[str], List[str]]:
    """Traces of manual work from the previous close (``before``) to this close, and what could not be read."""
    r = [x for x in records if x["by_service"] is True]
    begin = [k for k, x in enumerate(r) if x["at"] <= (before or a)]
    end = [k for k, x in enumerate(r) if x["at"] >= z]
    if not begin or not end:
        return [], ["the time between the sessions is not recorded"]
    r = r[begin[-1]:end[0] + 1]
    found, unknown, by_hand = [], [], 0
    lost = sorted({k for x in r for k in ("boot", "gateway", "allow", "kill_file", "timers", "policy", "logins", "sessions") if x["operation"].get(k) is None})
    if lost:
        unknown.append("not readable: " + ", ".join(lost))
    for x, y in zip(r, r[1:]):
        o, n = x["operation"], y["operation"]

        def differs(k: str) -> bool:
            return o.get(k) is not None and n.get(k) is not None and o[k] != n[k]
        if differs("boot"):
            found.append("the server was restarted")
        elif differs("gateway") and o["gateway"]["start"] != n["gateway"]["start"] and not n["gateway"]["automatic"] > o["gateway"]["automatic"]:
            by_hand += 1
            if not (new_week and y["at"] <= a):
                found.append("the gateway was started by hand")
        if differs("timers") and not differs("boot"):
            found.append("a timer was started or stopped")
        if differs("allow"):
            found.append("an allow-file was changed")
        if differs("kill_file") or (differs("policy") and any(o["policy"].get(k) != n["policy"].get(k) for k in set(o["policy"]) | set(n["policy"]) if k.endswith("kill_switch"))):
            found.append("a kill switch was used")
        if differs("policy") and y["at"] > a and any(o["policy"].get(k) != n["policy"].get(k) for k in set(o["policy"]) | set(n["policy"]) if not k.endswith("kill_switch")):
            found.append("the authorisation was changed during the session")
    if by_hand > 1:
        found.append("the gateway was started by hand more than once")
    if any(a <= day_time(t) <= z for x in r for t in x["operation"].get("logins") or []) or any((x["operation"].get("sessions") or 0) > 0 for x in r if a <= x["at"] <= z):
        found.append("somebody was logged in during the session")
    return sorted(set(found)), unknown


def judge_day(row: Mapping[str, str], *, rule: Rule, now: datetime, cycles: Optional[Sequence[Mapping[str, Any]]], alarms: Optional[Sequence[Mapping[str, Any]]],
              records: Optional[Sequence[Mapping[str, Any]]], registered: str, before: Optional[datetime] = None, new_week: bool = False,
              stops: Optional[Sequence[str]] = ()) -> Dict[str, Any]:
    """One day. ``cycles``: loop_cycles; ``alarms``: monitor_alarms; ``records``: day_evidence; ``before``: the previous close; ``stops``: when
    the journal recorded a permanent stop. None = unreadable."""
    a, z = session(row)
    bad, unknown, changed = [], [], False
    # Every scan since the previous close counts, not only the wanted slots, and the journal's own record even without a scan.
    since = before or a
    halted = any((before or a - timedelta(days=1)) < day_time(t) <= z for t in stops or ()) or any(
        stopped(c["reason"]) and str(c["cycle_key"]).startswith("slot:") and since <= day_time(str(c["cycle_key"])[5:]) < z for c in cycles or ())
    if halted:
        bad.append("trading was stopped by a permanent risk limit")
    if stops is None:
        unknown.append("the record of permanent stops cannot be read")
    if now < z:
        unknown.append("the session is not over")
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
    if records is None:
        unknown.append("the evidence of the running system cannot be read")
    else:
        inside = window(records, a, z, timedelta(minutes=rule.max_monitor_gap_minutes))
        # A change is looked for in every record since the previous close, also if the records have a gap.
        changed = any(x["setup"] not in (None, registered) or x.get("altered") is not False for x in records if (before or a - timedelta(minutes=rule.max_monitor_gap_minutes)) <= x["at"] <= z + timedelta(minutes=rule.max_monitor_gap_minutes))
        if changed:
            bad.append("the system was changed")
        if inside is None:
            bad.append("the monitor is not proven for the whole session")
        else:
            lost = sorted({x["why"] or "no reason" for x in inside if x["setup"] is None})
            if lost:
                unknown.append("the running system is not proven (%s)" % lost[0])
    if alarms is None:
        unknown.append("the alarms cannot be read")
    else:
        try:
            hot = sorted({x["check_name"] for x in alarms if x["severity"] == "CRITICAL" and day_time(x["raised_at_utc"]) <= z and (x["closed_at_utc"] is None or day_time(x["closed_at_utc"]) >= a)})
            if hot:
                bad.append("critical alarm: " + ", ".join(hot))
        except (KeyError, ValueError):
            unknown.append("the alarms cannot be read")
    hands, dark = touched(records, before, a, z, new_week) if records is not None else ([], ["no evidence"])
    return dict(day=row["date"], verdict=FAILS if bad else UNKNOWN if unknown else QUALIFIES, reasons=bad + unknown, changed=changed, halted=halted,
                unattended=not hands and not dark, touched=hands + dark)


def judge_run(days: Sequence[Mapping[str, Any]], rule: Rule, open_reviews: Optional[int]) -> Dict[str, Any]:
    """All days since the start, in order. A trade that still needs review leaves the whole result open."""
    total = row = best = closed = 0
    for d in days:
        if d["changed"] or d["halted"]:
            total = row = best = closed = 0
        if not d["halted"]:                       # what was closed on such a day belongs to the time before the stop
            closed += d["closed"]
        ok = d["verdict"] == QUALIFIES
        total, row = total + ok, row + 1 if ok and d["unattended"] is True else 0
        best = max(best, row)
    settled = open_reviews == 0
    return dict(qualifying=total, in_a_row=best, closed=closed, reached=settled and total >= rule.qualifying_days and best >= rule.days_in_a_row and closed >= rule.min_closed_trades,
                note="" if settled else "trades that need review, or an unreadable journal: nothing is final")


def check_calendar(cal: Mapping[str, Any], start: date, now: datetime, cycles: Optional[Sequence[Mapping[str, Any]]]) -> List[Dict[str, str]]:
    """The trading days so far. The calendar is compared with the exchange's rules every time, whatever the scans say: a day
    wrongly called closed must never disappear, above all not one on which everything failed. In addition, a scan that got past
    the exchange's clock on a closed day means that the rules themselves are out of date. Both stop the judgement."""
    market_calendar.verify(cal)
    end = now.astimezone(NY).date()
    rows = market_calendar.sessions(cal, start, end)
    trading = {r["date"] for r in rows}
    for c in cycles or []:
        if not str(c["cycle_key"]).startswith("slot:"):
            continue
        d = day_time(str(c["cycle_key"])[5:]).astimezone(NY).date()
        if start <= d <= end and d.isoformat() not in trading and (c["outcome"] == "entry_submitted" or c["reason"] and str(c["reason"]).split(":")[0] not in BEFORE_THE_CLOCK):
            raise ValueError("the calendar says closed on %s, but the market was open" % d)
    return [r for r in rows if session(r)[0] <= now]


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


def completed(o: Mapping[str, Any], day: str) -> bool:
    """A trade that was opened and closed by the loop, with known prices, and ended on this New York date."""
    try:
        return o["state"] == "CLOSED" and None not in (o["entry_fill_price"], o["exit_fill_price"]) and day_time(o["exit_filled_at_utc"]).astimezone(NY).date().isoformat() == day
    except ValueError:
        return False


def load_registration(data: Path) -> Dict[str, Any]:
    """The frozen registration, checked against its own digest and against the numbers in this program."""
    reg = json.loads((data / REGISTRATION).read_text())
    if registration(Rule(), Plan(), reg["system"], market_calendar.load()[1], date.fromisoformat(reg["first_day"])) != reg:
        raise ValueError("the registration does not fit this program or was altered")
    return reg


def judge(data: Path, now: datetime) -> Tuple[Dict[str, Any], List[str]]:
    reg, rule = load_registration(data), Rule()
    start, (cal, _) = date.fromisoformat(reg["first_day"]), market_calendar.load()
    cycles = _rows(data / "paper_lifecycles.db", "SELECT cycle_key, state, outcome, reason FROM loop_cycles")
    orders = _rows(data / "paper_lifecycles.db", "SELECT * FROM loop_orders")
    stops = _rows(data / "paper_lifecycles.db", "SELECT at_utc FROM loop_risk_events WHERE kind='HALT'")
    alarms = _rows(data / "monitor_alarms.db", "SELECT check_name, severity, raised_at_utc, closed_at_utc FROM monitor_alarms")
    ev = day_evidence.read(data / "day_evidence.db")
    rows, days, before = check_calendar(cal, start, now, cycles), [], None
    for k, r in enumerate(rows):
        week = lambda x: date.fromisoformat(x["date"]).isocalendar()[:2]                                       # noqa: E731
        days.append(judge_day(r, rule=rule, now=now, cycles=cycles, alarms=alarms, records=None if ev is None else ev[0], registered=reg["setup"], before=before,
                              stops=None if stops is None else [s["at_utc"] for s in stops], new_week=k > 0 and week(rows[k - 1]) != week(r)))
        days[-1]["closed"] = sum(completed(o, r["date"]) for o in orders or [])
        before = session(r)[1]
    res = judge_run(days, rule, None if orders is None else sum(o["state"] == "NEEDS_REVIEW" for o in orders))
    first = session(dict(date=start.isoformat(), open=cal["open"], close=cal["close"]))[0]
    profit = evaluate(orders, Plan(), first, now)
    out = ["registration %s, first day %s" % (reg["digest"], reg["first_day"])]
    for d in days:
        out.append("%s  %-17s %s" % (d["day"], d["verdict"], "; ".join(d["reasons"]) or ("unattended" if d["unattended"] else "attended: " + "; ".join(d["touched"]))))
    out.append("qualifying days: %d of %d; unattended days in a row: %d of %d; completed trades: %d of at least %d. %s" % (res["qualifying"], rule.qualifying_days, res["in_a_row"], rule.days_in_a_row,
                                                                                    res["closed"], rule.min_closed_trades,
                                                                                    "ALL TARGETS REACHED" if res["reached"] else "NOT YET" + (": " + res["note"] if res["note"] else "")))
    out.append("profit question: %s" % (profit["text"] if profit["status"] in ("NOT YET", "UNKNOWN") else "ready to be answered once (day_rule answer)"))
    out.append("end of the evidence chain: %s" % (ev[1] or "empty" if ev else "UNKNOWN"))
    return dict(res, days=days, profit=profit, registration=reg["digest"]), out


def register(data: Path, start: date, now: datetime, run: day_evidence.Run) -> Dict[str, Any]:
    """Freeze rule, plan, calendar and the system that the monitor service recorded last. Never replaces an earlier registration."""
    rule, plan, (cal, cal_digest) = Rule(), Plan(), market_calendar.load()
    ev = day_evidence.read(data / "day_evidence.db")
    last = ev[0][-1] if ev and ev[0] else None
    if last is None or last["by_service"] is not True or not timedelta(0) <= now - last["at"] <= timedelta(minutes=rule.max_monitor_gap_minutes):
        raise ValueError("there is no fresh record of the monitor service")
    if last["setup"] is None:
        raise ValueError("the running system is not proven: %s" % last["why"])
    lost = sorted(k for k, v in last["operation"].items() if v is None)
    if lost:
        raise ValueError("traces of manual work cannot be read: %s" % ", ".join(lost))
    if not day_evidence.remote_logins(run, now - timedelta(days=30), now):
        raise ValueError("no login of the last 30 days is visible, so the login log proves nothing")
    row = market_calendar.sessions(cal, start, start)
    if not row or now >= session(row[0])[0]:
        raise ValueError("the first day must be a trading day that has not begun")
    if len(market_calendar.sessions(cal, start, date.fromisoformat(cal["last"]))) < 3 * rule.qualifying_days:
        raise ValueError("the calendar ends too early")
    reg = registration(rule, plan, last["parts"], cal_digest, start)
    if reg["setup"] != last["setup"]:
        raise ValueError("the record of the system contradicts itself")
    with os.fdopen(os.open(data / REGISTRATION, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        f.write(json.dumps(reg, indent=1, sort_keys=True))
    return reg


def main(argv: Optional[Sequence[str]] = None, *, now: Optional[datetime] = None, run: day_evidence.Run = day_evidence.run) -> int:
    ap = argparse.ArgumentParser(description="which paper days count (proposal)")
    ap.add_argument("action", choices=("register", "judge", "answer"))
    ap.add_argument("--start", help="register: the first day")
    ap.add_argument("--data", default=str(REPO / "data"))
    a = ap.parse_args(argv)
    now, data = now or datetime.now(timezone.utc), Path(a.data)
    try:
        if a.action == "register":
            print(json.dumps(register(data, date.fromisoformat(a.start or ""), now, run), indent=1, sort_keys=True))
            return 0
        res, out = judge(data, now)
        if a.action == "answer":
            got = answer_once(res["profit"], res["registration"], data / "paper_result.json", now)
            print("\n".join(["%s: %s" % (got["status"], got["text"]), *got.get("details", [])]))
            return 0 if got["status"] in FINAL else 1
    except FileExistsError:
        print("REFUSED: a registration exists already")
        return 2
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("COULD NOT %s: %s" % (a.action.upper(), e if type(e) is ValueError else type(e).__name__))
        return 2
    print("\n".join(out))
    return 0 if res["reached"] else 1


if __name__ == "__main__":
    sys.exit(main())

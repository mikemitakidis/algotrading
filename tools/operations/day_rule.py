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
  5. no critical alarm was open or raised in the session, planned drills included: do drills on other days. An alarm that began as a
     warning counts from the moment it BECAME critical (the monitor's own record), not from the warning;
  6. every record of the session shows the registered system. A change starts both counts again from zero;
  7. trading was not stopped by the drawdown limit or another permanent stop, not even for one slot (R56-8). A stop that worked is
     good operational evidence, but the account has lost 10 percent or something was not as believed: the day does not qualify,
     both counts start again from zero, and NO day counts until the operator's signature has ended the stop, whatever the scans of
     those days look like. The same for a stop in M14's own record;
  8. the limit for the loss of one day was not reached AT ANY MOMENT of the day ("reached" = equal to it or more; M14's rule is the same). A
     later gain does not undo it (R56-10). Three witnesses, and one that says "reached" is enough: the loop's own trades in the order in
     which they were closed, commissions included, each compared with the limit in force at that time; the worst loss of the whole account
     that M14 has seen that day, manual trades included; and M14's refusals in the scans. The day is NOT proven, and does not count, if
     M14 has no loss of the account on record from the last hour before the close, if no signed limit was in force, or if a price or
     commission is unknown. That the limit worked is good evidence, but the day was cut short. DECIDED BY THE OWNER on 2 January 2027
     (Issue #3, comment 8312965838): such a day does not qualify, the row of unattended days begins again at zero, the qualifying days
     before it stay, and no later recovery changes that. There is no setting for it. Points 6 and 7 still end both counts.
     Whose day: M14 counts by UTC date. The session (14:30 to 21:00 UTC, in summer 13:30 to 20:00) lies inside one UTC date, which is
     also its New York date, so the two never differ for a trade of this loop. The one deliberate difference: M14 counts the commission of
     a purchase twice, once on the day of the purchase and once in the result of the sale (its reader's rule P9). That can only make
     M14's loss larger, and the larger one counts.
A qualifying day is also UNATTENDED if nobody had to touch the system, from the end of the previous session to the end of this
one. Allowed by hand: the paper authorisation before the session, and one gateway login between two trading weeks. See ``touched``.
Targets: 20 qualifying days in total, not in a row, among them 10 unattended ones in a row (RD-11; a row of 10 that was once complete stays
complete unless point 6 or 7 ends everything), and at least 5 trades completed in that time: a loop
that never trades would pass every other point. Only trades ENTERED after the last restart of the counts are among those 5. Profit or loss
never decides whether a day or a trade counts, and nothing is ever taken out of the history: a trade from before a stop stays in the
journal and in the profit question (result_plan.py), which takes every trade since the first day.

  python -m tools.operations.day_rule register --start YYYY-MM-DD     freeze everything; prints the text to post
  python -m tools.operations.day_rule judge                           the days so far
``judge`` is read-only. No broker, no network. Exit 0 = all targets reached (or registered); 1 = not yet; 2 = could not run.
"""
from __future__ import annotations

import argparse
import json
import math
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
BEFORE_THE_CLOCK = ("risk_halt", "risk_halt_unknown", "maintenance_incomplete", "journal_needs_review", "unresolved_pending_submit", "withdrawal_pending", "exits_not_proven", "kill_switch_active", "kill_switch_error", "d0_blocked", "d0_error", "d1_blocked", "d1_error", "internal_error")
# M14 said no because a limit was reached: also a normal result. Any other answer of M14 (unknown, old, switched off) is technical.
RISK_LIMITS = ("amount_below_min", "broker_capital_cap_exceeded", "broker_open_positions_exceeded", "combined_exposure_cap_exceeded",
               "concentration_cap_exceeded", "global_capital_cap_exceeded",
               "global_open_positions_exceeded", "single_trade_cap_exceeded", "spread_too_wide")
# The loss of the day has reached its limit: no technical fault, but the day does not qualify.
DAILY_LOSS = ("broker_daily_loss_exceeded", "daily_loss_block_active", "global_daily_loss_exceeded")


@dataclass(frozen=True)
class Rule:
    version: int = 7
    slot_minutes: int = 15
    max_missing_slots: int = 1             # of 26 on a full day
    max_technical_slots: int = 2           # half an hour
    max_monitor_gap_minutes: int = 15      # it runs every 5 minutes
    days_in_a_row: int = 10                # unattended
    qualifying_days: int = 20
    min_closed_trades: int = 5             # in the same period: days without any trade prove little


REGISTRATION = "paper_registration.json"


def registration(rule: Rule, plan: Plan, parts: Mapping[str, Any], calendar: str, start: date) -> Dict[str, Any]:
    body = dict(rule=asdict(rule), plan=as_dict(plan), normal_reasons=list(NORMAL), risk_limits=list(RISK_LIMITS), daily_loss=list(DAILY_LOSS), before_the_clock=list(BEFORE_THE_CLOCK), stopped=[STOPPED, STOPPED_M14], system=dict(parts), setup=digest(parts),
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
        return who != "risk_authority_block" or not codes or any(c not in RISK_LIMITS + DAILY_LOSS for c in codes.split(","))
    return kind not in NORMAL


def _m14_said(reason: Any) -> List[str]:
    """The codes of M14's refusal, [] for anything else."""
    kind, _, rest = str(reason).partition(":")
    return rest.partition(":")[2].split(",") if kind == "risk" and rest.startswith("risk_authority_block:") else []


def stopped(reason: Any) -> bool:
    return str(reason).partition(":")[0] == STOPPED or STOPPED_M14 in _m14_said(reason)


Limits = Sequence[Tuple[datetime, Optional[float]]]


def in_force(signed: Limits, records: Optional[Sequence[Mapping[str, Any]]]) -> List[Tuple[datetime, Optional[float]]]:
    """(since, dollars) of the daily loss limit, oldest first; None = not known. A limit counts only if it is signed AND stored; the lower one holds,
    because lowering needs no signature."""
    stored = [(x["at"], x["operation"].get("loss_limit")) for x in records or [] if x["by_service"] is True]
    good = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0                # noqa: E731
    out: List[Tuple[datetime, Optional[float]]] = []
    for at in sorted({t for t, _ in [*signed, *stored]}):
        now = [next((v for t, v in reversed(x) if t <= at), None) for x in (sorted(signed, key=lambda y: y[0]), sorted(stored, key=lambda y: y[0]))]
        v = min(now) if all(good(n) for n in now) else None
        if not out or out[-1][1] != v:
            out.append((at, v))
    return out


def loss_limit(orders: Sequence[Mapping[str, Any]], limits: Limits, row: Mapping[str, str], account: Optional[float] = 0.0) -> Optional[bool]:
    """Was the loss of this day at the limit or beyond it at any moment? None = not provable. ``limits``: ``in_force``. ``account``: the worst
    loss of the day that M14 has on record for the whole account, None = no record. The scans alone do not show it: after the loss the loop may
    have had no candidate, and then it never asked M14."""
    a, z = session(row)
    day = lambda v: bool(v) and day_time(v).date().isoformat() == row["date"]                                               # noqa: E731
    steps: List[Tuple[datetime, int, float]] = []
    try:
        for o in orders:
            bought, sold = day(o["entry_filled_at_utc"]), o["state"] == "CLOSED" and day(o["exit_filled_at_utc"])
            if bought:
                steps.append((day_time(o["entry_filled_at_utc"]), 1, -float(o["entry_fees"])))
            if sold:
                gross = {"long": 1.0, "short": -1.0}[o["direction"]] * (float(o["exit_fill_price"]) - float(o["entry_fill_price"])) * float(o["qty"])
                steps.append((day_time(o["exit_filled_at_utc"]), 1, gross - float(o["exit_fees"]) - (0.0 if bought else float(o["entry_fees"]))))
    except (TypeError, ValueError, KeyError):
        return None                                                 # a price or a commission that nobody knows yet
    if any(not math.isfinite(x) for _, _, x in steps):
        return None
    begin = datetime.combine(a.date(), time(0), timezone.utc)
    cap = next((v for t, v in reversed(list(limits)) if t <= begin), None)
    steps += [(t, 0, 0.0) for t, _ in limits if begin < t <= max([z, *(t for t, _, _ in steps)])]
    net, unknown, lowest = 0.0, False, cap
    for at, _, change in sorted(steps):
        net += change
        cap = next((v for t, v in reversed(list(limits)) if t <= at), None)
        if cap is None:
            unknown = unknown or at >= a
            continue
        lowest = cap if lowest is None else min(lowest, cap)
        if -net >= cap - 1e-9:
            return True
    if lowest is None:
        return None
    if account is not None and account >= lowest - 1e-9:
        return True                                                 # when it was is not known, so the lowest limit of the day counts
    return None if unknown or account is None else False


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
              stops: Optional[Sequence[Sequence[Optional[str]]]] = (), lost: Optional[bool] = False) -> Dict[str, Any]:
    """One day. ``cycles``: loop_cycles; ``alarms``: monitor_alarms with ``critical_at_utc``; ``records``: day_evidence; ``before``: the previous
    close; ``stops``: [begin, end] of every permanent stop, end None = not ended; ``lost``: the daily loss limit was reached. None = unreadable."""
    a, z = session(row)
    bad, unknown, changed = [], [], False
    # Every scan since the previous close counts, not only the wanted slots, and the journal's own record even without a scan.
    since = before or a
    halted = any(day_time(t) <= z and (end is None or day_time(end) > (before or a - timedelta(days=1))) for t, end in stops or ()) or any(
        stopped(c["reason"]) and str(c["cycle_key"]).startswith("slot:") and since <= day_time(str(c["cycle_key"])[5:]) < z for c in cycles or ())
    if halted:
        bad.append("trading was stopped by a permanent risk limit")
    at_limit = lost is True or any(set(_m14_said(c["reason"])) & set(DAILY_LOSS) and str(c["cycle_key"]).startswith("slot:") and since <= day_time(str(c["cycle_key"])[5:]) < z for c in cycles or ())
    if at_limit:
        bad.append("the daily loss limit was reached")
    elif lost is None:
        unknown.append("the loss of the day cannot be proven")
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
            hot = sorted({x["check_name"] for x in alarms if x["severity"] == "CRITICAL" and day_time(x.get("critical_at_utc") or x["raised_at_utc"]) <= z and (x["closed_at_utc"] is None or day_time(x["closed_at_utc"]) >= a)})
            if hot:
                bad.append("critical alarm: " + ", ".join(hot))
        except (KeyError, ValueError):
            unknown.append("the alarms cannot be read")
    hands, dark = touched(records, before, a, z, new_week) if records is not None else ([], ["no evidence"])
    return dict(day=row["date"], verdict=FAILS if bad else UNKNOWN if unknown else QUALIFIES, reasons=bad + unknown, changed=changed, halted=halted, loss_limit=at_limit,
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
    return dict(qualifying=total, row_now=row, in_a_row=best, closed=closed, reached=settled and total >= rule.qualifying_days and best >= rule.days_in_a_row and closed >= rule.min_closed_trades,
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


def _stops(data: Path) -> Optional[List[List[Optional[str]]]]:
    """Every permanent stop in the loop's own record and, once it exists, in M14's. Only the operator's signature is an end. None = unreadable."""
    from bot.paper_loop_d2 import risk_halt as H
    out: List[List[Optional[str]]] = []
    for name, store in (("paper_lifecycles.db", H.LOOP), ("signals.db", H.M14)):
        f = data / name
        try:
            c = sqlite3.connect("file:%s?mode=ro" % str(f).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=10)
            try:
                if store is H.M14 and not c.execute("SELECT 1 FROM sqlite_master WHERE name=?", (store.events,)).fetchone():
                    continue
                me = H.own_id(c, store)
                out += H.stops(c, is_signed=lambda e, before: H.signed(e, before, me, store), store=store)
            finally:
                c.close()
        except (sqlite3.Error, TypeError):
            if store is H.LOOP or f.exists():
                return None
    return out


def _alarms(f: Path) -> Optional[List[Dict[str, Any]]]:
    """The alarms, each critical one with the time from which it was critical."""
    alarms = _rows(f, "SELECT alarm_id, check_name, severity, raised_at_utc, closed_at_utc FROM monitor_alarms")
    became = _rows(f, "SELECT alarm_id, MIN(at_utc) AS at_utc FROM monitor_events WHERE kind='ESCALATED' GROUP BY alarm_id")
    if alarms is None or became is None:
        return None
    at = {e["alarm_id"]: e["at_utc"] for e in became}
    return [dict(a, critical_at_utc=at.get(a["alarm_id"], a["raised_at_utc"])) for a in alarms]


def _loss_limits(data: Path) -> List[Tuple[datetime, float]]:
    """(since, signed daily loss limit). [] if there are none or they cannot be read: then no day is provable."""
    out = []
    for r in _rows(data / "signals.db", "SELECT changed_at_utc, after_json FROM risk_limit_changes ORDER BY n") or []:
        try:
            out.append((day_time(r["changed_at_utc"]), float(json.loads(r["after_json"])["ibkr.max_daily_loss"])))
        except (ValueError, KeyError, TypeError):
            return []
    return out


def _account_loss(data: Path, row: Mapping[str, str], rule: Rule) -> Optional[float]:
    """The worst loss of this day that M14 has seen for the whole paper account (bot.risk_authority.ingest). None = no proof: nothing on record, or
    nothing from the last hour before the close, when more could have happened."""
    got = _rows(data / "signals.db", "SELECT lifecycle_json FROM daily_state_per_broker WHERE broker_scope='ibkr_paper' AND date='%s'" % date.fromisoformat(row["date"]))
    try:
        d = json.loads((got or [{}])[0]["lifecycle_json"])
        v, at = d["worst_daily_loss_usd"], day_time(d["worst_daily_loss_as_of_utc"])
        late = session(row)[1] - timedelta(minutes=rule.slot_minutes * (rule.max_technical_slots + 2))
        return float(v) if not isinstance(v, bool) and math.isfinite(v) and v >= 0 and at >= late else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def completed(o: Mapping[str, Any], day: str) -> bool:
    """A trade that was opened and closed by the loop, with known prices, and ended on this New York date."""
    try:
        return o["state"] == "CLOSED" and None not in (o["entry_fill_price"], o["exit_fill_price"], o.get("entry_filled_at_utc")) and day_time(o["exit_filled_at_utc"]).astimezone(NY).date().isoformat() == day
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
    stops, alarms, limits = _stops(data), _alarms(data / "monitor_alarms.db"), _loss_limits(data)
    ev = day_evidence.read(data / "day_evidence.db")
    limits = in_force(limits, None if ev is None else ev[0])
    rows, days, before = check_calendar(cal, start, now, cycles), [], None
    sample = session(rows[0])[0] if rows else None                      # the counts cover trades entered from here on
    for k, r in enumerate(rows):
        week = lambda x: date.fromisoformat(x["date"]).isocalendar()[:2]                                       # noqa: E731
        days.append(judge_day(r, rule=rule, now=now, cycles=cycles, alarms=alarms, records=None if ev is None else ev[0], registered=reg["setup"], before=before,
                              stops=stops, lost=None if orders is None else loss_limit(orders, limits, r, _account_loss(data, r, rule)), new_week=k > 0 and week(rows[k - 1]) != week(r)))
        before = session(r)[1]
        if days[-1]["halted"]:
            sample = before                                             # what was entered before the end of this day belongs to the time of the stop
        elif days[-1]["changed"]:
            sample = session(r)[0]
        days[-1]["closed"] = sum(completed(o, r["date"]) and day_time(o["entry_filled_at_utc"]) >= sample for o in orders or [])
    res = judge_run(days, rule, None if orders is None else sum(o["state"] == "NEEDS_REVIEW" for o in orders))
    first = session(dict(date=start.isoformat(), open=cal["open"], close=cal["close"]))[0]
    profit = evaluate(orders, Plan(), first, now)
    out = ["registration %s, first day %s" % (reg["digest"], reg["first_day"])]
    for d in days:
        out.append("%s  %-17s %s" % (d["day"], d["verdict"], "; ".join(d["reasons"]) or ("unattended" if d["unattended"] else "attended: " + "; ".join(d["touched"]))))
    out.append("qualifying days: %d of %d; unattended days in a row: %d now, longest %d of %d; completed trades: %d of at least %d. %s" % (res["qualifying"], rule.qualifying_days, res["row_now"], res["in_a_row"], rule.days_in_a_row,
                                                                                    res["closed"], rule.min_closed_trades,
                                                                                    "ALL TARGETS REACHED" if res["reached"] else "NOT YET" + (": " + res["note"] if res["note"] else "")))
    if sample is not None:
        out.append("these counts hold trades entered since %s; the complete history, also from before a stop, stays in the journal and in the profit question (%s trades closed)"
                   % (sample.strftime("%Y-%m-%d %H:%M UTC"), "unknown" if orders is None else sum(o["state"] == "CLOSED" for o in orders)))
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

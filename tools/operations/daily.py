"""tools/operations/daily.py — M21 A14: the daily run: one verified backup, then a plain-text summary of the day.

Read-only except for the backup folder and logs/daily/<date>.txt. No broker, no network, no message is sent. The summary is
built only from what the loop, the monitor and M14 already recorded. What cannot be read is written as UNKNOWN, never as
zero. It names no account and no balance. "Clean day" is information for the operator: whether a day COUNTS is decided by
the preregistered evidence rule, not here.

  venv/bin/python3 -I -B tools/operations/daily.py                 backup and summary of the last finished US trading day
  ... --summary-only [--day YYYY-MM-DD]                            only the summary
Exit 0 = backup verified and summary written; 1 = one of them failed.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

NY = ZoneInfo("America/New_York")


def _rows(db: Path, sql: str, args: Sequence[Any] = ()) -> Optional[List[Dict[str, Any]]]:
    """None = could not be read (missing file or table, damaged file)."""
    if not db.is_file():
        return None
    try:
        c = sqlite3.connect("file:%s?mode=ro" % str(db).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in c.execute(sql, args)]
        finally:
            c.close()
    except sqlite3.Error:
        return None


def _on(day: date, ts: Any) -> bool:
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return False
    return t.tzinfo is not None and t.astimezone(NY).date() == day


def default_day(now: datetime) -> date:
    """The New York date once its regular session is over (16:00), else the day before; weekends step back to Friday."""
    n = now.astimezone(NY)
    d = n.date() if n.time() >= time(16, 0) else n.date() - timedelta(1)
    while d.weekday() > 4:
        d -= timedelta(1)
    return d


def _money(v: float) -> str:
    return "%s$%.2f" % ("-" if v < 0 else "", abs(v))


def summary(day: date, now: datetime, *, data: Path, store: Path, free_bytes: Optional[int],
            backup_failed: bool = False) -> Dict[str, Any]:
    j = data / "paper_lifecycles.db"
    cycles = _rows(j, "SELECT cycle_key, started_at_utc, state, outcome, reason FROM loop_cycles")
    orders = _rows(j, "SELECT client_ref, state, submitted_at_utc, planned_at_utc FROM loop_orders")
    trades = _rows(j, "SELECT trade_id, realized_pnl, fees_final, exit_filled_at_utc, exit_reason FROM paper_trade_outcomes WHERE record_kind='edge_paper_trade'")
    alarms = _rows(data / "monitor_alarms.db", "SELECT check_name, severity, state, raised_at_utc FROM monitor_alarms")
    out, dirty, unknown = [], [], []

    def line(name: str, value: Optional[str]) -> None:
        if value is None:
            unknown.append(name)
        out.append("%-22s %s" % (name + ":", "UNKNOWN" if value is None else value))

    if cycles is None:
        line("Scans", None)
    else:
        today = [c for c in cycles if _on(day, c["started_at_utc"])]
        cut = sum(c["state"] == "INTERRUPTED" for c in today)
        line("Scans", "%d run, %d interrupted" % (len(today), cut))
        why = Counter(str(c["reason"]).split(":")[0] for c in today if c["reason"])
        line("No entry because", ", ".join("%s (%d)" % x for x in sorted(why.items(), key=lambda x: (-x[1], x[0]))[:5]) or "nothing blocked")
        if cut:
            dirty.append("interrupted scans")
        if not today:
            dirty.append("no scan ran")
    if orders is None:
        line("Entries sent", None)
        line("Open or unresolved", None)
    else:
        line("Entries sent", str(sum(_on(day, o["submitted_at_utc"]) for o in orders)))
        n = Counter(o["state"] for o in orders)
        line("Open or unresolved", "%d open, %d waiting, %d need review" % (n["OPEN"], n["SUBMITTED"] + n["PENDING_SUBMIT"], n["NEEDS_REVIEW"]))
        if n["NEEDS_REVIEW"]:
            dirty.append("trades that need review")
    if trades is None:
        line("Trades closed", None)
        line("Net result", None)
    else:
        def figures(ts: List[Dict[str, Any]]) -> str:
            known = [float(t["realized_pnl"]) for t in ts if t["realized_pnl"] is not None and t["fees_final"] == 1]
            text = "%s from %d trade(s)" % (_money(sum(known)), len(known)) if known else "none known"
            return text + (", %d not final yet" % (len(ts) - len(known)) if len(known) < len(ts) else "")
        closed = [t for t in trades if _on(day, t["exit_filled_at_utc"])]
        line("Trades closed", str(len(closed)))
        line("Net result", "%s; since the start: %s" % (figures(closed), figures(trades)))
    if alarms is None:
        line("Alarms", None)
    else:
        new = [a for a in alarms if _on(day, a["raised_at_utc"])]
        still = [a for a in alarms if a["state"] in ("ACTIVE", "CLEARED_PENDING_ACK")]
        line("Alarms", "%d new (%d critical), %d open now%s" % (len(new), sum(a["severity"] == "CRITICAL" for a in new), len(still),
                                                               ": " + ", ".join(sorted({a["check_name"] for a in still})) if still else ""))
        if any(a["severity"] == "CRITICAL" for a in new + still):
            dirty.append("a critical alarm")
    policy = _rows(data / "signals.db", "SELECT value FROM portfolio_risk_state WHERE key='broker_allocation_policy'")
    if policy is None:
        line("Paper authorisation", None)
    else:
        try:
            until = datetime.fromisoformat(json.loads(policy[0]["value"])["ibkr_paper"]["auto_trading_enabled_until_utc"])
            line("Paper authorisation", "valid until %s UTC" % until.astimezone(timezone.utc).strftime("%d %b %H:%M") if until > now else "none now")
        except (IndexError, KeyError, TypeError, ValueError):       # no policy or no end time: nothing is authorised
            line("Paper authorisation", "none now")
    from bot.monitoring.host import check_backups, check_disk
    from tools.operations.backup import status
    try:
        state: Optional[Dict[str, Any]] = status(store)
    except OSError:
        state = None
    whole, age = check_backups(state, now)
    d = check_disk(free_bytes)
    said = [r.detail for r in ((whole, age) if whole.status == "ALARM" else (age,))]
    line("Backup", None if "UNKNOWN" in (whole.status, age.status) and whole.status != "ALARM" else "; ".join((["today's backup FAILED"] if backup_failed and whole.status != "ALARM" else []) + said))
    line("Disk", d.detail if d.status != "UNKNOWN" else None)
    if backup_failed or "ALARM" in (whole.status, age.status):
        dirty.append("backup")
    if d.status == "ALARM":
        dirty.append("disk")
    verdict = "NO: " + ", ".join(dirty) if dirty else ("NOT PROVEN: unknown " + ", ".join(unknown).lower() if unknown else "yes")
    text = "Paper trading, %s (New York day)\n%s\n%-22s %s\n" % (day.strftime("%A %d %B %Y"), "\n".join(out), "Clean day:", verdict)
    return dict(day=day.isoformat(), clean=not dirty and not unknown, unknown=unknown, dirty=dirty, text=text)


def counts(data: Path, now: datetime) -> str:
    """Which days count so far. Nothing before the rule is registered; a failure is said, never hidden."""
    from tools.operations import day_rule
    if not (data / day_rule.REGISTRATION).exists():
        return ""
    try:
        return "\nWhich days count (last 5 shown)\n%s\n" % "\n".join(short(day_rule.judge(data, now)[1]))
    except Exception as e:
        return "\nWhich days count: UNKNOWN (%s)\n" % (e if type(e) is ValueError else type(e).__name__)


def short(lines: List[str]) -> List[str]:
    days = [x for x in lines if x[:4].isdigit()]
    return [x for x in lines if x not in days[:-5]]


def main(argv: Optional[Sequence[str]] = None, *, now: Optional[datetime] = None) -> int:
    from tools.operations import backup
    ap = argparse.ArgumentParser(description="daily backup and summary")
    ap.add_argument("--data", default=str(REPO / "data"))
    ap.add_argument("--store", default=str(backup.STORE))
    ap.add_argument("--out", default=str(REPO / "logs" / "daily"))
    ap.add_argument("--day")
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args(argv)
    now = now or datetime.now(timezone.utc)
    rc = 0
    if not a.summary_only:
        rc = backup.main(["create", "--data", a.data, "--store", a.store], now=now)
    try:
        day = date.fromisoformat(a.day) if a.day else default_day(now)
        try:
            free: Optional[int] = shutil.disk_usage(a.data).free
        except OSError:
            free = None
        r = summary(day, now, data=Path(a.data), store=Path(a.store), free_bytes=free, backup_failed=rc != 0)
        r["text"] += counts(Path(a.data), now)
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / ("%s.txt" % r["day"])).write_text(r["text"])
        print(r["text"], end="")
    except Exception as e:
        print("SUMMARY FAILED: %s" % type(e).__name__)
        rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())

"""The permanent stop of the paper loop (R56-1). Pure functions on the loop's journal; no broker, no clock, no files.

``loop_risk_events`` is only ever added to (triggers refuse every change). Four kinds of rows, per account and data source:

  BASELINE  the operator's signed starting point: the highest value the account is known to have had, and its currency
  HALT      a limit was broken. Written in the SAME transaction as the reading that showed it
  RESET     the operator's signed decision after a HALT, with a new starting point

``blocked`` says why no new entry is allowed, or None:

  "risk_halt:..."          a HALT without a later RESET. Nothing else ends it: no recovery, deposit, restart or new day
  "risk_halt_unknown:..."  no signed starting point (every new journal), another currency, a value that is no number

It does not trust the HALT rows alone. It reads every equity snapshot since the starting point again, so a stop that was never written
down (a crash, a journal from before this file) is still a stop. Two things break the limit: the account is ``limit`` below its highest value
since the starting point; or it rose by more than JUMP from one reading to the next. The loop holds one share of at most 5 percent of the
account, so that is a deposit or a reset, and it would hide a later loss.

A starting point counts only with the operator's signature, which is checked again every time (``signed``). It names this journal, the
account, the currency, the value and the number of the event before it, so it fits one place in one journal, once.
What it cannot see: a journal that somebody replaced by an older copy of itself has forgotten what came after. A restored journal must be
stopped by hand until the operator has looked at it.

A stop ends new entries. Protective orders, the time stop and closing go on.
The simulated broker needs no signature: its first reading is the starting point.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Callable, Dict, List, Optional

from bot.paper_loop_d2.broker_port import DATA_SOURCE_SIMULATED

BASELINE, HALT, RESET = "BASELINE", "HALT", "RESET"
STEP = {BASELINE: "paper_loop_starting_point", RESET: "paper_loop_end_a_permanent_stop"}
JUMP = 0.05

SCHEMA = """
CREATE TABLE IF NOT EXISTS loop_risk_events (
  n INTEGER PRIMARY KEY AUTOINCREMENT,
  at_utc TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('BASELINE','HALT','RESET')),
  account TEXT NOT NULL,
  data_source TEXT NOT NULL,
  currency TEXT,
  peak REAL,
  value REAL,
  why TEXT NOT NULL,
  after_snapshot INTEGER NOT NULL,
  approval_number TEXT UNIQUE,
  approval_text BLOB,
  approval_signature BLOB,
  CHECK (kind = 'HALT' OR (peak IS NOT NULL AND currency IS NOT NULL AND approval_number IS NOT NULL
                           AND approval_text IS NOT NULL AND approval_signature IS NOT NULL))
);
CREATE TRIGGER IF NOT EXISTS loop_risk_events_no_change BEFORE UPDATE ON loop_risk_events
  BEGIN SELECT RAISE(ABORT, 'loop_risk_events is never changed'); END;
CREATE TRIGGER IF NOT EXISTS loop_risk_events_no_delete BEFORE DELETE ON loop_risk_events
  BEGIN SELECT RAISE(ABORT, 'loop_risk_events is never deleted'); END;
"""


def _money(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v > 0


def events(c: Any, account: str, data_source: str) -> List[Dict[str, Any]]:
    return [dict(r) for r in c.execute("SELECT * FROM loop_risk_events WHERE account=? AND data_source=? ORDER BY n", (account, data_source))]


def last_snapshot(c: Any) -> int:
    return int(c.execute("SELECT COALESCE(MAX(rowid), 0) FROM paper_equity_snapshots").fetchone()[0])


def subject(*, journal_id: str, account: str, data_source: str, currency: str, peak: float, before: int) -> Dict[str, str]:
    """What the operator signs. The repository is public, so the account appears only as a checksum."""
    return {"journal": journal_id, "account-sha256": hashlib.sha256(account.encode()).hexdigest(), "data-source": data_source, "currency": currency,
            "starting-point": "%.2f" % peak, "after-event": str(before)}


def signed(e: Dict[str, Any], before: int, journal_id: str) -> bool:
    from bot import operator_approval as A
    try:
        A.verify(bytes(e["approval_text"]), bytes(e["approval_signature"]), step=STEP[e["kind"]], later=True,
                 subject=subject(journal_id=journal_id, account=e["account"], data_source=e["data_source"], currency=e["currency"], peak=e["peak"], before=before))
    except (A.NotApproved, TypeError, ValueError):
        return False
    return True


def look(c: Any, *, account: str, data_source: str, limit: float, is_signed: Optional[Callable[[Dict[str, Any], int], bool]] = None) -> Dict[str, Any]:
    """{"blocked": text or None, "new": what a HALT row should say or None, "peak", "value", "currency"}."""
    ev = events(c, account, data_source)
    base = halt = None
    before = last = 0
    for e in ev:
        if e["kind"] == HALT:
            halt = halt or e
        elif e["kind"] == RESET or halt is None:                         # a BASELINE never ends a stop
            base, halt, before = e, None, last
        last = e["n"]
    out: Dict[str, Any] = {"blocked": None, "new": None, "peak": base and base["peak"], "value": base and base["peak"], "currency": base and base["currency"], "event": last}
    if halt is not None:
        return dict(out, blocked="risk_halt:%s:since_event_%d" % (halt["why"], halt["n"]))
    if base is None and data_source != DATA_SOURCE_SIMULATED:
        return dict(out, blocked="risk_halt_unknown:no_signed_starting_point")
    if base is not None and not _money(base["peak"]):
        return dict(out, blocked="risk_halt_unknown:starting_point")
    if base is not None and is_signed is not None and not is_signed(base, before):
        return dict(out, blocked="risk_halt_unknown:starting_point_not_signed")
    rows = c.execute("SELECT net_liquidation, currency FROM paper_equity_snapshots WHERE account=? AND data_source=? AND rowid>? ORDER BY rowid",
                     (account, data_source, base["after_snapshot"] if base else 0)).fetchall()
    for value, currency in rows:
        if not _money(value):
            return dict(out, blocked="risk_halt_unknown:value")
        if out["currency"] not in (None, currency) or not currency:
            return dict(out, blocked="risk_halt_unknown:currency")
        lost = 1.0 - value / max(out["peak"] or value, value)
        rise = value / (out["value"] or value) - 1.0
        why = "drawdown_%.4f" % lost if not lost < limit - 1e-9 else "rise_%.4f" % rise if rise > JUMP + 1e-9 else None
        out.update(peak=max(out["peak"] or value, value), value=value, currency=currency)
        if why:
            return dict(out, new=why, blocked="risk_halt:%s:since_event_new" % why)
    return out


def add(c: Any, kind: str, *, at_utc: str, account: str, data_source: str, why: str, currency: Optional[str] = None, peak: Optional[float] = None, value: Optional[float] = None,
        number: Optional[str] = None, text: Optional[bytes] = None, signature: Optional[bytes] = None) -> None:
    c.execute("INSERT INTO loop_risk_events (at_utc, kind, account, data_source, currency, peak, value, why, after_snapshot, approval_number, approval_text, approval_signature) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
              (at_utc, kind, account, data_source, currency, peak, value, why, last_snapshot(c), number, text, signature))


def write_down(c: Any, *, at_utc: str, account: str, data_source: str, limit: float) -> None:
    """A stop that the readings show and no row says yet."""
    s = look(c, account=account, data_source=data_source, limit=limit)
    if s["new"]:
        add(c, HALT, at_utc=at_utc, account=account, data_source=data_source, why=s["new"], currency=s["currency"], peak=s["peak"], value=s["value"])

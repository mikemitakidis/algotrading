"""The permanent stop of the paper loop (R56-1), and the same for M14's own protection of the paper account. Pure functions on a
database; no broker, no clock, no files. ``Store`` names the tables: LOOP in the loop's journal, M14 in signals.db.

The events table is only ever added to (triggers refuse every change). Three kinds of rows, per account and data source:

  BASELINE  the operator's signed starting point: the highest value the account is known to have had, and its currency
  HALT      a limit was broken, or the record itself is not what it should be. Written in the SAME transaction as the reading that showed it
  RESET     the operator's signed decision after a HALT, with a new starting point

``look`` says why no new entry is allowed, or None:

  "risk_halt:..."          a HALT without a later RESET. Nothing else ends it: no recovery, deposit, restart or new day
  "risk_halt_unknown:..."  no signed starting point (every new journal), another currency, a value that is no number

It does not trust the HALT rows alone. It reads every reading since the starting point again, so a stop that was never written
down (a crash, a journal from before this file) is still a stop. Two things break the limit: the account is ``limit`` below its highest value
since the starting point (a value of zero or less is known and is the worst loss, not an unknown value: R56-11); or it rose by more than JUMP from one reading to the next. The loop holds one share of at most 5 percent of the
account, so its own trade cannot explain that. The rise is NOT proof of a deposit: it needs reconciliation by the operator, because
money from outside would hide a later loss.

A starting point counts only with the operator's signature, which is checked again every time (``signed``). It names this journal, the
account, the currency, the value and the number of the event before it, so it fits one place in one journal, once.
An OLDER COPY of the journal looks perfect from the inside. What was there last is therefore kept outside it: stop_witness.py.

A stop ends new entries. A purchase that still waits at the broker is withdrawn (scheduler._withdraw). Protective orders, the time stop and closing go on.
The simulated broker needs no signature: its first reading is the starting point.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from bot.paper_loop_d2.broker_port import DATA_SOURCE_SIMULATED

BASELINE, HALT, RESET = "BASELINE", "HALT", "RESET"
JUMP = 0.05
MAX_DRAWDOWN = 0.10                                 # = M14's own threshold (engine.py)


class Store(NamedTuple):
    events: str
    readings: str
    meta: str
    step: Dict[str, str]


LOOP = Store("loop_risk_events", "paper_equity_snapshots", "loop_meta", {BASELINE: "paper_loop_starting_point", RESET: "paper_loop_end_a_permanent_stop"})
M14 = Store("m14_risk_events", "m14_equity_readings", "m14_meta", {BASELINE: "m14_starting_point", RESET: "m14_end_a_permanent_stop"})
STEP = LOOP.step

_EVENTS = """
CREATE TABLE IF NOT EXISTS {t} (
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
CREATE TRIGGER IF NOT EXISTS {t}_no_change BEFORE UPDATE ON {t}
  BEGIN SELECT RAISE(ABORT, '{t} is never changed'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t}
  BEGIN SELECT RAISE(ABORT, '{t} is never deleted'); END;
"""
SCHEMA = _EVENTS.replace("{t}", LOOP.events)
M14_SCHEMA = _EVENTS.replace("{t}", M14.events) + """
CREATE TABLE IF NOT EXISTS m14_equity_readings (
  snapshot_id TEXT PRIMARY KEY, as_of_utc TEXT, account TEXT, net_liquidation REAL, currency TEXT, data_source TEXT);
CREATE TABLE IF NOT EXISTS m14_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO m14_meta (key, value) VALUES ('journal_id', lower(hex(randomblob(4))));
"""


def _number(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)


def _money(v: Any) -> bool:
    """For a starting point. A reading may be zero or less: then everything is lost."""
    return _number(v) and v > 0


def events(c: Any, account: str, data_source: str, store: Store = LOOP) -> List[Dict[str, Any]]:
    cur = c.execute("SELECT * FROM %s WHERE account=? AND data_source=? ORDER BY n" % store.events, (account, data_source))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur]


def last_snapshot(c: Any, store: Store = LOOP) -> int:
    return int(c.execute("SELECT COALESCE(MAX(rowid), 0) FROM %s" % store.readings).fetchone()[0])


def own_id(c: Any, store: Store = LOOP) -> str:
    return c.execute("SELECT value FROM %s WHERE key='journal_id'" % store.meta).fetchone()[0]


def real_accounts(c: Any, store: Store = LOOP) -> List[Any]:
    """(account, data source) of everything that is not simulated."""
    return sorted({(r[0], r[1]) for t in (store.events, store.readings) for r in c.execute("SELECT DISTINCT account, data_source FROM %s" % t) if r[1] != DATA_SOURCE_SIMULATED and r[0]})


def subject(*, journal_id: str, account: str, data_source: str, currency: str, peak: float, before: int) -> Dict[str, str]:
    """What the operator signs. The repository is public, so the account appears only as a checksum."""
    return {"journal": journal_id, "account-sha256": hashlib.sha256(account.encode()).hexdigest(), "data-source": data_source, "currency": currency,
            "starting-point": "%.2f" % peak, "after-event": str(before)}


def signed(e: Dict[str, Any], before: int, journal_id: str, store: Store = LOOP) -> bool:
    from bot import operator_approval as A
    try:
        A.verify(bytes(e["approval_text"]), bytes(e["approval_signature"]), step=store.step[e["kind"]], later=True,
                 subject=subject(journal_id=journal_id, account=e["account"], data_source=e["data_source"], currency=e["currency"], peak=e["peak"], before=before))
    except (A.NotApproved, TypeError, ValueError):
        return False
    return True


def look(c: Any, *, account: str, data_source: str, limit: float, is_signed: Optional[Callable[[Dict[str, Any], int], bool]] = None, store: Store = LOOP) -> Dict[str, Any]:
    """{"blocked": text or None, "new": what a HALT row should say or None, "peak", "value", "currency", "event": number of the last event,
    "halts": the HALT rows that nobody has ended, "as_of", "last": time and value of the latest reading, "top": the highest value known since the
    starting point, also during a stop, "stopped": a HALT, written down or not}."""
    ev = events(c, account, data_source, store)
    base = halt = None
    halts: List[Dict[str, Any]] = []
    before = last = 0
    for e in ev:
        if e["kind"] == HALT:
            halt = halt or e
            halts.append(e)
        elif e["kind"] == RESET or halt is None:                         # a BASELINE never ends a stop
            base, halt, before, halts = e, None, last, []
        last = e["n"]
    out: Dict[str, Any] = {"blocked": None, "new": None, "peak": base and base["peak"], "value": base and base["peak"], "currency": base and base["currency"], "event": last, "halts": halts, "stopped": halt is not None}
    out["top"] = max([e["peak"] for e in [base, *halts] if e and _number(e["peak"])], default=None)
    r = c.execute("SELECT as_of_utc, net_liquidation FROM %s WHERE account=? AND data_source=? ORDER BY rowid DESC LIMIT 1" % store.readings, (account, data_source)).fetchone()
    out["as_of"], out["last"] = (r[0], r[1]) if r else (None, None)
    if halt is not None:
        return dict(out, blocked="risk_halt:%s:since_event_%d" % (halt["why"], halt["n"]))
    if base is None and data_source != DATA_SOURCE_SIMULATED:
        gone = c.execute("SELECT MIN(net_liquidation) FROM %s WHERE account=? AND data_source=?" % store.readings, (account, data_source)).fetchone()[0]
        if _number(gone) and gone <= 0:
            return dict(out, new="nothing_left", stopped=True, blocked="risk_halt:nothing_left:since_event_new")
        return dict(out, blocked="risk_halt_unknown:no_signed_starting_point")
    if base is not None and not _money(base["peak"]):
        return dict(out, blocked="risk_halt_unknown:starting_point")
    if base is not None and is_signed is not None and not is_signed(base, before):
        return dict(out, blocked="risk_halt_unknown:starting_point_not_signed")
    rows = c.execute("SELECT net_liquidation, currency FROM %s WHERE account=? AND data_source=? AND rowid>? ORDER BY rowid" % store.readings,
                     (account, data_source, base["after_snapshot"] if base else 0)).fetchall()
    for value, currency in rows:
        if not _number(value):
            return dict(out, blocked="risk_halt_unknown:value")
        if out["currency"] not in (None, currency) or not currency:
            return dict(out, blocked="risk_halt_unknown:currency")
        top = max(out["peak"] or value, value)
        lost = 1.0 - value / top if top > 0 else 1.0
        rise = value / (out["value"] or value) - 1.0 if value > 0 else -1.0
        why = "drawdown_%.4f" % lost if not lost < limit - 1e-9 else "rise_%.4f" % rise if rise > JUMP + 1e-9 else None
        out.update(peak=top, top=top, value=value, currency=currency)
        if why:
            return dict(out, new=why, stopped=True, blocked="risk_halt:%s:since_event_new" % why)
    return out


def add(c: Any, kind: str, *, at_utc: str, account: str, data_source: str, why: str, currency: Optional[str] = None, peak: Optional[float] = None, value: Optional[float] = None,
        number: Optional[str] = None, text: Optional[bytes] = None, signature: Optional[bytes] = None, store: Store = LOOP) -> None:
    c.execute("INSERT INTO %s (at_utc, kind, account, data_source, currency, peak, value, why, after_snapshot, approval_number, approval_text, approval_signature) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)" % store.events,
              (at_utc, kind, account, data_source, currency, peak, value, why, last_snapshot(c, store), number, text, signature))


def write_down(c: Any, *, at_utc: str, account: str, data_source: str, limit: float, store: Store = LOOP) -> None:
    """A stop that the readings show and no row says yet."""
    s = look(c, account=account, data_source=data_source, limit=limit, store=store)
    if s["new"]:
        add(c, HALT, at_utc=at_utc, account=account, data_source=data_source, why=s["new"], currency=s["currency"], peak=s["peak"], value=s["value"], store=store)


RESTORED = "restored_from_backup"


def mark_restored(c: Any, *, at_utc: str, name: str, limit: float, store: Store = LOOP) -> int:
    """A database that comes from a backup does not trade until the operator has compared it with what happened since. Returns the number of accounts."""
    who = real_accounts(c, store)
    for account, source in who:
        s = look(c, account=account, data_source=source, limit=limit, store=store)
        add(c, HALT, at_utc=at_utc, account=account, data_source=source, why="%s:%s" % (RESTORED, name), currency=s["currency"], peak=None if s["stopped"] else s["peak"], value=s["value"], store=store)
    return len(who)


def stops(c: Any, *, is_signed: Callable[[Dict[str, Any], int], bool], store: Store = LOOP) -> List[List[Optional[str]]]:
    """[begin, end] of every stop of an account that is not simulated; end None = nobody has ended it. Only a RESET with the operator's signature is an end."""
    out: List[List[Optional[str]]] = []
    for account, source in real_accounts(c, store):
        begin, last = None, 0
        for e in events(c, account, source, store):
            if e["kind"] == HALT:
                begin = begin or e["at_utc"]
            elif e["kind"] == RESET and begin and is_signed(e, last):
                out.append([begin, e["at_utc"]])
                begin = None
            last = e["n"]
        if begin:
            out.append([begin, None])
    return out

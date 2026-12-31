"""bot/scanner_risk/governor_store.py — M22 C01 (P-3, IP-4): how far may the automatic lane go right now?

The authority of each broker scope is kept in the database, so that a downgrade holds for the very next decision and after a
restart. Exactly two writers:
  * ``lower``         after an audited decision; can only lower the authority;
  * ``manual_reset``  the operator, with a reason; the only way up, written together with its audit row.
The reader fails closed: a row that is missing, damaged, or refers to a decision that does not exist means SIGNAL_ONLY.
In this version nobody can raise a real-money scope above SIGNAL_ONLY.

The tables are created only by ``create`` (a deployment step with its own approval), never on the side.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional, Tuple

from bot.risk_authority.audit_decisions import write_manual_reset_decision
from bot.risk_authority.authority import Authority
from bot.risk_authority.engine import RiskDecision
from bot.risk_authority.governor import GovernorState, apply_manual_reset, propose

SCOPES = ("ibkr_paper", "ibkr_live", "etoro_paper", "etoro_real")
REAL_MONEY = ("ibkr_live", "etoro_real")
_IN = lambda names: ",".join("'%s'" % n for n in names)                                                         # noqa: E731

SCHEMA = """
CREATE TABLE IF NOT EXISTS risk_governor_state (
  broker_scope TEXT PRIMARY KEY CHECK (broker_scope IN (%s)),
  authority TEXT NOT NULL CHECK (authority IN (%s)),
  latched_day_utc TEXT,
  latched_reasons_json TEXT NOT NULL DEFAULT '[]',
  manual_reset_required INTEGER NOT NULL CHECK (manual_reset_required IN (0,1)),
  fresh_consecutive_count INTEGER NOT NULL DEFAULT 0 CHECK (fresh_consecutive_count >= 0),
  updated_at_utc TEXT NOT NULL,
  updated_by TEXT NOT NULL CHECK (updated_by IN ('governor_propose','manual_reset')),
  source_decision_id TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version >= 1)
);
CREATE TABLE IF NOT EXISTS risk_governor_events (
  event_id TEXT PRIMARY KEY,
  broker_scope TEXT NOT NULL,
  authority_before TEXT NOT NULL,
  authority_after TEXT NOT NULL,
  cause TEXT NOT NULL,
  decision_id TEXT NOT NULL,
  actor TEXT NOT NULL,
  at_utc TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS risk_governor_events_keep_u BEFORE UPDATE ON risk_governor_events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS risk_governor_events_keep_d BEFORE DELETE ON risk_governor_events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
""" % (_IN(SCOPES), _IN([a.name for a in Authority]))

CLOSED = GovernorState(authority=Authority.SIGNAL_ONLY)


class StoreError(RuntimeError):
    pass


def create(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def read(conn: sqlite3.Connection, scope: str) -> Tuple[GovernorState, int, str]:
    """(state, version, why). ``why`` is empty only for a usable row; otherwise the state is SIGNAL_ONLY and the version 0."""
    if scope not in SCOPES:
        return CLOSED, 0, "unknown_scope"
    try:
        row = conn.execute("SELECT authority, latched_day_utc, latched_reasons_json, manual_reset_required, fresh_consecutive_count, source_decision_id, version, updated_by"
                           " FROM risk_governor_state WHERE broker_scope=?", (scope,)).fetchone()
        if row is None:
            return CLOSED, 0, "governor_state_missing"
        auth, day, reasons, manual, fresh, source, version, by = row
        reasons = json.loads(reasons)
        ok = (isinstance(reasons, list) and all(isinstance(r, str) for r in reasons) and manual in (0, 1) and isinstance(fresh, int) and fresh >= 0
              and isinstance(version, int) and version >= 1 and by in ("governor_propose", "manual_reset")
              and conn.execute("SELECT 1 FROM risk_decisions WHERE decision_id=?", (source,)).fetchone() is not None)
        state = GovernorState(authority=Authority.from_string(auth), latched_day_utc=day, latched_reasons=tuple(reasons), manual_reset_required=bool(manual), fresh_consecutive_count=fresh)
    except (sqlite3.Error, ValueError, TypeError, KeyError):
        return CLOSED, 0, "governor_state_unreadable"
    if not ok:
        return CLOSED, 0, "governor_state_invalid"
    if scope in REAL_MONEY and state.authority > Authority.SIGNAL_ONLY:
        return CLOSED, 0, "real_money_scope_is_switched_off"
    return state, version, ""


def _write(conn: sqlite3.Connection, scope: str, before: Authority, s: GovernorState, version: int, by: str, decision_id: str, actor: str, cause: str, now: str) -> None:
    """Compare-and-swap on ``version``: whoever read an older state writes nothing."""
    row = (s.authority.name, s.latched_day_utc, json.dumps(list(s.latched_reasons)), int(s.manual_reset_required), s.fresh_consecutive_count, now, by, decision_id)
    if version == 0:
        conn.execute("INSERT INTO risk_governor_state (authority, latched_day_utc, latched_reasons_json, manual_reset_required, fresh_consecutive_count, updated_at_utc, updated_by, source_decision_id,"
                     " broker_scope, version) VALUES (?,?,?,?,?,?,?,?,?,1)", (*row, scope))
    else:
        n = conn.execute("UPDATE risk_governor_state SET authority=?, latched_day_utc=?, latched_reasons_json=?, manual_reset_required=?, fresh_consecutive_count=?, updated_at_utc=?, updated_by=?,"
                         " source_decision_id=?, version=version+1 WHERE broker_scope=? AND version=?", (*row, scope, version)).rowcount
        if n != 1:
            raise StoreError("the governor state was changed in between")
    conn.execute("INSERT INTO risk_governor_events VALUES (?,?,?,?,?,?,?,?)", ("ge-" + uuid.uuid4().hex, scope, before.name, s.authority.name, cause, decision_id, actor, now))


def _now(now: Optional[datetime]) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()


def lower(conn: sqlite3.Connection, scope: str, decision: RiskDecision, *, actor: str, now: Optional[datetime] = None) -> GovernorState:
    """Apply an audited decision. A missing or unusable row stays as it is: it already means SIGNAL_ONLY, and only the operator can create one."""
    if decision.broker_scope != scope:
        raise StoreError("the decision belongs to another scope")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        state, version, why = read(conn, scope)
        if why:
            return state
        after = propose(state.authority, decision, state)
        if after.authority > state.authority:
            raise StoreError("a decision may never raise the authority")
        if after != state:
            _write(conn, scope, state.authority, after, version, "governor_propose", decision.decision_id, actor, ",".join(decision.reason_codes) or decision.result, _now(now))
        return after


def manual_reset(conn: sqlite3.Connection, scope: str, authority: Authority, *, reason: str, actor: str, now: Optional[datetime] = None) -> str:
    """The operator sets the authority of one scope. Returns the id of the audit row."""
    if scope not in SCOPES or not isinstance(authority, Authority):
        raise StoreError("unknown scope or authority")
    if scope in REAL_MONEY and authority > Authority.SIGNAL_ONLY:
        raise StoreError("a real-money scope cannot be raised in this version")
    if not str(reason).strip() or not str(actor).strip():
        raise StoreError("a reset needs a reason and a name")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        state, version, why = read(conn, scope)
        if why and conn.execute("SELECT 1 FROM risk_governor_state WHERE broker_scope=?", (scope,)).fetchone():
            version = conn.execute("SELECT version FROM risk_governor_state WHERE broker_scope=?", (scope,)).fetchone()[0]
        decision_id = write_manual_reset_decision(conn, switches_cleared=[], reason_text="scope %s to %s: %s" % (scope, authority.name, reason), actor=actor, now_iso=_now(now))
        _write(conn, scope, state.authority, apply_manual_reset(state, new_authority=authority), version, "manual_reset", decision_id, actor, "manual_reset", _now(now))
        return decision_id


__all__ = ["SCOPES", "REAL_MONEY", "StoreError", "create", "read", "lower", "manual_reset"]

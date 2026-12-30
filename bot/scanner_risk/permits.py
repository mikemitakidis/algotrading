"""bot/scanner_risk/permits.py — M22 C01 (IP-7): one permission, one order.

An "allow" of M14 is written down together with the ONE order it was given for (``grant``, by the gate). Before anything is sent,
the broker's side must ``claim`` it with the order that it is really about to send:
  * the order must be the same in every part: its own reference, scope, contract number, symbol, side, whole shares, entry, stop
    and target as sent, kind of protection, strategy version. One difference refuses;
  * the rules must be the same: a policy that was changed since, or an authority that was lowered, refuses;
  * the claim is written in one locked transaction, and the database allows one per decision and one per order reference. Of
    two callers at the same moment only one is first. The same order may ask again and hears ``first=False``: **it may already
    be at the broker. The caller has to look for the reference there and must not simply send again.** Another order never passes.
A permission lives 30 seconds, also for asking again. Any error refuses. Rows are never changed or deleted.

A claim says "may be sent once", not "was sent". A claimed order that was never sent stays claimed; a new one needs a new
reference and a new decision. The tables are created only by ``create`` (a deployment step with its own approval).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from bot.broker_allocation import POLICY_KEY
from bot.risk_authority.authority import Authority
from bot.scanner_risk import governor_store

ACTOR = "scanner"
MAX_AGE_SEC = 30.0
CONTRACT = {"ibkr": r"ibkr_conid:[1-9][0-9]*", "etoro": r"etoro_instrument:[1-9][0-9]*"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS risk_order_permits (
  decision_id TEXT PRIMARY KEY,
  order_ref TEXT NOT NULL,
  order_digest TEXT NOT NULL,
  order_json TEXT NOT NULL,
  policy_digest TEXT NOT NULL,
  authority TEXT NOT NULL,
  granted_at_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS risk_order_claims (
  decision_id TEXT PRIMARY KEY,
  order_ref TEXT NOT NULL UNIQUE,
  order_digest TEXT NOT NULL,
  claimed_by TEXT NOT NULL,
  claimed_at_utc TEXT NOT NULL
);
""" + "".join("CREATE TRIGGER IF NOT EXISTS %s_keep_%s BEFORE %s ON %s BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n" % (t, a[0].lower(), a, t)
              for t in ("risk_order_permits", "risk_order_claims") for a in ("UPDATE", "DELETE"))


class PermitError(ValueError):
    pass


def create(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def _price(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def order_quantity(position_size: Any) -> Optional[int]:
    """Whole shares as the IBKR adapter would send them. None = there is no size; the adapter would then order one share, which nobody decided."""
    return max(1, round(float(position_size))) if _price(position_size) else None


@dataclass(frozen=True)
class Order:
    """The order as it would be sent. ``order_ref`` is chosen once per order, before the decision, and never used again."""
    order_ref: str
    scope: str
    contract: str                        # the broker's own number, "ibkr_conid:265598". A ticker is refused
    symbol: str
    side: str
    quantity: int
    entry: float
    stop: float
    target: float
    protection: str                      # kind and duration of all legs, in the words of the adapter
    strategy_version: int

    def __post_init__(self):
        text = (self.order_ref, self.symbol, self.protection)
        if not all(isinstance(t, str) and t and t == t.strip() for t in text) or len(self.order_ref) > 40:
            raise PermitError("order_reference_or_text_missing")
        if self.scope not in governor_store.SCOPES or not isinstance(self.contract, str) or not re.fullmatch(CONTRACT[self.scope.split("_")[0]], self.contract, re.ASCII):
            raise PermitError("contract_not_identified")
        if type(self.quantity) is not int or self.quantity < 1 or type(self.strategy_version) is not int or not all(_price(p) for p in (self.entry, self.stop, self.target)):
            raise PermitError("order_incomplete")
        if not (self.side == "long" and self.stop < self.entry < self.target or self.side == "short" and self.target < self.entry < self.stop):
            raise PermitError("order_stop_or_target_on_the_wrong_side")

    def text(self) -> str:
        d = asdict(self)
        d.update({k: float(d[k]) for k in ("entry", "stop", "target")})
        return json.dumps(d, sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.text().encode()).hexdigest()


def order_from(intent: Any, *, scope: str, order_ref: str, contract: str, protection: str) -> Order:
    """The one way from an intent to an order, for the gate and for the broker's side. Whole shares and cents, as the IBKR adapter sends them."""
    qty = order_quantity(intent.position_size)
    if qty is None or not all(_price(p) for p in (intent.entry_price, intent.stop_loss, intent.target_price)):
        raise PermitError("intent_incomplete")
    return Order(order_ref, scope, contract, intent.symbol, intent.direction, qty, float(intent.entry_price), round(float(intent.stop_loss), 2), round(float(intent.target_price), 2), protection,
                 intent.strategy_version)


def policy_digest(conn: sqlite3.Connection) -> str:
    """The stored policy, byte by byte. No policy, no digest: ``grant`` and ``claim`` then refuse."""
    row = conn.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
    if row is None or not isinstance(row[0], str) or not row[0]:
        raise PermitError("policy_missing")
    return hashlib.sha256(row[0].encode()).hexdigest()


def grant(conn: sqlite3.Connection, decision_id: str, order: Order, *, policy: str, authority: Authority, now: datetime) -> None:
    """``policy``: the digest read BEFORE the decision, so that a change during the decision is noticed at the claim."""
    with conn:
        conn.execute("INSERT INTO risk_order_permits VALUES (?,?,?,?,?,?,?)", (decision_id, order.order_ref, order.digest(), order.text(), policy, authority.name, now.astimezone(timezone.utc).isoformat()))


@dataclass(frozen=True)
class Claim:
    ok: bool
    reason: str
    first: bool = False                  # only then may the order be sent without looking for it at the broker


def claim(conn: sqlite3.Connection, decision_id: Any, order: Any, *, claimed_by: str, now: datetime) -> Claim:
    """Never raises. ``ok`` is given only after the claim is safely stored."""
    if not isinstance(decision_id, str) or not decision_id or not isinstance(order, Order) or not isinstance(claimed_by, str) or not claimed_by.strip():
        return Claim(False, "no_decision_or_no_order")
    if conn.in_transaction:                                         # the caller could undo the claim after the order was sent
        return Claim(False, "inside_another_transaction")
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            answer = _claim(conn, decision_id, order, claimed_by, now)
        return answer
    except (sqlite3.Error, PermitError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return Claim(False, "claim_error:%s" % type(exc).__name__)


def _claim(conn: sqlite3.Connection, decision_id: str, order: Order, claimed_by: str, now: datetime) -> Claim:
    row = conn.execute("SELECT taken_at, broker_scope, requested_action, request_json, result, source, actor FROM risk_decisions WHERE decision_id=?", (decision_id,)).fetchone()
    if row is None:
        return Claim(False, "unknown_decision")
    taken, scope, action, request, result, source, actor = row
    if result != "allow" or action != "trade_open" or source != "auto" or actor != ACTOR:
        return Claim(False, "decision_is_no_permission")
    permit = conn.execute("SELECT order_ref, order_digest, policy_digest, authority FROM risk_order_permits WHERE decision_id=?", (decision_id,)).fetchone()
    if permit is None:
        return Claim(False, "decision_has_no_permit")               # for example a decision of a shadow run
    if permit[:2] != (order.order_ref, order.digest()):
        return Claim(False, "decision_is_for_another_order")
    r = json.loads(request)                                         # M14's own record, independent of the permit. It does not name stop and target
    if (scope, r["symbol"], r["side"], r["leverage"]) != (order.scope, order.symbol, order.side, 1):
        return Claim(False, "decision_is_for_another_order")
    if not _price(r["amount_usd"]) or order.quantity * order.entry > r["amount_usd"] + 1e-6:
        return Claim(False, "amount_above_the_decision")
    if not timedelta(seconds=-5) <= now - datetime.fromisoformat(str(taken).replace("Z", "+00:00")) <= timedelta(seconds=MAX_AGE_SEC):
        return Claim(False, "decision_too_old")
    if policy_digest(conn) != permit[2]:
        return Claim(False, "policy_changed_since_the_decision")
    state, _, unusable = governor_store.read(conn, order.scope)
    if unusable or state.authority < Authority.from_string(permit[3]):
        return Claim(False, "authority_lowered_since_the_decision")
    old = conn.execute("SELECT decision_id, order_ref FROM risk_order_claims WHERE decision_id=? OR order_ref=?", (decision_id, order.order_ref)).fetchall()
    if old == [(decision_id, order.order_ref)]:
        return Claim(True, "same_order_again", first=False)
    if old:
        return Claim(False, "order_reference_already_used")
    conn.execute("INSERT INTO risk_order_claims VALUES (?,?,?,?,?)", (decision_id, order.order_ref, order.digest(), claimed_by, now.astimezone(timezone.utc).isoformat()))
    return Claim(True, "claimed", first=True)


__all__ = ["Claim", "Order", "PermitError", "claim", "create", "grant", "order_from", "order_quantity", "policy_digest"]

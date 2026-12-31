"""bot/scanner_risk/permits.py — M22 C01 (IP-7): one permission, one order, and room for it is reserved.

An "allow" of M14 is written down together with the ONE order it was given for (``grant``, by the gate). Before anything is sent,
the broker's side must ``claim`` it with the order that it is really about to send:
  * the order must be the same in every part: its own reference, scope, contract number, symbol, side, whole shares, entry, stop
    and target as sent, kind of protection, strategy version. One difference refuses;
  * the rules must be the same: a policy that was changed since, or an authority that was lowered, refuses;
  * **there must still be room.** M14 sees an order only after it has become a position. So M14's own rules are asked once more
    here, with every order added that was claimed and is not yet settled. Two good decisions cannot break a limit together;
  * the claim is written in one locked transaction, and the database allows one per decision and one per order reference. Of
    two callers at the same moment only one gets ``may_send=True``.
``may_send`` is the only permission, and it is given ONCE per order. The same order asking again hears ``known=True`` and may
NOT send: it may already be at the broker. ``admission.resolve`` finds out, by looking for the reference.
A permission lives 30 seconds. Any error refuses. Rows are never changed or deleted.

A claim says "may be sent once", not "was sent". Its room stays reserved until it is PROVEN that the order was cancelled without
a fill, is closed again, or is counted by M14 as a position. **Not being seen at the broker is no such proof, however long it
lasts**: a late order would then meet room that somebody else has taken. Only the operator can release a missing order
(``admission.release``), after the program and the gateway session that sent it are provably gone. The claim therefore writes down who
sends (``session_proof``); a sender that cannot be identified gets no permission. If the order turns up even then, every new claim is refused until its end is proven. An order that was claimed and never sent is over: a new one
needs a new reference and a new decision. The tables are created only by ``create`` (a deployment step with its own approval).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from bot.broker_allocation import POLICY_KEY, load_policy
from bot.risk_authority.authority import Authority
from bot.risk_authority.engine import RiskContext, TradeRequest, decide, policy_view_from_allocation_policy
from bot.risk_authority.snapshot import RiskSnapshot, ScopeView, _build_global_view, assemble_snapshot
from bot.scanner_risk import governor_store, session_proof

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
  claimed_at_utc TEXT NOT NULL,
  broker_scope TEXT NOT NULL,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL CHECK (side IN ('long','short')),
  quantity INTEGER NOT NULL CHECK (quantity >= 1),
  amount_usd REAL NOT NULL CHECK (amount_usd > 0),
  contract TEXT NOT NULL,
  before_qty REAL,
  before_read_at TEXT,
  sender TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS risk_order_events (
  n INTEGER PRIMARY KEY AUTOINCREMENT,
  order_ref TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('arrived','missing','released','rejected','counted','closed')),
  evidence TEXT NOT NULL,
  at_utc TEXT NOT NULL
);
""" + "".join("CREATE TRIGGER IF NOT EXISTS %s_keep_%s BEFORE %s ON %s BEGIN SELECT RAISE(ABORT, 'append-only'); END;\n" % (t, a[0].lower(), a, t)
              for t in ("risk_order_permits", "risk_order_claims", "risk_order_events") for a in ("UPDATE", "DELETE"))


SETTLED = ("released", "rejected", "counted", "closed")         # the last event decides: an order that turns up later is open again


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
    may_send: bool                       # True once in the life of an order, never again
    reason: str
    known: bool = False                  # this same order was claimed before. It may be at the broker: look for it, do not send


def unsettled(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Every claimed order whose end is not proven, of all brokers."""
    rows = conn.execute("SELECT c.order_ref, c.broker_scope, c.symbol, c.side, c.quantity, c.amount_usd, c.claimed_at_utc, c.contract,"
                        " (SELECT kind FROM risk_order_events e WHERE e.order_ref=c.order_ref ORDER BY n DESC LIMIT 1) FROM risk_order_claims c ORDER BY c.claimed_at_utc, c.order_ref").fetchall()
    names = ("order_ref", "scope", "symbol", "side", "quantity", "amount_usd", "claimed_at_utc", "contract", "last")
    return [d for d in (dict(zip(names, r)) for r in rows) if d["last"] not in SETTLED]


def number_of(contract: str) -> int:
    return int(contract.split(":")[1])


def turned_up(conn: sqlite3.Connection) -> List[str]:
    """Orders that arrived after the operator had released their room, and whose end is not proven yet."""
    released = {r[0] for r in conn.execute("SELECT DISTINCT order_ref FROM risk_order_events WHERE kind='released'")}
    return [o["order_ref"] for o in unsettled(conn) if o["order_ref"] in released]


def held(view: ScopeView, contract: str) -> Optional[float]:
    """Signed quantity of exactly this contract in M14's reading. None = not known: one position without its number could be this one."""
    if not view.is_exposure_known() or view.exposure_fetched_at_utc is None or any(type(p.get("instrument_id")) is not int for p in view.positions):
        return None
    return float(sum(p["qty"] if p["side"] == "long" else -p["qty"] for p in view.positions if p["instrument_id"] == number_of(contract)))


def with_reservations(snap: RiskSnapshot, orders: List[Dict[str, Any]]) -> RiskSnapshot:
    """What M14 would see if every unsettled order were a position already. An order that is a position too is counted twice: too strict, never too loose."""
    scopes = dict(snap.scopes)
    for o in orders:
        v = scopes[o["scope"]]
        scopes[o["scope"]] = replace(v, open_positions=v.open_positions + 1, capital_deployed=v.capital_deployed + o["amount_usd"],
                                     positions=(*v.positions, dict(symbol=o["symbol"], side=o["side"], qty=float(o["quantity"]), exposure_usd=o["amount_usd"], instrument_id=number_of(o["contract"]))))
    return replace(snap, scopes=scopes, global_view=_build_global_view(scopes))


def claim(conn: sqlite3.Connection, decision_id: Any, order: Any, *, claimed_by: str, now: datetime) -> Claim:
    """Never raises. ``may_send`` is given only after the claim is safely stored."""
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
    old = conn.execute("SELECT decision_id FROM risk_order_claims WHERE decision_id=? OR order_ref=?", (decision_id, order.order_ref)).fetchall()
    if old == [(decision_id,)]:
        return Claim(False, "claimed_before_look_for_it_at_the_broker", known=True)
    if old:
        return Claim(False, "order_reference_already_used")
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
    if turned_up(conn):
        return Claim(False, "an_order_turned_up_after_its_room_was_released")
    try:
        sender = session_proof.identify(order.scope)
    except (OSError, session_proof.NotProven):
        return Claim(False, "sender_not_identified")
    snap = assemble_snapshot(conn)
    # The market was proven open and the quote fresh for this decision, at most 30 seconds ago; both are not asked again.
    ask = RiskContext(broker_scope=order.scope, requested_action="trade_open", current_authority=state.authority, market_open=True)
    full = decide(ask, with_reservations(snap, unsettled(conn)), TradeRequest(symbol=order.symbol, amount_usd=r["amount_usd"], side=order.side, sl=order.stop, tp=order.target),
                  policy=policy_view_from_allocation_policy(load_policy(conn)))
    if full.result != "allow":
        return Claim(False, "no_room_with_the_orders_on_their_way:%s" % ",".join(full.reason_codes))
    before = snap.scopes[order.scope]                               # what the account held of this contract before the order, for ``admission.settle``
    conn.execute("INSERT INTO risk_order_claims VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (decision_id, order.order_ref, order.digest(), claimed_by, now.astimezone(timezone.utc).isoformat(), order.scope, order.symbol,
                                                                               order.side, order.quantity, float(r["amount_usd"]), order.contract, held(before, order.contract), before.exposure_fetched_at_utc, sender))
    return Claim(True, "claimed")


__all__ = ["Claim", "Order", "PermitError", "SETTLED", "claim", "create", "grant", "held", "number_of", "order_from", "order_quantity", "policy_digest", "turned_up", "unsettled", "with_reservations"]

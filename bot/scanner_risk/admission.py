"""bot/scanner_risk/admission.py — M22 C01 (IP-7): the last step before an order leaves, and what happens if it breaks off. NOT CONNECTED.

``send_once``  compares the legs that would really be sent with the approved order, claims it, and hands it over ONE time. Whatever
               goes wrong after the claim, it never tries again: the state is then "unknown", and only the broker can tell.
``resolve``    writes down what the broker shows for one reference. It sends nothing and allows nothing to be sent.
      found                          -> arrived; its room stays reserved
      entry dead and nothing filled  -> rejected; the room is free
      bought and sold again in full  -> closed; the room is free
      not found                      -> not arrived, but only if EVERY source of the broker could be read and enough time has passed
      not found, a source missing    -> nothing is known, nothing changes
  An order that turns up after all is open again.
``settle``     when a later reading of the account contains the position, M14 counts it itself and the reservation ends.
Broker, clock and connection are handed in. This module knows no broker library.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from bot.paper_loop_d2.broker_port import DEAD_STATUSES, OrderLookup
from bot.risk_authority.snapshot import assemble_snapshot
from bot.scanner_risk import permits

SEND_WITHIN_SEC = 10.0                   # a process that stood still after its claim must not wake up and send
NOT_ARRIVED_AFTER_SEC = 60.0             # an order on its way is not "missing"; far more than SEND_WITHIN_SEC
COUNTED_AFTER_SEC = 5.0                  # the reading of the account must be that much younger than the last fill


@dataclass(frozen=True)
class Legs:
    """Exactly the objects that would go to the broker."""
    contract: Any
    entry: Any
    target: Any
    stop: Any


def protection_of(legs: Legs) -> str:
    """What ``Order.protection`` must say: kind and duration of all three legs."""
    return "; ".join("%s %s %s" % (n, o.orderType, o.tif) for n, o in (("entry", legs.entry), ("target", legs.target), ("stop", legs.stop)))


def _set_fields(o: Any) -> Dict[str, Any]:
    """Every field that differs from the broker library's default."""
    out = {}
    for f in dataclasses.fields(o):
        default = f.default if f.default is not dataclasses.MISSING else f.default_factory() if f.default_factory is not dataclasses.MISSING else None
        if getattr(o, f.name) != default:
            out[f.name] = getattr(o, f.name)
    return out


def differences(order: permits.Order, legs: Legs, *, account: str) -> List[str]:
    """Every way in which the legs are not the approved order. A field that nobody expected counts too: it could change what the order does."""
    way, back = ("BUY", "SELL") if order.side == "long" else ("SELL", "BUY")
    parent = getattr(legs.entry, "orderId", 0)
    same = dict(totalQuantity=order.quantity, account=account, orderRef=order.order_ref)
    want = (("contract", legs.contract, dict(secType="STK", conId=int(order.contract.split(":")[1]), symbol=order.symbol, currency="USD"), ("exchange", "primaryExchange", "localSymbol", "tradingClass")),
            ("entry", legs.entry, dict(same, action=way, orderType="MKT", tif="DAY", transmit=False), ("orderId",)),
            ("target", legs.target, dict(same, action=back, orderType="LMT", tif="GTC", transmit=False, lmtPrice=order.target, parentId=parent), ("orderId",)),
            ("stop", legs.stop, dict(same, action=back, orderType="STP", tif="GTC", auxPrice=order.stop, parentId=parent), ("orderId",)))
    out: List[str] = []
    for name, o, must, free in want:
        have = _set_fields(o)
        out += ["%s.%s" % (name, k) for k in sorted({*must, *have} - {*free}) if k not in must or have.get(k) != must[k] or isinstance(have.get(k), bool) != isinstance(must[k], bool)]
    if type(parent) is not int or parent < 1:
        out.append("entry.orderId")
    if not account:
        out.append("account")
    if protection_of(legs) != order.protection:
        out.append("protection")
    return out


@dataclass(frozen=True)
class Sent:
    state: str                           # "refused": nothing left. "handed_over": the broker took it. "unknown": it may have left
    reason: str


def send_once(conn: sqlite3.Connection, decision_id: str, order: permits.Order, legs: Legs, *, account: str, place: Callable[[Legs], Any], claimed_by: str,
              clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> Sent:
    try:
        wrong = differences(order, legs, account=account)
    except Exception as exc:
        return Sent("refused", "legs_unreadable:%s" % type(exc).__name__)
    if wrong:
        return Sent("refused", "legs_differ_from_the_approved_order:%s" % ",".join(wrong))
    claimed_at = clock()
    c = permits.claim(conn, decision_id, order, claimed_by=claimed_by, now=claimed_at)
    if c.may_send is not True:
        return Sent("unknown" if c.known else "refused", c.reason)
    if not timedelta(0) <= clock() - claimed_at <= timedelta(seconds=SEND_WITHIN_SEC):
        return Sent("refused", "too_late_after_the_claim")
    try:
        place(legs)                      # the only call in this file that can send, and it is reached once per order
    except Exception as exc:
        return Sent("unknown", "broke_off_while_sending:%s" % type(exc).__name__)
    return Sent("handed_over", "claimed")


def _claimed(conn: sqlite3.Connection, order_ref: str) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT broker_scope, symbol, side, quantity, claimed_at_utc FROM risk_order_claims WHERE order_ref=?", (order_ref,)).fetchone()
    return None if row is None else dict(zip(("scope", "symbol", "side", "quantity", "claimed_at_utc"), row))


def _last(conn: sqlite3.Connection, order_ref: str) -> Optional[str]:
    row = conn.execute("SELECT kind FROM risk_order_events WHERE order_ref=? ORDER BY n DESC LIMIT 1", (order_ref,)).fetchone()
    return row[0] if row else None


def _note(conn: sqlite3.Connection, order_ref: str, kind: str, evidence: Dict[str, Any], now: datetime) -> str:
    if _last(conn, order_ref) != kind:
        conn.execute("INSERT INTO risk_order_events (order_ref, kind, evidence, at_utc) VALUES (?,?,?,?)", (order_ref, kind, json.dumps(evidence, sort_keys=True), now.astimezone(timezone.utc).isoformat()))
    return kind


def _judge(c: Dict[str, Any], seen: OrderLookup, looked_at: datetime) -> Tuple[Optional[str], Dict[str, Any]]:
    way = "BUY" if c["side"] == "long" else "SELL"
    bought = sum(f.qty for f in seen.fills if f.side == way)
    sold = sum(f.qty for f in seen.fills if f.side != way)
    entry = [o for o in seen.orders if o.side == way]
    proof = dict(orders=len(seen.orders), entry_status=sorted({str(o.status) for o in entry}), filled=bought, filled_back=sold, complete=seen.complete)
    if not seen.orders and not seen.fills:
        waited = (looked_at - datetime.fromisoformat(c["claimed_at_utc"])).total_seconds()
        return ("not_arrived" if seen.complete is True and waited >= NOT_ARRIVED_AFTER_SEC else None), dict(proof, waited_sec=waited)
    if seen.complete is True and entry and all(o.status in DEAD_STATUSES for o in entry):
        if not bought and not sold:
            return "rejected", proof
        if bought == sold:
            return "closed", proof
    if seen.complete is True and bought == sold == c["quantity"]:
        return "closed", proof
    return "arrived", proof


def _check(conn: sqlite3.Connection, order_ref: str, seen: Any) -> None:
    if not isinstance(seen, OrderLookup) or seen.order_ref != order_ref:
        raise ValueError("the broker's answer is for another reference")
    if conn.in_transaction:
        raise ValueError("inside another transaction")


def resolve(conn: sqlite3.Connection, order_ref: str, seen: OrderLookup, *, looked_at: datetime) -> str:
    """``looked_at``: when the broker was asked. Returns the state after this look; "unknown" if the look proves nothing."""
    _check(conn, order_ref, seen)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        c = _claimed(conn, order_ref)
        if c is None:
            raise ValueError("this reference was never claimed")
        kind, proof = _judge(c, seen, looked_at)
        if kind is None:
            return _last(conn, order_ref) or "unknown"
        if kind == "arrived" and _last(conn, order_ref) == "counted":
            return "counted"                # M14 sees the position itself
        return _note(conn, order_ref, kind, proof, looked_at)


def settle(conn: sqlite3.Connection, order_ref: str, seen: OrderLookup, *, now: datetime) -> bool:
    """End the reservation once M14's own reading of the account, taken after the last fill, holds the whole position."""
    _check(conn, order_ref, seen)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        c = _claimed(conn, order_ref)
        if c is None or _last(conn, order_ref) != "arrived":
            return False
        way = "BUY" if c["side"] == "long" else "SELL"
        if seen.complete is not True or sum(f.qty for f in seen.fills if f.side == way) != c["quantity"] or any(f.side != way for f in seen.fills):
            return False                    # not filled completely, or already being closed: the reservation stays
        v = assemble_snapshot(conn).scopes[c["scope"]]
        if not v.is_exposure_known() or v.exposure_fetched_at_utc is None:
            return False
        read_at, last_fill = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in (v.exposure_fetched_at_utc, max(f.time_utc for f in seen.fills)))
        if read_at < last_fill + timedelta(seconds=COUNTED_AFTER_SEC):
            return False
        here = sum(p["qty"] for p in v.positions if p["symbol"] == c["symbol"] and p["side"] == c["side"])
        others = sum(o["quantity"] for o in permits.unsettled(conn) if o["order_ref"] != order_ref and (o["scope"], o["symbol"], o["side"]) == (c["scope"], c["symbol"], c["side"]) and o["last"] == "arrived")
        if here < c["quantity"] + others:   # the shares in the account could belong to another order of ours
            return False
        _note(conn, order_ref, "counted", dict(read_at=v.exposure_fetched_at_utc, quantity=here), now)
        return True


__all__ = ["Legs", "Sent", "differences", "protection_of", "resolve", "send_once", "settle"]

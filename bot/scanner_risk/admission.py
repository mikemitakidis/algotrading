"""bot/scanner_risk/admission.py — M22 C01 (IP-7): the last step before an order leaves, and what happens if it breaks off. NOT CONNECTED.

``send_once``  compares the legs that would really be sent with the approved order, claims it, and hands it over ONE time. Whatever
               goes wrong after the claim, it never tries again: the state is then "unknown", and only the broker can tell.
``resolve``    writes down what the broker shows for one reference. It sends nothing and allows nothing to be sent.
      found                              -> arrived; its room stays reserved
      entry cancelled, nothing filled    -> rejected; the room is free
      bought and sold again in full      -> closed; the room is free
      not found by a complete look       -> missing; **its room stays reserved**. No waiting time proves that it will not arrive
      not found, a source missing        -> nothing is known, nothing changes
  An order that turns up after all is open again.
``release``    the operator gives the room of a missing order back: with a name and a reason, on a later day, after the session that
               sent it has ended, and after one more complete look. If the order turns up even then, every new claim is refused.
``settle``     ends a reservation because M14 counts the position itself. Shares that were there before prove nothing. So the
               quantity of exactly this contract before the order, plus EVERY execution in it since, must be exactly what M14's
               later reading shows, and the executions of this order must be among them.
               **The IBKR reader does not deliver the contract number yet. Until then a reservation ends only by ``closed``.**
Broker, clock and connection are handed in. This module knows no broker library.
"""
from __future__ import annotations

import dataclasses
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from bot.paper_loop_d2.broker_port import FillView, OrderLookup
from bot.risk_authority.snapshot import assemble_snapshot
from bot.scanner_risk import permits

SEND_WITHIN_SEC = 10.0                   # a process that stood still after its claim must not wake up and send
MISSING_AFTER_SEC = 60.0                 # before that, "not found" is not even worth a note
CLEAR_OF_READING_SEC = 5.0               # an execution so close to a reading of the account could be in it or not
CANCELLED = ("Cancelled", "ApiCancelled")        # "Inactive" can become active again: it proves no end
NEW_YORK = ZoneInfo("America/New_York")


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
    want = (("contract", legs.contract, dict(secType="STK", conId=permits.number_of(order.contract), symbol=order.symbol, currency="USD"), ("exchange", "primaryExchange", "localSymbol", "tradingClass")),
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
    row = conn.execute("SELECT broker_scope, symbol, side, quantity, claimed_at_utc, contract, before_qty, before_read_at FROM risk_order_claims WHERE order_ref=?", (order_ref,)).fetchone()
    return None if row is None else dict(zip(("scope", "symbol", "side", "quantity", "claimed_at_utc", "contract", "before_qty", "before_read_at"), row))


def _last(conn: sqlite3.Connection, order_ref: str) -> Optional[str]:
    row = conn.execute("SELECT kind FROM risk_order_events WHERE order_ref=? ORDER BY n DESC LIMIT 1", (order_ref,)).fetchone()
    return row[0] if row else None


def _note(conn: sqlite3.Connection, order_ref: str, kind: str, evidence: Dict[str, Any], now: datetime) -> str:
    if _last(conn, order_ref) != kind:
        conn.execute("INSERT INTO risk_order_events (order_ref, kind, evidence, at_utc) VALUES (?,?,?,?)", (order_ref, kind, json.dumps(evidence, sort_keys=True), now.astimezone(timezone.utc).isoformat()))
    return kind


def _time(t: Any) -> datetime:
    out = datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    if out.tzinfo is None:
        raise ValueError("a time without zone")
    return out


def _judge(c: Dict[str, Any], seen: OrderLookup, looked_at: datetime) -> Tuple[Optional[str], Dict[str, Any]]:
    way = "BUY" if c["side"] == "long" else "SELL"
    bought = sum(f.qty for f in seen.fills if f.side == way)
    sold = sum(f.qty for f in seen.fills if f.side != way)
    entry = [o for o in seen.orders if o.side == way]
    proof = dict(orders=len(seen.orders), entry_status=sorted({str(o.status) for o in entry}), filled=bought, filled_back=sold, complete=seen.complete)
    if not seen.orders and not seen.fills:
        waited = (looked_at - _time(c["claimed_at_utc"])).total_seconds()
        return ("missing" if seen.complete is True and waited >= MISSING_AFTER_SEC else None), dict(proof, waited_sec=waited)
    number = str(permits.number_of(c["contract"]))
    if seen.complete is not True or any(str(x.con_id) != number for x in (*entry, *seen.fills)):
        return "arrived", proof             # something is there. Its end is proven only by a complete look at exactly this contract
    if entry and all(o.status in CANCELLED for o in entry) and bought == sold:
        return ("closed" if bought else "rejected"), proof
    if bought == sold == c["quantity"]:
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
        last = _last(conn, order_ref)
        if kind is None or kind == "missing" and last not in (None, "missing"):
            return last or "unknown"        # not being seen (any more) changes nothing that was known or decided before
        if kind == "arrived" and (last == "counted" or last in ("closed", "rejected") and seen.complete is not True):
            return last                     # M14 sees the position itself; and half a look does not undo a proven end
        return _note(conn, order_ref, kind, proof, looked_at)


def release(conn: sqlite3.Connection, order_ref: str, seen: OrderLookup, *, looked_at: datetime, sender_ended_at: datetime, operator: str, reason: str) -> str:
    """Give the room of a missing order back. ``sender_ended_at``: when the program AND the gateway session that could have sent it had both ended."""
    _check(conn, order_ref, seen)
    if not all(isinstance(t, str) and t.strip() for t in (operator, reason)):
        raise ValueError("a release needs a name and a reason")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        c = _claimed(conn, order_ref)
        if c is None or _last(conn, order_ref) != "missing":
            raise ValueError("only an order that a complete look has not found can be released")
        if seen.complete is not True or seen.orders or seen.fills:
            raise ValueError("the last look before the release must be complete and find nothing")
        claimed_at = _time(c["claimed_at_utc"])
        if not claimed_at < sender_ended_at <= looked_at - timedelta(seconds=MISSING_AFTER_SEC) or looked_at.astimezone(NEW_YORK).date() <= claimed_at.astimezone(NEW_YORK).date():
            raise ValueError("the sender must have ended before the look, and the look must be on a later day in New York")
        return _note(conn, order_ref, "released", dict(operator=operator, reason=reason, sender_ended_at=sender_ended_at.isoformat(), complete=True), looked_at)


@dataclass(frozen=True)
class Executions:
    """EVERY purchase and sale in one contract of one account between two moments, by whomever. ``complete``: the broker's list covers all of it."""
    scope: str
    contract: str
    since: datetime
    until: datetime
    complete: bool
    fills: Tuple[FillView, ...]


def settle(conn: sqlite3.Connection, order_ref: str, trades: Executions, *, now: datetime) -> bool:
    """End the reservation if the account proves that M14 now counts these very shares. Every doubt keeps it."""
    if not isinstance(trades, Executions):
        raise ValueError("the executions of the contract are needed")
    if conn.in_transaction:
        raise ValueError("inside another transaction")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        c = _claimed(conn, order_ref)
        if c is None or _last(conn, order_ref) != "arrived" or c["before_qty"] is None or c["before_read_at"] is None:
            return False
        v = assemble_snapshot(conn).scopes[c["scope"]]
        after = permits.held(v, c["contract"])
        if after is None or trades.complete is not True or (trades.scope, trades.contract) != (c["scope"], c["contract"]):
            return False
        first, last, clear = _time(c["before_read_at"]), _time(v.exposure_fetched_at_utc), timedelta(seconds=CLEAR_OF_READING_SEC)
        if not trades.since <= first < last <= trades.until or last > now + clear:
            return False
        way, number, change, mine, ids = ("BUY" if c["side"] == "long" else "SELL"), str(permits.number_of(c["contract"])), 0.0, 0.0, set()
        for f in trades.fills:
            at, trade = _time(f.time_utc), f.exec_id.rpartition(".")[0] or f.exec_id        # IBKR counts corrections of one execution in the last part
            if str(f.con_id) != number or f.side not in ("BUY", "SELL") or not f.qty > 0 or trade in ids or min(abs(at - first), abs(at - last)) <= clear:
                return False
            ids.add(trade)
            if not first < at < last:
                if f.order_ref == order_ref:
                    return False                # a part of this order lies outside the two readings
                continue
            change += f.qty if f.side == "BUY" else -f.qty
            if f.order_ref == order_ref:
                if f.side != way:
                    return False                # already being closed
                mine += f.qty
        if mine != c["quantity"] or c["before_qty"] + change != after:
            return False
        _note(conn, order_ref, "counted", dict(before=c["before_qty"], executed=change, after=after, own=mine, read_at=v.exposure_fetched_at_utc), now)
        return True


__all__ = ["Executions", "Legs", "Sent", "differences", "protection_of", "release", "resolve", "send_once", "settle"]

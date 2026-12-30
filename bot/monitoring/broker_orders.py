"""M21 A14 (RD-12a) - the broker side of the duplicate-order check (pure, no I/O).

``check_broker_orders`` compares every working order of the IBKR PAPER account with the
loop journal. The orders come from ``tools.monitoring.broker_orders_reader`` (this package
contains no broker connection).

Check rules. The three orders of one bracket share one ``orderRef``, so equal references
are normal; what is wrong is two orders for the same LEG. Legs come from the loop's own
``classify_owned_orders`` (journal permIds first, then side and order type):
  ALARM    two working orders claim one leg; an order's identity contradicts its journal
           row; a working order belongs to a finished trade; a working order carries the
           loop's prefix but no journal row knows it; an order cannot be attributed; the
           broker lists different orders under one permanent id; one order fits two trades.
  UNKNOWN  no reading, an old reading, a leg that cannot be told, or a smaller quantity
           that no partial exit explains.
The journal says which leg an order SHOULD be; the broker's own side, type, quantity and
permanent id must agree (``_leg_faults``). Price changes keep all four, so an amended price is
not a fault. An exit smaller than the trade is legitimate only by exactly what the other
exit order has already filled (IBKR reduces the sibling); larger is never legitimate.
Read the broker BEFORE the journal: the loop writes a row before it submits, so a journal
read afterwards knows every order the broker listed.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Iterable, List, Mapping, Optional, Tuple

from bot.monitoring.checks import (ALARM, CRITICAL, MAX_CLOCK_LEAD, OK, UNKNOWN, CheckResult,
                                   _parse)
from bot.paper_loop_d2.broker_port import (LEG_ENTRY, LEG_FLATTEN, LEG_SL, LEG_TP,
                                           ORDER_REF_PREFIX, OrderView, classify_owned_orders,
                                           entry_side, exit_side, flatten_ref, leg_perm_ids)

BROKER_DUPLICATES = "duplicate_orders_broker"
MAX_READING_AGE = timedelta(minutes=2)
# A trade that just finished may still have a leg the broker is cancelling.
SETTLE = timedelta(minutes=5)
FINISHED = ("CLOSED", "REJECTED", "NOT_SUBMITTED")
# What the loop sends for each leg (IBKRBroker._make_bracket and flatten_owned; pinned by a test).
LEG_TYPES = {LEG_ENTRY: ("MKT",), LEG_TP: ("LMT",), LEG_SL: ("STP", "STP LMT"), LEG_FLATTEN: ("MKT",)}
_EPS = 1e-6


class BrokerOrdersUnavailable(RuntimeError):
    """The broker's working orders could not be read completely. str() is a fixed reason."""


@dataclass(frozen=True)
class BrokerOrdersReading:
    account: str
    as_of_utc: str
    orders: Tuple[OrderView, ...]
    filled: Mapping[str, float] = field(default_factory=dict)      # permId -> quantity already filled


def _unique(orders: Iterable[OrderView]) -> Tuple[List[OrderView], List[str]]:
    """(distinct records in a fixed order, permIds listed with different contents).
    IB may list one order twice while its status moves on; nothing else may differ."""
    seen = {}
    for o in orders:
        seen.setdefault((o.perm_id, repr(replace(o, status=None))), o)
    out = [seen[k] for k in sorted(seen)]
    perms = [o.perm_id for o in out]
    return out, sorted({p for p in perms if perms.count(p) > 1})


def _leg_faults(row: Mapping[str, Any], legs: Mapping[str, OrderView],
                filled: Mapping[str, float]) -> Tuple[List[str], List[str]]:
    """(contradictions, doubts) between what each leg should be and what the broker shows."""
    bad, doubt = [], []
    recorded = {leg: perm for perm, leg in leg_perm_ids(row).items()}
    try:
        planned = float(row["qty"])
    except (KeyError, TypeError, ValueError):
        planned = float("nan")
    for leg, o in sorted(legs.items()):
        want = (entry_side if leg == LEG_ENTRY else exit_side)(row["direction"])
        if o.side != want:
            bad.append("%s order is on the wrong side" % leg)
        if (o.order_type or "").upper() not in LEG_TYPES[leg]:
            bad.append("%s order has the wrong type" % leg)
        if recorded.get(leg) not in (None, o.perm_id):
            bad.append("%s order is not the recorded one" % leg)
        if o.order_ref and (o.order_ref == flatten_ref(row["order_ref"])) != (leg == LEG_FLATTEN):
            bad.append("%s order carries another leg's reference" % leg)
        if o.qty is None or not o.qty > 0 or not planned > 0:
            doubt.append("%s quantity cannot be compared" % leg)
        elif o.qty > planned + _EPS:
            bad.append("%s order is larger than the trade" % leg)
        elif o.qty < planned - _EPS and leg != LEG_FLATTEN:        # a close order sells what is left
            sibling = legs.get({LEG_TP: LEG_SL, LEG_SL: LEG_TP}.get(leg, ""))
            done = filled.get(sibling.perm_id, 0.0) if sibling is not None else 0.0
            if abs(planned - o.qty - done) > _EPS:
                doubt.append("%s order is smaller than the trade" % leg)
    return bad, doubt


def check_broker_orders(journal_orders: Iterable[Mapping[str, Any]],
                        reading: Optional[BrokerOrdersReading], *, now: datetime,
                        unavailable: str = "not_read") -> CheckResult:
    def result(status: str, detail: str) -> CheckResult:
        return CheckResult(BROKER_DUPLICATES, status, CRITICAL, detail)
    if reading is None:
        return result(UNKNOWN, "broker open orders unavailable: %s" % unavailable)
    at = _parse(reading.as_of_utc)
    if at is None or not -MAX_CLOCK_LEAD <= now - at <= MAX_READING_AGE:
        return result(UNKNOWN, "broker open orders reading is not current")
    rows = list(journal_orders)
    if any(not o.perm_id for o in reading.orders):
        return result(UNKNOWN, "broker order without a permanent id")
    if any(not o.symbol for o in reading.orders):
        return result(UNKNOWN, "broker order without a symbol")        # the reader refuses it too
    orders, twice = _unique(reading.orders)
    alarms, unclear, claimed, refs = [], [], set(), set()
    if twice:
        alarms.append("the broker lists different orders under one permanent id (%d)" % len(twice))
    for row in rows:
        if not row.get("order_ref"):
            continue                     # never sent to a broker with an identity
        legs, owned, conflicts = classify_owned_orders(row, orders, account=reading.account)
        ref = row["order_ref"]
        mine = {o.perm_id for o in owned}
        if mine & claimed:
            alarms.append("%s: a working order also belongs to another trade" % ref)
        claimed |= mine
        bad, doubt = _leg_faults(row, legs, reading.filled)
        alarms += ["%s: %s" % (ref, b) for b in bad]
        unclear += ["%s: %s" % (ref, d) for d in doubt]
        refs |= {ref, flatten_ref(ref)}
        for c in conflicts:
            if c.startswith("two broker orders claim leg"):
                alarms.append("%s: %s" % (ref, c))
            elif "cannot tell which leg" in c:
                unclear.append("%s: a working order's leg cannot be told" % ref)
            else:
                alarms.append("%s: a working order contradicts its journal row" % ref)
        if not owned:
            continue
        if row.get("state") in FINISHED:
            upd = _parse(row.get("updated_at_utc"))
            what = "%s: %d working order(s) for a %s trade" % (ref, len(owned), row["state"])
            if upd is not None and -MAX_CLOCK_LEAD <= now - upd <= SETTLE:
                unclear.append(what + " that just finished")
            else:
                alarms.append(what)
        if LEG_FLATTEN in legs and LEG_ENTRY in legs:
            alarms.append("%s: entry and close orders work at the same time" % ref)
    for o in orders:
        if o.perm_id in claimed or o.order_ref in refs:
            continue                     # judged with its journal row above
        ours = (o.order_ref or "").startswith(ORDER_REF_PREFIX)
        alarms.append("%s order %s (%s)" % (
            "loop" if ours else "unattributed", o.order_id or "of another client",
            "unknown to this journal" if ours else "not placed by the loop"))
    if alarms:
        return result(ALARM, "; ".join(alarms + unclear))
    if unclear:
        return result(UNKNOWN, "; ".join(unclear))
    return result(OK, "%d working order(s), one per leg, all known to the journal" % len(orders))


__all__ = ["BROKER_DUPLICATES", "BrokerOrdersReading", "BrokerOrdersUnavailable",
           "check_broker_orders"]

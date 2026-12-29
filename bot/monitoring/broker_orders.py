"""M21 A14 (RD-12a) - the broker side of the duplicate-order check (pure, no I/O).

``check_broker_orders`` compares every working order of the IBKR PAPER account with the
loop journal. The orders come from ``tools.monitoring.broker_orders_reader`` (this package
contains no broker connection).

Check rules. The three orders of one bracket share one ``orderRef``, so equal references
are normal; what is wrong is two orders for the same LEG. Legs come from the loop's own
``classify_owned_orders`` (journal permIds first, then side and order type):
  ALARM    two working orders claim one leg; an order's identity contradicts its journal
           row; a working order belongs to a finished trade; a working order carries the
           loop's prefix but no journal row knows it; an order cannot be attributed.
  UNKNOWN  no reading, an old reading, or a leg that cannot be told.
Read the broker BEFORE the journal: the loop writes a row before it submits, so a journal
read afterwards knows every order the broker listed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, List, Mapping, Optional, Tuple

from bot.monitoring.checks import (ALARM, CRITICAL, MAX_CLOCK_LEAD, OK, UNKNOWN, CheckResult,
                                   _parse)
from bot.paper_loop_d2.broker_port import (LEG_ENTRY, LEG_FLATTEN,
                                           ORDER_REF_PREFIX, OrderView, classify_owned_orders,
                                           flatten_ref)

BROKER_DUPLICATES = "duplicate_orders_broker"
MAX_READING_AGE = timedelta(minutes=2)
# A trade that just finished may still have a leg the broker is cancelling.
SETTLE = timedelta(minutes=5)
FINISHED = ("CLOSED", "REJECTED", "NOT_SUBMITTED")


class BrokerOrdersUnavailable(RuntimeError):
    """The broker's working orders could not be read completely. str() is a fixed reason."""


@dataclass(frozen=True)
class BrokerOrdersReading:
    account: str
    as_of_utc: str
    orders: Tuple[OrderView, ...]


def _unique(orders: Iterable[OrderView]) -> List[OrderView]:
    """The same order listed twice by IB (same permId) is one order."""
    return list({o.perm_id: o for o in orders}.values())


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
    orders, rows = _unique(reading.orders), list(journal_orders)
    if any(not o.perm_id for o in reading.orders):
        return result(UNKNOWN, "broker order without a permanent id")
    alarms, unclear, claimed, refs = [], [], set(), set()
    for row in rows:
        if not row.get("order_ref"):
            continue                     # never sent to a broker with an identity
        legs, owned, conflicts = classify_owned_orders(row, orders, account=reading.account)
        ref = row["order_ref"]
        claimed |= {o.perm_id for o in owned}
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

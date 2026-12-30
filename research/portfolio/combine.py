"""research.portfolio.combine — one list of positions and orders from several brokers and our own journal (M23 D03; pure, SHADOW ONLY)

The broker knows WHAT is held, our journal knows WHY. Adding both would count everything twice; using only one would hide
trades made by hand, or lose the strategy. So the broker's figures decide the amounts, and the journal only names the strategy.
Where the two contradict each other, the position is UNKNOWN: ``exposure.report`` then says so instead of guessing.

A position or order without a proven identity (``identity``) keeps its amount, but ``exposure.report`` never nets it and calls
no limit kept.

Input rows are plain dictionaries in the form that the existing read-only readers produce, plus ``broker_id``, the broker's own number of the
paper. The eToro reader delivers it (``instrument_id``), **the IBKR reader does not**. The checked list does not exist yet.
  positions   symbol, side (long/short), qty, mark_price, currency, exposure_usd          (bot/risk_authority readers)
  orders      symbol, side (buy/sell), qty, filled, price, currency, group (orders of which only one can fill), opens (never closes a position)
  trades      client_ref, symbol, direction, qty, state, strategy_id                       (loop_orders)
Nothing here reads a broker, a file or a database.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from research.portfolio.exposure import Item
from research.portfolio.identity import IdentityMap, broker_number

BY_HAND, NO_STRATEGY = "not from our journal", "strategy unknown"
WAITING, HELD, CLEAR = ("PENDING_SUBMIT", "SUBMITTED"), ("OPEN",), ("CLOSED", "REJECTED", "NOT_SUBMITTED", "CANCELLED", "EXPIRED")
AGREE = 0.02                 # the broker's own value and quantity times price may differ by this share


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _unknown(broker: str, what: str) -> Item:
    return Item(broker, NO_STRATEGY, what, float("nan"), None)


def combine(positions: Mapping[str, Optional[Sequence[Mapping[str, Any]]]], orders: Mapping[str, Optional[Sequence[Mapping[str, Any]]]],
            trades: Mapping[str, Optional[Sequence[Mapping[str, Any]]]], *, identity: IdentityMap, as_of: date) -> Tuple[List[Item], List[str]]:
    """Items for ``exposure.report`` and every contradiction in words. A broker that is missing in ``orders`` or ``trades`` counts as unreadable."""
    items: List[Item] = []
    said: List[str] = []

    def doubt(broker: str, what: str, why: str) -> None:
        items.append(_unknown(broker, what))
        said.append("%s: %s" % (broker, why))

    def paper(broker: str, number: Any, sym: str, cur: str) -> Optional[str]:
        found, why = identity.find(broker, number, sym, cur, as_of)
        if found is None:
            said.append("%s: %s cannot be identified, %s" % (broker, sym, why))
        return found
    if not positions:
        return [_unknown("?", "all positions")], ["no broker was read"]
    for b in sorted({*positions, *orders, *trades}):
        held: Dict[str, float] = {}
        price: Dict[str, Tuple[float, str, Optional[str], Optional[str]]] = {}
        broken = set()
        if positions.get(b) is None:
            doubt(b, "all positions", "the positions cannot be read")
        for p in positions.get(b) or []:
            sym, qty, mark, cur = str(p.get("symbol") or "").strip(), _number(p.get("qty")), _number(p.get("mark_price")), str(p.get("currency") or "").strip().upper()
            if not sym or p.get("side") not in ("long", "short") or qty is None or qty <= 0 or mark is None or mark <= 0 or not cur:
                doubt(b, sym or "a position", "a position is incomplete (%s)" % (sym or "no symbol"))
                broken.add(sym)
                continue
            if sym in price or sym in broken:
                doubt(b, sym, "%s is listed twice" % sym)
                broken.add(sym)
                continue
            own = _number(p.get("exposure_usd"))
            if cur == "USD" and own is not None and abs(abs(own) - qty * mark) > AGREE * qty * mark:
                doubt(b, sym, "the value of %s does not fit quantity and price" % sym)
                broken.add(sym)
                continue
            held[sym], price[sym] = qty if p["side"] == "long" else -qty, (mark, cur, broker_number(p.get("broker_id")), paper(b, p.get("broker_id"), sym, cur))
        ours: Dict[str, Dict[str, float]] = {}
        journal = trades.get(b)
        if journal is None:
            said.append("%s: our journal cannot be read, so no strategy can be named" % b)
        for t in journal or []:
            sym, qty, state = str(t.get("symbol") or "").strip(), _number(t.get("qty")), t.get("state")
            if state in CLEAR or state in WAITING:                  # a waiting order is counted from the broker's order list
                continue
            if state not in HELD or not sym or qty is None or qty <= 0 or t.get("direction") not in ("long", "short"):
                doubt(b, sym or "a trade", "a trade needs review (%s, %s)" % (sym or "no symbol", state))
                continue
            s = ours.setdefault(sym, {})
            name = str(t.get("strategy_id") or "").strip() or NO_STRATEGY
            s[name] = s.get(name, 0.0) + (qty if t["direction"] == "long" else -qty)
        for sym in sorted({*held, *ours} - broken):
            have, mine = held.get(sym, 0.0), ours.get(sym, {})
            total = sum(mine.values())
            if positions.get(b) is None:
                continue                                            # already unknown as a whole
            if total and (have * total <= 0 or abs(total) > abs(have) + 1e-9):
                doubt(b, sym, "our journal holds %g %s, the broker %g" % (total, sym, have))
            if not have:
                continue
            mark, cur, _, ident = price[sym]
            if journal is None or (total and (have * total <= 0 or abs(total) > abs(have) + 1e-9)):
                items.append(Item(b, NO_STRATEGY, sym, have, mark, cur, instrument=ident))
                continue
            items += [Item(b, n, sym, q, mark, cur, instrument=ident) for n, q in sorted(mine.items()) if q]
            if abs(have - total) > 1e-9:
                items.append(Item(b, BY_HAND, sym, have - total, mark, cur, instrument=ident))
        if orders.get(b) is None:
            doubt(b, "all open orders", "the open orders cannot be read")
        groups: Dict[Tuple[str, str], Item] = {}
        for k, o in enumerate(orders.get(b) or []):
            sym, qty, done = str(o.get("symbol") or "").strip(), _number(o.get("qty")), _number(o.get("filled"))
            near = price.get(sym, (None, "", None, None))
            if near[2] != broker_number(o.get("broker_id")):          # the same ticker, but another paper: its price says nothing here
                near = (None, "", None, None)
            at, cur = _number(o.get("price")) or near[0], str(o.get("currency") or near[1] or "").strip().upper()
            if not sym or o.get("side") not in ("buy", "sell") or qty is None or done is None or not 0 <= done <= qty or qty <= 0 or not at or at <= 0 or not cur:
                doubt(b, sym or "an order", "an order is incomplete (%s)" % (sym or "no symbol"))
                continue
            if qty == done:
                continue
            i = Item(b, NO_STRATEGY, sym, (qty - done) * (1 if o["side"] == "buy" else -1), at, cur, True, paper(b, o.get("broker_id"), sym, cur), o["opens"] if isinstance(o.get("opens"), bool) else b.startswith("etoro"))
            g = (str(o.get("group") or "") or "single %d" % k, o["side"])
            if g not in groups or abs(i.qty * at) > abs(groups[g].qty * groups[g].price):      # stop and target: only one can fill
                groups[g] = i
        items += groups.values()
    return items, sorted(set(said))


__all__ = ["combine", "BY_HAND", "NO_STRATEGY"]

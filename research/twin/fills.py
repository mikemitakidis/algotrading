"""D08, part 1: were the orders filled as the cost model assumed?

Reads the order loop's own journal (opened read-only) and compares each finished trade of the PAPER account with what the research assumes.
It is a report. It changes no cost model, no limit and no order.

What is compared, always per share and in basis points, positive = worse for us:

    entry        fill against the middle of bid and ask at the moment of sending (``quote_at_send``, recorded since this change)
    take_profit  fill against the limit of the order
    stop_loss    fill against the trigger of the order
    drift        middle at sending against the price of the signal. NOT a cost of the broker: it is what waiting cost or gained
    fees         what IBKR reported, in USD, beside the modelled commission

What it can NOT say, and repeats in every report: IBKR fills paper orders from the quote, without a queue and without moving the market, and
the loop buys one share. So nothing here supports an order of 5,000 USD, a capacity, or the fills of a funded account.
"""
from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from research.evidence.costs import CostModel

PAPER = "ibkr_paper"
LEGS = ("entry", "take_profit", "stop_loss")
MIN_N, MIN_DAYS = 30, 10
LIMITS = ("paper fills come from the quote: no queue, no effect on the market", "one share per order: nothing about 5,000 USD or capacity", "nothing about a funded account")
TOO_FEW, WORSE, NOT_WORSE, UNDECIDED = "TOO_FEW", "WORSE_THAN_ASSUMED", "NOT_WORSE_THAN_ASSUMED", "UNDECIDED"


def _num(v: Any, *, positive: bool = True) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or (positive and v <= 0):
        return None
    return float(v)


def read(path: str) -> Dict[str, Any]:
    """{"trades": [...], "left_out": {reason: n}}. Every row is either used or counted with a reason."""
    con = sqlite3.connect("%s?mode=ro" % Path(path).resolve().as_uri(), uri=True)
    try:
        con.row_factory = sqlite3.Row
        orders = [dict(r) for r in con.execute("SELECT * FROM loop_orders ORDER BY planned_at_utc, client_ref")]
        cycles = {r["cycle_key"]: r["details_json"] for r in con.execute("SELECT cycle_key, details_json FROM loop_cycles")}
    finally:
        con.close()
    out: List[Dict[str, Any]] = []
    left: Counter = Counter()
    for o in orders:
        if o["data_source"] != PAPER:
            left["not_the_paper_account"] += 1
        elif o["state"] != "CLOSED":
            left["not_finished:%s" % o["state"]] += 1
        elif o["direction"] != "long":
            left["not_a_purchase"] += 1
        else:
            out.append(trade(o, cycles.get(o["cycle_key"])))
    return {"trades": out, "left_out": dict(left)}


def _middle(details: Optional[str], symbol: str) -> Dict[str, Optional[float]]:
    try:
        q = json.loads(details)["quote_at_send"]
        bid, ask = _num(q["bid"]), _num(q["ask"])
        ok = q["symbol"] == symbol and bid is not None and ask is not None and bid <= ask
    except (TypeError, ValueError, KeyError):
        ok = False
    return {"mid": (bid + ask) / 2.0, "half_spread_bps": (ask - bid) / (ask + bid) * 1e4} if ok else {"mid": None, "half_spread_bps": None}


def trade(o: Dict[str, Any], details: Optional[str]) -> Dict[str, Any]:
    """One finished purchase. A number that cannot be known is None, never 0."""
    m, buy, sell = _middle(details, o["symbol"]), _num(o["entry_fill_price"]), _num(o["exit_fill_price"])
    signal, mid = _num(o["entry_ref_price"]), m["mid"]
    leg = o["exit_reason"] if o["exit_reason"] in LEGS[1:] else None
    asked = _num(o[leg]) if leg else None
    return {"client_ref": o["client_ref"], "symbol": o["symbol"], "day": str(o["planned_at_utc"])[:10], "qty": _num(o["qty"]),
            "half_spread_bps": m["half_spread_bps"],
            "entry": (buy - mid) / mid * 1e4 if buy and mid else None,
            "drift": (mid - signal) / signal * 1e4 if mid and signal else None,
            "exit_leg": leg, "exit_reason": o["exit_reason"],
            "exit": (asked - sell) / asked * 1e4 if asked and sell else None,
            "fees": None if _num(o["entry_fees"], positive=False) is None or _num(o["exit_fees"], positive=False) is None else float(o["entry_fees"]) + float(o["exit_fees"])}


def assumed(model: CostModel) -> Dict[str, float]:
    """What the research takes off per side. A limit order is filled at its limit: 0."""
    side = model.half_spread_bps + model.slippage_bps
    return {"entry": side, "take_profit": 0.0, "stop_loss": side}


def _interval(values: np.ndarray, days: Sequence[str], seed: int = 7, draws: int = 2000) -> List[float]:
    """95 percent for the mean, drawing whole days: trades of one day are not independent of each other."""
    names = sorted(set(days))
    groups = [values[[i for i, d in enumerate(days) if d == n]] for n in names]
    sums, sizes = np.array([g.sum() for g in groups]), np.array([len(g) for g in groups])
    pick = np.random.default_rng(seed).integers(0, len(names), size=(draws, len(names)))
    means = sums[pick].sum(1) / sizes[pick].sum(1)
    return [float(x) for x in np.quantile(means, [0.025, 0.975])]


def judge(values: Sequence[float], days: Sequence[str], limit: float) -> Dict[str, Any]:
    a = np.asarray(values, dtype=float)
    r: Dict[str, Any] = {"n": len(a), "days": len(set(days)), "assumed_bps": limit, "mean_bps": None, "median_bps": None, "worst_bps": None, "interval_bps": None}
    if len(a):
        r.update(mean_bps=float(a.mean()), median_bps=float(np.median(a)), worst_bps=float(a.max()))
    if len(a) < MIN_N or r["days"] < MIN_DAYS:
        return dict(r, verdict=TOO_FEW)
    low, high = r["interval_bps"] = _interval(a, days)
    return dict(r, verdict=WORSE if low > limit else NOT_WORSE if high <= limit else UNDECIDED)


def report(data: Dict[str, Any], model: CostModel = CostModel()) -> Dict[str, Any]:
    """Each leg by itself. There is no total: a good leg must not hide a bad one."""
    trades, limit = data["trades"], assumed(model)
    if len({t["client_ref"] for t in trades}) != len(trades):
        raise ValueError("a trade is there twice")
    have = {"entry": [(t["entry"], t["day"]) for t in trades if t["entry"] is not None]}
    for leg in LEGS[1:]:
        have[leg] = [(t["exit"], t["day"]) for t in trades if t["exit_leg"] == leg and t["exit"] is not None]
    gone = Counter(data["left_out"])
    gone["entry_without_a_quote"] += sum(t["entry"] is None for t in trades)
    gone["exit_without_a_price_of_its_own"] += sum(t["exit"] is None for t in trades)          # closed by time or by hand: no price was recorded to compare with
    fees = [(t["fees"], 2.0 * model.commission_per_share * t["qty"]) for t in trades if t["fees"] is not None and t["qty"]]
    gone["fees_unknown"] += len(trades) - len(fees)
    drift, spread = [t["drift"] for t in trades if t["drift"] is not None], [t["half_spread_bps"] for t in trades if t["half_spread_bps"] is not None]
    return {"trades": len(trades), "legs": {leg: judge([v for v, _ in have[leg]], [d for _, d in have[leg]], limit[leg]) for leg in LEGS},
            "drift_bps": {"n": len(drift), "mean": float(np.mean(drift)) if drift else None, "median": float(np.median(drift)) if drift else None, "is_a_cost_of_the_broker": False},
            "half_spread_seen_bps": {"n": len(spread), "median": float(np.median(spread)) if spread else None, "assumed": model.half_spread_bps},
            "fees_usd": {"n": len(fees), "reported": float(sum(f for f, _ in fees)) if fees else None, "modelled": float(sum(m for _, m in fees)) if fees else None},
            "left_out": {k: v for k, v in sorted(gone.items()) if v}, "cost_model": model.name, "cannot_say": list(LIMITS), "changes": "nothing"}


__all__ = ["read", "trade", "report", "judge", "assumed", "TOO_FEW", "WORSE", "NOT_WORSE", "UNDECIDED", "LIMITS"]

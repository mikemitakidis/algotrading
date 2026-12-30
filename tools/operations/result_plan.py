"""tools/operations/result_plan.py — M21 C-5: the one question about profit, and exactly how it will be answered. Fixed BEFORE day 1.

PROPOSAL, part of the registration (tools/operations/day_rule.py). It is separate from the question which days count.

  Question    Would the average result per trade be above zero with the costs of a normal order?
  Sample      The first 200 trades ENTERED since the first registered day, in the order of entry. Not the first 200 closed ones:
              that would prefer quick exits. Every trade counts, also one from a day that did not qualify.
  Unit        R: the result divided by the amount risked (entry price to stop).
  Costs       The loop buys ONE share. The broker's minimum fee is then up to 1% of the price per order, which can be as large as
              the whole risk and says nothing about a real position. So the fee is the one of a normal order (``order_usd``), and
              slippage is added, because paper fills are kinder than real ones. THESE COSTS ARE A MODEL: no order of that size was
              ever placed. What was really observed with one share (fees charged, entry price against the price at the decision)
              is always reported next to it, separately, and the answer never claims a result for the modelled size.
  Test        One-sided, 95%: we would only ever act on "above zero". Lower limit = mean - t * standard error. Trades of the same
              week share the market, so weeks are the independent units; the larger of the weekly and the simple error is used.
  Unclear     A trade without a provable result counts as a full loss plus costs. More than 5% of them: no answer at all.
  One look    Before all 200 are settled the program prints only how many are missing, never an interim result. The answer is
              written once and never calculated again. A change of the system starts a new sample.
  Meaning     "ABOVE ZERO (MODELLED COSTS)" is evidence about the signals of the paper period. It is no observed profit, says nothing
              about fills or market impact at that size, and is no reason by itself to promote anything. "NOT SHOWN" is not proof
              of the opposite.

Read-only except for the one result file. No broker, no network.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
ABOVE, NOT_SHOWN, NO_ANSWER = "ABOVE ZERO (MODELLED COSTS)", "NOT SHOWN", "NO ANSWER"
FINAL = (ABOVE, NOT_SHOWN, NO_ANSWER)


@dataclass(frozen=True)
class Plan:
    version: int = 2
    trades: int = 200
    better_than: float = 0.0
    confidence: float = 0.95
    order_usd: float = 5000.0              # a normal position; the loop's own upper limit
    fee_per_share: float = 0.005           # IBKR Pro, fixed
    fee_minimum: float = 1.0
    fee_maximum_share: float = 0.01
    slippage: float = 0.0005               # of the price, for each of the two orders
    unclear_r: float = -1.5
    max_unclear_share: float = 0.05
    min_weeks: int = 12
    settle_days: int = 10                  # after this an open or unclear trade is "unclear"; the longest trade lasts 3 days


def _t(v: Any) -> datetime:
    t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("a time without a zone")
    return t.astimezone(timezone.utc)


def order_cost(price: float, shares: float, plan: Plan) -> float:
    """Fee and slippage per share for one order."""
    fee = min(max(plan.fee_per_share * shares, plan.fee_minimum), plan.fee_maximum_share * price * shares)
    return fee / shares + plan.slippage * price


def trade_r(o: Mapping[str, Any], plan: Plan) -> Optional[Dict[str, float]]:
    """Net R of one closed trade; None = no provable result."""
    try:
        entry, out, stop, qty = (float(o[k]) for k in ("entry_fill_price", "exit_fill_price", "stop_loss", "qty"))
        side = {"long": 1.0, "short": -1.0}[o["direction"]]
    except (KeyError, TypeError, ValueError):
        return None
    risk = side * (entry - stop)
    if o["state"] != "CLOSED" or not all(map(math.isfinite, (entry, out, stop, qty))) or min(entry, out, stop, qty) <= 0 or risk <= 0:
        return None
    gross, shares = side * (out - entry) / risk, plan.order_usd / entry
    r = dict(gross=gross, modelled=gross - (order_cost(entry, shares, plan) + order_cost(out, shares, plan)) / risk)
    if o.get("entry_fees") is not None and o.get("exit_fees") is not None:
        r["observed_fees"] = float(o["entry_fees"]) + float(o["exit_fees"])
        r["observed"] = gross - r["observed_fees"] / (risk * qty)
    try:
        r["entry_worse_by"] = side * (entry / float(o["entry_ref_price"]) - 1.0)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    return r


def lower_limit(values: Sequence[float], groups: Sequence[Any], confidence: float) -> Dict[str, float]:
    from scipy import stats
    n, mean = len(values), sum(values) / len(values)
    per: Dict[Any, float] = {}
    for v, g in zip(values, groups):
        per[g] = per.get(g, 0.0) + v - mean
    k = len(per)
    if k < 2:
        raise ValueError("at least two weeks are needed")
    weekly = math.sqrt(k / (k - 1) * sum(x * x for x in per.values())) / n
    simple = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1) / n)
    se = max(weekly, simple)
    return dict(mean=mean, se=se, weeks=k, lower=mean - float(stats.t.ppf(confidence, k - 1)) * se)


def evaluate(orders: Optional[Sequence[Mapping[str, Any]]], plan: Plan, first_open: datetime, now: datetime) -> Dict[str, Any]:
    """``orders``: all rows of loop_orders, None = unreadable. Returns only a status until the sample is complete."""
    if orders is None:
        return dict(status="UNKNOWN", text="the trade journal cannot be read")
    try:
        entered = sorted((_t(o["entry_filled_at_utc"]), str(o["client_ref"]), o) for o in orders if o["entry_filled_at_utc"])
    except ValueError:
        return dict(status="UNKNOWN", text="a trade has no usable time")
    sample = [(t, o) for t, _, o in entered if t >= first_open][:plan.trades]
    if len(sample) < plan.trades:
        return dict(status="NOT YET", text="%d of %d trades entered" % (len(sample), plan.trades))
    rs = [trade_r(o, plan) for _, o in sample]
    waiting = sum(r is None and now - t < timedelta(days=plan.settle_days) for r, (t, _) in zip(rs, sample))
    if waiting:
        return dict(status="NOT YET", text="%d of the %d trades are not settled" % (waiting, plan.trades))
    unclear = sum(r is None for r in rs)
    if unclear > plan.max_unclear_share * plan.trades:
        return dict(status=NO_ANSWER, text="%d trades have no provable result" % unclear)
    weeks = [t.astimezone(NY).isocalendar()[:2] for t, _ in sample]
    if len(set(weeks)) < plan.min_weeks:
        return dict(status=NO_ANSWER, text="the trades fall into only %d weeks" % len(set(weeks)))
    res = lower_limit([plan.unclear_r if r is None else r["modelled"] for r in rs], weeks, plan.confidence)
    known = [r for r in rs if r is not None]
    fees = [r for r in known if "observed" in r]
    worse = [r["entry_worse_by"] for r in known if "entry_worse_by" in r]
    average = lambda v: sum(v) / len(v) if v else None                                                           # noqa: E731
    observed = dict(trades_with_fees=len(fees), mean_r=average([r["observed"] for r in fees]), fees_usd=sum(r["observed_fees"] for r in fees) if fees else None,
                    trades_with_entry_price=len(worse), entry_worse_by=average(worse))
    above = res["lower"] > plan.better_than
    return dict(status=ABOVE if above else NOT_SHOWN, unclear=unclear, before_costs=average([r["gross"] for r in known]), modelled=dict(res, order_usd=plan.order_usd, slippage=plan.slippage), observed=observed,
                text="average %.3f R, lower 95%% limit %.3f R, with MODELLED costs of a %d dollar order. No such order was placed" % (res["mean"], res["lower"], plan.order_usd),
                details=["observed with one share, all fees as charged: %s (%d of %d trades, fees %s in total)" % (
                             "unknown" if observed["mean_r"] is None else "average %.3f R" % observed["mean_r"], len(fees), plan.trades, "unknown" if not fees else "$%.2f" % observed["fees_usd"]),
                         "observed entry price against the price at the decision: %s (%d trades)" % ("unknown" if not worse else "%.3f%% worse" % (100 * observed["entry_worse_by"]), len(worse)),
                         "not measured: fills and market impact at %d dollars" % plan.order_usd])


def answer_once(result: Dict[str, Any], registration_digest: str, file: Path, now: datetime) -> Dict[str, Any]:
    """Write a final answer exactly once; later calls return the first one."""
    if file.exists():
        old = json.loads(file.read_text())
        if old["registration"] != registration_digest:
            raise ValueError("the stored answer belongs to another registration")
        return old
    if result["status"] in ("NOT YET", "UNKNOWN"):
        return result
    body = dict(result, registration=registration_digest, answered_at_utc=now.isoformat())
    with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        f.write(json.dumps(body, indent=1, sort_keys=True, allow_nan=False))
    return body


def as_dict(plan: Plan) -> Dict[str, Any]:
    return asdict(plan)

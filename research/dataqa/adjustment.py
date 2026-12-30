"""research.dataqa.adjustment — splits and dividends without knowledge of the future (M21 A17/B01; pure, no network)

The store keeps RAW prices. Two views are made from them, always for one day ``as_of``:
  * ``as_known``       the chart as somebody saw it on that evening: earlier bars are rescaled by the splits that had already
                       happened. A split that comes later changes nothing, so no future knowledge enters a past price.
  * ``holding_result`` what an owner really gained between two closes, with split shares and cash dividends.
Cash dividends never change a price in ``as_known``: indicators, stops and targets worked on the unadjusted level.

``check`` compares the list of actions with the prices themselves. A list that contradicts the prices is refused, because a
split that is applied twice, or not at all, looks like a gain or loss of 50% or more.
  * ``build_bars``     1h and 4h bars from 15-minute bars of the regular session, on the same UTC grid as the scanner.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import pandas as pd

from bot.scoring_truth.sessions import SessionCalendar
from research.dataqa.quality import _split_candidates

NY = "America/New_York"
PRICES = ("open", "high", "low", "close")
CLEAR = math.log(1.15)       # a smaller change of scale cannot be told from a normal overnight move
NEAR = math.log(1.25)        # how far the first price after a split may be from the expected one


class ActionsUnusable(ValueError):
    pass


@dataclass(frozen=True)
class Action:
    ex_date: date            # the first day that trades without the right
    factor: float = 1.0      # an earlier price times this = its value on the new scale (4-for-1 split: 0.25)
    cash: float = 0.0        # per share held before ``ex_date``

    def __post_init__(self):
        if not isinstance(self.ex_date, date) or not (math.isfinite(self.factor) and self.factor > 0) or not (math.isfinite(self.cash) and self.cash >= 0):
            raise ActionsUnusable("an action needs a date, a positive factor and a cash amount")
        if (self.factor != 1.0) == (self.cash != 0.0):
            raise ActionsUnusable("an action is either a change of scale or cash")


def parse(actions: Mapping[str, Sequence[Mapping[str, Any]]], symbol: str) -> Tuple[List[Action], List[str]]:
    """Actions of one company from the documented Alpaca form (not yet seen from the real service), and what cannot be used.
    Spin-offs, unit splits, mergers and anything unknown are problems, never silently skipped."""
    out, bad = [], []
    for kind, rows in actions.items():
        for r in rows:
            if symbol not in (r.get("symbol"), r.get("old_symbol"), r.get("source_symbol"), r.get("acquiree_symbol")):
                continue
            try:
                ex = date.fromisoformat(str(r["ex_date"]))
                if kind in ("forward_splits", "reverse_splits"):
                    f = float(r["old_rate"]) / float(r["new_rate"])
                    if (f < 1.0) != (kind == "forward_splits"):
                        raise ValueError
                    out.append(Action(ex, factor=f))
                elif kind == "stock_dividends":
                    out.append(Action(ex, factor=1.0 / (1.0 + float(r["rate"]))))
                elif kind == "cash_dividends":
                    out.append(Action(ex, cash=float(r["rate"])))
                else:
                    bad.append("%s on %s is not supported" % (kind, ex))
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                bad.append("unusable entry in %s" % kind)
    return sorted(out, key=lambda a: (a.ex_date, a.factor, a.cash)), bad


def _dates(df: pd.DataFrame) -> pd.Series:
    return pd.to_datetime(df["ts_utc"], utc=True).dt.tz_convert(NY).dt.date


def _splits(actions: Iterable[Action]) -> List[Action]:
    s = sorted((a for a in actions if a.factor != 1.0), key=lambda a: a.ex_date)
    if len({a.ex_date for a in s}) != len(s):
        raise ActionsUnusable("two changes of scale on one day")
    return s


def as_known(raw: pd.DataFrame, actions: Sequence[Action], as_of: date) -> pd.DataFrame:
    """Bars up to ``as_of`` on that day's price scale. Works for daily and shorter bars."""
    d = _dates(raw)
    out = raw.loc[(d <= as_of).to_numpy()].copy()
    d = d[(d <= as_of).to_numpy()]
    scale = pd.Series(1.0, index=out.index)
    for a in _splits(actions):
        if a.ex_date <= as_of:
            scale[(d < a.ex_date).to_numpy()] *= a.factor
    for c in PRICES:
        out[c] = out[c].astype(float) * scale
    out["volume"] = out["volume"].astype(float) / scale
    return out


def holding_result(daily: pd.DataFrame, actions: Sequence[Action], bought: date, sold: date) -> Dict[str, float]:
    """Gain of an owner from the close of one day to the close of another, as a share of the price paid."""
    close = pd.Series(daily["close"].to_numpy(float), index=_dates(daily).to_numpy())
    if not close.index.is_unique or bought not in close.index or sold not in close.index or not bought < sold:
        raise ValueError("a daily close is needed on both days, the first before the second")
    held = [a for a in actions if bought < a.ex_date <= sold]
    both = {a.ex_date for a in _splits(held)} & {a.ex_date for a in held if a.cash}
    if both:
        raise ActionsUnusable("split and dividend on the same day: it is unclear to which shares the cash belongs")
    shares, cash = 1.0, 0.0
    for a in sorted(held, key=lambda a: a.ex_date):
        cash += shares * a.cash
        shares /= a.factor
    paid = float(close[bought])
    return dict(price=shares * float(close[sold]) / paid - 1.0, dividends=cash / paid, total=(shares * float(close[sold]) + cash) / paid - 1.0)


def check(daily: pd.DataFrame, actions: Sequence[Action]) -> List[str]:
    """Contradictions between raw daily bars and the actions. An empty list means: they fit each other."""
    out: List[str] = []
    df = daily.sort_values("ts_utc").reset_index(drop=True)
    d = _dates(df)
    if not d.is_unique:
        return ["a day appears twice"]
    known = {}
    for a in _splits(actions):
        after, before = df.loc[(d >= a.ex_date).to_numpy()], df.loc[(d < a.ex_date).to_numpy()]
        if not len(after) or not len(before):
            continue                                          # outside the history: nothing to rescale, or nothing to compare with
        known[str(after["ts_utc"].iloc[0])] = a
        if d[after.index[0]] != a.ex_date:
            out.append("no bar on the split day %s" % a.ex_date)
        jump, want = math.log(float(after["open"].iloc[0]) / float(before["close"].iloc[-1])), math.log(a.factor)
        if abs(want) < CLEAR:
            continue
        if abs(jump - want) > NEAR:
            out.append("the prices do not show the split of %s%s" % (a.ex_date, ": are they adjusted already?" if abs(jump) < abs(jump - want) else ""))
    out += ["a jump like a split on %s without an action" % x["ts_utc"][:10] for x in _split_candidates(df) if x["ts_utc"] not in known]
    if any(a.cash and len(df.loc[(d < a.ex_date).to_numpy()]) and a.cash >= float(df.loc[(d < a.ex_date).to_numpy(), "close"].iloc[-1]) for a in actions):
        out.append("a dividend is larger than the price")
    return out


def usable(daily: pd.DataFrame, actions: Sequence[Action], problems: Sequence[str], *, complete: bool) -> Sequence[Action]:
    """The gate before any study: the list must be complete, understood and in agreement with the prices."""
    if not complete:
        raise ActionsUnusable("the list of actions is incomplete")
    found = list(problems) + check(daily, actions)
    if found:
        raise ActionsUnusable("; ".join(found))
    return actions


def build_bars(quarter: pd.DataFrame, hours: int, cal: SessionCalendar, *, now: Optional[pd.Timestamp] = None) -> pd.DataFrame:
    """1h or 4h bars (stamped with their start, on the UTC grid) from 15-minute bars that start inside a regular session.
    ``missing``: 15-minute bars that should be there and are not. With ``now``, a bar that is not finished at that moment is left out."""
    if hours not in (1, 4):
        raise ValueError("1 or 4 hours")
    q = quarter.assign(ts_utc=pd.to_datetime(quarter["ts_utc"], utc=True)).sort_values("ts_utc")
    if not q["ts_utc"].is_unique or (q["ts_utc"].dt.floor("15min") != q["ts_utc"]).any():
        raise ValueError("15-minute bars must start on the quarter hour, each once")
    rule, step, rows = "%dh" % hours, pd.Timedelta(minutes=15), []
    for day, g in q.groupby(q["ts_utc"].dt.tz_convert(NY).dt.date):
        bounds = cal.session_bounds(day)
        if bounds is None:
            continue
        a, z = (pd.Timestamp(x).tz_convert("UTC") for x in bounds)
        want = pd.date_range(a, z, freq="15min", inclusive="left")
        g = g[(g["ts_utc"] >= a) & (g["ts_utc"] < z)]
        for start, b in g.groupby(g["ts_utc"].dt.floor(rule)):
            slots = want[(want >= start) & (want < start + pd.Timedelta(hours=hours))]
            if now is not None and slots[-1] + step > now:
                continue
            rows.append(dict(ts_utc=start, open=float(b["open"].iloc[0]), high=float(b["high"].max()), low=float(b["low"].min()), close=float(b["close"].iloc[-1]),
                             volume=float(b["volume"].sum()), missing=len(slots) - len(b)))
    return pd.DataFrame(rows, columns=["ts_utc", *PRICES, "volume", "missing"])


__all__ = ["Action", "ActionsUnusable", "parse", "as_known", "holding_result", "check", "usable", "build_bars"]

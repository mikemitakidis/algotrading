"""research.portfolio.exposure — is the whole portfolio one single bet? (M23 D03; pure, no network, SHADOW ONLY)

M14 judges each new trade. This looks at everything together: all brokers, all strategies, positions AND open orders.
It answers: how much is at stake, in which sectors, countries and currencies, which positions move as one, what a bad day
would cost, and how long an exit would take. Nothing here can stop or start a trade.

Rules
  * What is not known is UNKNOWN, never zero and never left out silently. An unknown part makes a limit UNKNOWN, unless the
    known part alone already breaks it.
  * An open order counts as if it were filled, in the direction that makes the exposure larger. A sell order never counts as
    protection before it is filled.
  * Only daily closes up to ``as_of`` are used. Prices must be comparable over time (adjusted for splits as known on that day).
  * Past correlations understate a crisis: ``stress_all_against`` therefore assumes that every position loses at once.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

OK, BREACH, UNKNOWN = "OK", "BREACH", "UNKNOWN"


@dataclass(frozen=True)
class Item:
    broker: str
    strategy: str
    symbol: str
    qty: float                          # signed: positive = long or buy
    price: Optional[float]              # in ``currency``
    currency: str = "USD"
    is_order: bool = False


@dataclass(frozen=True)
class Limits:
    """Proposals for the shadow period, as shares of the equity. They are not agreed and limit nothing."""
    gross: float = 1.00
    one_symbol: float = 0.10
    one_sector: float = 0.30
    one_country: float = 1.00
    foreign_currency: float = 0.30
    one_group: float = 0.25             # positions that move together
    beta: float = 1.00
    bad_day: float = 0.03               # average loss on the worst 5% of days
    stress: float = 0.15
    exit_days: float = 1.0


@dataclass(frozen=True)
class Settings:
    window: int = 120                   # daily returns
    min_days: int = 60
    max_age_days: int = 5               # calendar days between the last close and ``as_of``
    together: float = 0.70
    market_fall: float = 0.10
    sigmas: float = 3.0
    volume_share: float = 0.10          # of the average daily volume


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float, np.floating, np.integer)) and not isinstance(x, bool) and math.isfinite(x)


def _returns(closes: pd.DataFrame, symbols: Sequence[str], as_of: date, s: Settings) -> Tuple[pd.DataFrame, List[str]]:
    """Daily returns on common dates, and the symbols without enough usable history."""
    if not closes.index.is_unique or not closes.index.is_monotonic_increasing:
        raise ValueError("closes need one row per day, in order")
    seen = closes.loc[[d <= as_of for d in closes.index]]
    good, bad = [], []
    for x in symbols:
        c = seen[x] if x in seen else pd.Series(dtype=float)
        c = c.iloc[-(s.window + 1):]
        fine = len(c) > s.min_days and c.notna().sum() > s.min_days and (c.dropna() > 0).all() and pd.notna(c.iloc[-1]) and (as_of - c.index[-1]).days <= s.max_age_days
        (good if fine else bad).append(x)
    r = seen[good].iloc[-(s.window + 1):].pct_change(fill_method=None).iloc[1:] if good else pd.DataFrame()
    both = r.dropna()
    if good and len(both) < s.min_days:                     # each has a history, but not on the same days
        return pd.DataFrame(), list(symbols)
    return both, bad


def groups(returns: pd.DataFrame, weight: Mapping[str, float], together: float) -> List[List[str]]:
    """Positions that win and lose together: high correlation in the direction they are held (long and short of twins cancel)."""
    names = [x for x in returns.columns if weight.get(x)]
    if not names:
        return []
    with np.errstate(divide="ignore", invalid="ignore"):
        m = np.atleast_2d(np.corrcoef(returns[names].to_numpy().T)) if len(names) > 1 else np.ones((1, 1))
    root = list(range(len(names)))

    def find(i: int) -> int:
        while root[i] != i:
            i = root[i]
        return i
    for i in range(len(names)):
        for j in range(i):
            c = m[i, j] * np.sign(weight[names[i]]) * np.sign(weight[names[j]])
            if np.isnan(m[i, j]) or c >= together:          # a price that never moves has no correlation: assume the worse
                root[find(i)] = find(j)
    out: Dict[int, List[str]] = {}
    for i, x in enumerate(names):
        out.setdefault(find(i), []).append(x)
    return sorted((sorted(g) for g in out.values()), key=lambda g: (-sum(abs(weight[x]) for x in g), g))


def report(items: Optional[Sequence[Item]], equity: Optional[float], *, as_of: date, closes: pd.DataFrame, meta: Mapping[str, Mapping[str, str]], fx: Mapping[str, float],
           daily_volume: Mapping[str, float], market: str = "SPY", limits: Limits = Limits(), settings: Settings = Settings()) -> Dict[str, Any]:
    if items is None or not _finite(equity) or equity <= 0:
        return dict(status=UNKNOWN, unknown=["the positions or the equity are not known"], checks={})
    unknown: List[str] = []
    value: Dict[str, float] = {}
    buys: Dict[str, float] = {}
    sells: Dict[str, float] = {}
    shares: Dict[str, float] = {}
    parts: Dict[str, Dict[str, float]] = {"broker": {}, "strategy": {}, "currency": {}}
    money: Dict[str, set] = {}
    priceless = set()
    for i in items:
        rate = 1.0 if i.currency == "USD" else fx.get(i.currency)
        if not _finite(i.qty) or not _finite(i.price) or i.price <= 0 or not _finite(rate) or rate <= 0:
            unknown.append("the value of %s at %s" % (i.symbol, i.broker))
            priceless.add(i.symbol)
            continue
        v = i.qty * i.price * rate / equity
        money.setdefault(i.symbol, set()).add(i.currency)
        if i.is_order:
            (buys if v > 0 else sells)[i.symbol] = (buys if v > 0 else sells).get(i.symbol, 0.0) + v
        else:
            value[i.symbol] = value.get(i.symbol, 0.0) + v
            shares[i.symbol] = shares.get(i.symbol, 0.0) + i.qty
        for k, n in (("broker", i.broker), ("strategy", i.strategy), ("currency", i.currency)):
            parts[k][n] = parts[k].get(n, 0.0) + abs(v)
    # Orders are taken as filled where that makes the exposure larger.
    worst = {}
    for x in {*value, *buys, *sells}:
        up, down = value.get(x, 0.0) + buys.get(x, 0.0), value.get(x, 0.0) + sells.get(x, 0.0)
        worst[x] = up if abs(up) >= abs(down) else down
    worst = {x: w for x, w in worst.items() if w}
    for k in ("sector", "country"):
        parts[k] = {}
        for x, w in worst.items():
            n = str((meta.get(x) or {}).get(k) or "").strip() or UNKNOWN
            parts[k][n] = parts[k].get(n, 0.0) + abs(w)
            if n == UNKNOWN:
                unknown.append("the %s of %s" % (k, x))
    gross, net = sum(map(abs, worst.values())), sum(worst.values())
    ret, bad = _returns(closes, sorted({*worst, market}), as_of, settings)
    unknown += ["the price history of %s" % x for x in bad]
    known = [x for x in sorted(worst) if x in ret]
    lost = sum(abs(worst[x]) for x in worst if x not in ret)
    out: Dict[str, Any] = dict(as_of=as_of.isoformat(), gross=gross, net=net, symbols=dict(sorted(worst.items(), key=lambda t: -abs(t[1]))), shares_by=parts, without_history=lost,
                               groups=None, beta=None, volatility=None, bad_day=None, stress_market=None, stress_all_against=None, exit_days={})
    if known:
        w = np.array([worst[x] for x in known])
        r = ret[known].to_numpy()
        day = r @ w
        k = max(1, int(math.ceil(0.05 * len(day))))
        out["groups"] = [dict(symbols=g, share=sum(abs(worst[x]) for x in g)) for g in groups(ret, worst, settings.together)]
        out["volatility"] = float(np.std(day, ddof=1))
        out["bad_day"] = float(max(0.0, -np.sort(day)[:k].mean()))
        out["stress_all_against"] = float(np.abs(w) @ np.std(r, axis=0, ddof=1) * settings.sigmas)
        mv = float(np.var(ret[market], ddof=1)) if market in ret else 0.0
        if mv > 0:
            out["beta"] = float(np.cov(day, ret[market].to_numpy(), ddof=1)[0, 1] / mv)
            out["stress_market"] = float(max(0.0, abs(out["beta"]) * settings.market_fall))
    for x in worst:
        v, q = daily_volume.get(x), shares.get(x, 0.0)
        if q:
            out["exit_days"][x] = abs(q) / (settings.volume_share * v) if _finite(v) and v > 0 else None
            if out["exit_days"][x] is None:
                unknown.append("the trading volume of %s" % x)

    def check(have: Optional[float], limit: float, complete: bool) -> str:
        """The known part alone can prove a breach; only a complete number can prove that a limit is kept."""
        if have is not None and have > limit + 1e-12:
            return BREACH
        return OK if have is not None and complete else UNKNOWN
    all_known, history = not priceless, not priceless and not lost
    empty = not worst

    def largest(k: str, skip: Sequence[str] = ()) -> float:
        return max((v for n, v in parts[k].items() if n not in (UNKNOWN, *skip)), default=0.0)
    unsorted = {k: parts[k].get(UNKNOWN, 0.0) for k in ("sector", "country")}
    foreign = sum(v for n, v in parts["currency"].items() if n != "USD")
    days = [d for d in out["exit_days"].values() if d is not None]
    c = dict(
        gross=check(gross, limits.gross, all_known),
        one_symbol=check(max(map(abs, worst.values()), default=0.0), limits.one_symbol, all_known),
        # An unsorted position could belong to the largest sector: the limit is kept only if that would fit too.
        one_sector=check(largest("sector"), limits.one_sector, all_known and largest("sector") + unsorted["sector"] <= limits.one_sector),
        one_country=check(largest("country"), limits.one_country, all_known and largest("country") + unsorted["country"] <= limits.one_country),
        foreign_currency=check(foreign, limits.foreign_currency, all_known),
        one_group=check(0.0 if empty else out["groups"][0]["share"] if out["groups"] else None, limits.one_group, all_known and (empty or bool(out["groups"]) and out["groups"][0]["share"] + lost <= limits.one_group)),
        beta=check(0.0 if empty else None if out["beta"] is None else abs(out["beta"]), limits.beta, history),
        bad_day=check(0.0 if empty else out["bad_day"], limits.bad_day, history),
        stress=check(0.0 if empty else None if out["stress_all_against"] is None else max(out["stress_all_against"], out["stress_market"] or 0.0), limits.stress, history and (empty or out["stress_market"] is not None)),
        exit_days=check(max(days, default=0.0), limits.exit_days, all_known and None not in out["exit_days"].values()))
    # A hedge can hide risk: beta and bad day of the known part are no proof of a breach if a part is missing, so they become UNKNOWN.
    for k in ("beta", "bad_day"):
        if c[k] == BREACH and not history:
            c[k] = UNKNOWN
    status = BREACH if BREACH in c.values() else UNKNOWN if UNKNOWN in c.values() else OK
    return dict(out, status=status, checks=c, unknown=sorted(set(unknown)), limits=asdict(limits), settings=asdict(settings))


__all__ = ["Item", "Limits", "Settings", "report", "groups", "OK", "BREACH", "UNKNOWN"]

"""research.portfolio.exposure — is the whole portfolio one single bet? (M23 D03; pure, no network, SHADOW ONLY)

M14 judges each new trade. This looks at everything together: all brokers, all strategies, positions AND open orders.
It answers: how much is at stake, in which sectors, countries and currencies, which positions move as one, what a bad day
would cost, and how long an exit would take. Nothing here can stop or start a trade.

Rules
  * What is not known is UNKNOWN, never zero and never left out silently. An unknown part makes a limit UNKNOWN, unless the
    known part alone already breaks it.
  * An open order counts as if it were filled, in the direction that makes the exposure larger. A sell order never counts as
    protection before it is filled.
  * GROSS and NET are two different things. Long at one broker and short at the other is no bet on the price, but it is twice the
    money at stake: margin, borrowing, liquidity, and a broker that can fail. All limits on size use gross, every ``one_...``
    among them. Only the limits on direction (``direction_group``, ``beta``, ``bad_day``) use net.
  * A group is counted twice, for two dangers. SIZE: papers that move together or exactly against each other, in full. A pair
    that is long and short belongs here, because its hedge fails when the relation breaks. DIRECTION: only what wins and loses
    together as it is held, by net. The first is never smaller than the second. Every breakdown adds up to gross.
  * Positions are set against each other only if ``instrument`` proves that they are the same paper (``identity``). Without the
    proof a position counts in full, is never netted, and no limit can be called kept. A ticker is no proof.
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

from research.portfolio.identity import valid

MARKET = "US78462F1030@ARCX"            # the fund SPY
SAME_PRICE = 0.05                       # two brokers may show prices of the same paper that differ by this share
ORDERS = "open orders"
OK, BREACH, UNKNOWN = "OK", "BREACH", "UNKNOWN"


@dataclass(frozen=True)
class Item:
    broker: str
    strategy: str
    symbol: str                         # only a label, never used to compare
    qty: float                          # signed: positive = long or buy
    price: Optional[float]              # in ``currency``
    currency: str = "USD"
    is_order: bool = False
    instrument: Optional[str] = None    # ``ISIN@MIC`` from ``identity``; None = not proven
    opens: bool = False                 # an order that always opens a new position, also against an existing one (eToro)


@dataclass(frozen=True)
class Limits:
    """Proposals for the shadow period, as shares of the equity. They are not agreed and limit nothing."""
    gross: float = 1.00
    one_symbol: float = 0.10
    one_sector: float = 0.30
    one_country: float = 1.00
    foreign_currency: float = 0.30
    one_group: float = 0.30             # gross: papers that move together or against each other, whatever the direction
    direction_group: float = 0.25       # net: positions that win and lose together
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


def groups(returns: pd.DataFrame, weight: Mapping[str, float], together: float, *, directed: bool = True) -> List[List[str]]:
    """``directed``: positions that win and lose together, high correlation in the direction they are held (long and short of twins cancel).
    Otherwise: papers with a strong relation of either sign, whatever is held."""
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
            c = m[i, j] * np.sign(weight[names[i]]) * np.sign(weight[names[j]]) if directed else abs(m[i, j])
            if np.isnan(m[i, j]) or c >= together:          # a price that never moves has no correlation: assume the worse
                root[find(i)] = find(j)
    out: Dict[int, List[str]] = {}
    for i, x in enumerate(names):
        out.setdefault(find(i), []).append(x)
    return sorted((sorted(g) for g in out.values()), key=lambda g: (-sum(abs(weight[x]) for x in g), g))


def report(items: Optional[Sequence[Item]], equity: Optional[float], *, as_of: date, closes: pd.DataFrame, meta: Mapping[str, Mapping[str, str]], fx: Mapping[str, float],
           daily_volume: Mapping[str, float], market: str = MARKET, limits: Limits = Limits(), settings: Settings = Settings()) -> Dict[str, Any]:
    if items is None or not _finite(equity) or equity <= 0:
        return dict(status=UNKNOWN, unknown=["the positions or the equity are not known"], checks={})
    unknown: List[str] = []
    doubt = False                                               # a value or an identity is missing: no limit can be called kept
    held: Dict[Tuple[str, str, str], List[float]] = {}          # broker, instrument, currency: net, gross, buy orders, sell orders, opening orders
    shares: Dict[str, float] = {}
    label: Dict[str, str] = {}
    marks: Dict[str, List[float]] = {}
    parts: Dict[str, Dict[str, float]] = {k: {} for k in ("broker", "strategy", "currency", "sector", "country")}

    def add(k: str, n: str, v: float) -> None:
        if v:
            parts[k][n] = parts[k].get(n, 0.0) + v
    for i in items:
        rate = 1.0 if i.currency == "USD" else fx.get(i.currency)
        if not _finite(i.qty) or not _finite(i.price) or i.price <= 0 or not _finite(rate) or rate <= 0:
            unknown.append("the value of %s at %s" % (i.symbol, i.broker))
            doubt = True
            continue
        x = i.instrument if valid(i.instrument) else "?%s at %s in %s" % (i.symbol, i.broker, i.currency)
        if x[0] == "?":
            unknown.append("the identity of %s at %s" % (i.symbol, i.broker))
            doubt = True
        label.setdefault(x, "%s (%s)" % (i.symbol, x))
        v = i.qty * i.price * rate / equity
        h = held.setdefault((i.broker, x, i.currency), [0.0] * 5)
        if i.is_order:
            h[2 if v > 0 else 3] += v
            h[4] += abs(v) if i.opens else 0.0
        else:
            h[0] += v
            h[1] += abs(v)
            shares[x] = shares.get(x, 0.0) + abs(i.qty)
            marks.setdefault(x, []).append(i.price * rate)
            add("strategy", i.strategy, abs(v))
    for x in sorted({x for _, x, _ in held}):
        if len({c for _, y, c in held if y == x}) > 1:
            unknown.append("the currency of %s" % label[x])
            doubt = True
        if x in marks and max(marks[x]) > min(marks[x]) * (1 + SAME_PRICE):
            unknown.append("the price of %s, the brokers contradict each other" % label[x])
            doubt = True
    size: Dict[str, float] = {}                                 # gross per instrument
    base: Dict[str, List[float]] = {}                           # net, buys, sells per instrument over all brokers
    for (broker, x, currency), (n, g, buys, sells, opening) in held.items():
        # An order works only at its own broker, and is taken as filled where that makes the exposure larger.
        if opening:                                             # never closes anything: it comes on top
            most = g + buys - sells
        else:
            most = g + max(abs(n + buys) - abs(n), abs(n + sells) - abs(n))      # never below 0: one of the two is no order, or adds
        size[x] = size.get(x, 0.0) + most
        add("broker", broker, most)
        add("currency", currency, most)
        add("strategy", ORDERS, most - g)
        t = base.setdefault(x, [0.0, 0.0, 0.0])
        t[0], t[1], t[2] = t[0] + n, t[1] + buys, t[2] + sells
    size = {x: v for x, v in size.items() if v}
    worst = {}                                                  # net direction
    for x, (n, buys, sells) in base.items():
        up, down = n + buys, n + sells
        worst[x] = up if abs(up) >= abs(down) else down
    worst = {x: w for x, w in worst.items() if abs(w) > 1e-12}
    for k in ("sector", "country"):
        for x, v in size.items():
            n = str((meta.get(x) or {}).get(k) or "").strip() or UNKNOWN
            add(k, n, v)
            if n == UNKNOWN and x[0] != "?":
                unknown.append("the %s of %s" % (k, label[x]))
    gross, net = sum(size.values()), sum(worst.values())
    ret, bad = _returns(closes, sorted({*size, market}), as_of, settings)
    unknown += ["the price history of %s" % label.get(x, x) for x in bad if x[0] != "?"]
    known = [x for x in sorted(size) if x in ret]
    lost = sum(v for x, v in size.items() if x not in ret)
    out: Dict[str, Any] = dict(as_of=as_of.isoformat(), gross=gross, net=net, symbols=dict(sorted(worst.items(), key=lambda t: -abs(t[1]))), gross_by_symbol=dict(sorted(size.items(), key=lambda t: -t[1])), names=label, shares_by=parts, without_history=lost,
                               groups=None, clusters=None, beta=None, volatility=None, bad_day=None, stress_market=None, stress_all_against=None, exit_days={})
    if known:
        w = np.array([worst.get(x, 0.0) for x in known])
        r = ret[known].to_numpy()
        day = r @ w
        k = max(1, int(math.ceil(0.05 * len(day))))
        out["groups"] = [dict(symbols=g, share=sum(abs(worst[x]) for x in g), gross=sum(size[x] for x in g)) for g in groups(ret, worst, settings.together)]
        out["clusters"] = [dict(symbols=g, gross=sum(size[x] for x in g)) for g in groups(ret, size, settings.together, directed=False)]
        out["volatility"] = float(np.std(day, ddof=1))
        out["bad_day"] = float(max(0.0, -np.sort(day)[:k].mean()))
        out["stress_all_against"] = float(np.array([size[x] for x in known]) @ np.std(r, axis=0, ddof=1) * settings.sigmas)
        mv = float(np.var(ret[market], ddof=1)) if market in ret else 0.0
        if mv > 0:
            out["beta"] = float(np.cov(day, ret[market].to_numpy(), ddof=1)[0, 1] / mv)
            out["stress_market"] = float(max(0.0, abs(out["beta"]) * settings.market_fall))
    for x in size:
        v, q = daily_volume.get(x), shares.get(x, 0.0)
        if q:
            out["exit_days"][x] = q / (settings.volume_share * v) if _finite(v) and v > 0 else None
            if out["exit_days"][x] is None and x[0] != "?":
                unknown.append("the trading volume of %s" % label[x])

    def check(have: Optional[float], limit: float, complete: bool) -> str:
        """The known part alone can prove a breach; only a complete number can prove that a limit is kept."""
        if have is not None and have > limit + 1e-12:
            return BREACH
        return OK if have is not None and complete else UNKNOWN
    all_known, history = not doubt, not doubt and not lost
    empty = not size
    bet = None if out["groups"] is None else max((g["share"] for g in out["groups"]), default=0.0)
    cluster = out["clusters"][0]["gross"] if out["clusters"] else None

    def largest(k: str, skip: Sequence[str] = ()) -> float:
        return max((v for n, v in parts[k].items() if n not in (UNKNOWN, *skip)), default=0.0)
    unsorted = {k: parts[k].get(UNKNOWN, 0.0) for k in ("sector", "country")}
    foreign = sum(v for n, v in parts["currency"].items() if n != "USD")
    days = [d for d in out["exit_days"].values() if d is not None]
    c = dict(
        gross=check(gross, limits.gross, all_known),
        one_symbol=check(max(size.values(), default=0.0), limits.one_symbol, all_known),
        # An unsorted position could belong to the largest sector: the limit is kept only if that would fit too.
        one_sector=check(largest("sector"), limits.one_sector, all_known and largest("sector") + unsorted["sector"] <= limits.one_sector),
        one_country=check(largest("country"), limits.one_country, all_known and largest("country") + unsorted["country"] <= limits.one_country),
        foreign_currency=check(foreign, limits.foreign_currency, all_known),
        # A paper without history could belong to the largest group.
        one_group=check(0.0 if empty else cluster, limits.one_group, all_known and (empty or cluster is not None and cluster + lost <= limits.one_group)),
        direction_group=check(0.0 if empty else bet, limits.direction_group, all_known and (empty or bet is not None and bet + lost <= limits.direction_group)),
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

"""research.study.prepare — raw daily bars, dated actions and proven membership become the input of the walk-forward driver. (M21 A17/B01/A15; pure, no network)

Until now every part was tested by itself. This joins them, so that the day on which real data arrive is not the day on which the gaps are found.

  1. CUT. Spin-offs, mergers, unit splits and everything else that cannot be converted are not guessed. The history of a company is CUT there: what comes
     before and what comes after are two papers, ``ABC#1`` and ``ABC#2``. An open position ends with the last close before the cut; the second paper has to
     earn its indicators anew. Such days are announced before they happen, so this uses nothing that was not known.
     Refusing the whole company, as before, would take out most large companies that ever spun something off: a selection by later events.
  2. AGREE. In each piece the splits and dividends must agree with the prices (``adjustment.check``), otherwise the piece is refused.
  3. ONE SCALE. Prices are brought to the scale of the last day by splits only. All rules of the templates are ratios, so a later split changes no decision;
     the tests prove it. Costs are calculated with the real price and number of shares of the day, for which the driver gets the same splits.
  4. JUDGE. Each piece passes ``readiness.assess`` or is refused. Who belonged to the index on which day must be proven.
  5. COUNT. What was refused is counted in days on which the company was a member. Above ``max_lost`` the whole study is NOT READY: results from what is
     left over would be results of a selection. Companies that ended, and how, are counted separately: the last loss of a bankruptcy is not in the prices.

Nothing is repaired and nothing is left out silently.
"""
from __future__ import annotations

import inspect
import math
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from bot.scoring_truth.sessions import SessionCalendar
from research.common.hashing import digest
from research.dataqa import adjustment as AD
from research.dataqa import readiness as RD
from research.dataqa import stamps as ST
from research.dataqa.membership import Proven
from research.dataqa.quality import research_view
from research.economics.model import CashDividend, CorporateActions, SplitEvent

CONVERTED = ("forward_splits", "reverse_splits", "stock_dividends", "cash_dividends")
NAMES = ("symbol", "old_symbol", "source_symbol", "acquiree_symbol")         # the side of an event whose own price it changes
MERGERS = ("cash_mergers", "stock_mergers", "stock_and_cash_mergers")
MIN_BARS = 60                                                                # shorter pieces cannot fill the longest indicator


@dataclass(frozen=True)
class Prepared:
    ready: bool
    why: Tuple[str, ...]                          # empty if ready
    bars: Dict[str, pd.DataFrame]                 # paper -> daily bars stamped with their close, one price scale
    member: Dict[str, np.ndarray]                 # paper -> on which bars it may be bought
    actions: Dict[str, CorporateActions]
    report: Dict[str, Any]


def _day(v: Any) -> date:
    return date.fromisoformat(str(v)[:10])


def events(actions: Mapping[str, Sequence[Mapping[str, Any]]], symbol: str) -> List[Tuple[date, str]]:
    """Days on which the paper itself becomes another one. An entry without a usable day makes the whole company unusable."""
    out = []
    for kind, rows in actions.items():
        if kind in CONVERTED or kind == "name_changes":
            continue
        for r in rows:
            if symbol in [r.get(k) for k in NAMES]:
                out.append((_day(r.get("ex_date") or r.get("effective_date") or r.get("process_date")), kind))
    return sorted(out)


def bridge(acts: Sequence[AD.Action], complete: bool) -> CorporateActions:
    """The same events in the form of the cost model: new shares per old share, and cash per real share of that day."""
    return CorporateActions(complete, tuple(SplitEvent(a.ex_date, 1.0 / a.factor) for a in acts if a.factor != 1.0), tuple(CashDividend(a.ex_date, a.cash) for a in acts if a.cash))


def _member_days(periods: pd.DataFrame, symbol: str, days: Sequence[date]) -> int:
    p = periods[periods["symbol"] == symbol]
    return sum(any(a <= d and (z is None or pd.isna(z) or d <= z) for a, z in zip(p["start"], p["end"])) for d in days)


def prepare(raw: Mapping[str, pd.DataFrame], actions: Mapping[str, Sequence[Mapping[str, Any]]], *, actions_until: Optional[date], membership: Optional[Proven], cal: SessionCalendar, start: date, end: date,
            origin: str, provider: str, max_lost: float = 0.02, max_missing: float = 0.02) -> Prepared:
    """``raw``: {ticker: unadjusted daily bars stamped with their start}. ``actions``: the provider's own lists by kind, complete up to ``actions_until``.
    ``start``/``end``: the window of the study. ``max_lost``: share of the member days that may be missing or refused."""
    if origin not in ("real", "synthetic"):
        raise ValueError("origin must be 'synthetic' or 'real'")
    if not start < end or not 0 <= max_lost < 1:
        raise ValueError("the window or the limit is not usable")
    why: List[str] = []
    if not isinstance(membership, Proven):
        raise ValueError("a study needs a proven membership")
    proof = RD.membership_proof(membership, start, end)
    if not proof["complete"]:
        why.append("membership: %s" % proof["why"])
    complete = actions_until is not None and actions_until >= end
    if not complete:
        why.append("the list of actions does not reach the end of the window")
    periods = membership.periods
    sessions = [d for d in (start + timedelta(k) for k in range((end - start).days + 1)) if cal.session_bounds(d) is not None]
    wanted = sorted({s for s, a, z in zip(periods["symbol"], periods["start"], periods["end"]) if a <= end and (z is None or pd.isna(z) or z >= start)})
    bars: Dict[str, pd.DataFrame] = {}
    member: Dict[str, np.ndarray] = {}
    acts_out: Dict[str, CorporateActions] = {}
    refused: List[Dict[str, Any]] = []
    cuts: List[Dict[str, str]] = []
    ended: Dict[str, str] = {}
    whole: Dict[str, pd.DataFrame] = {}
    total = kept = 0

    def no(name: str, reason: str) -> None:
        refused.append(dict(paper=name, reason=reason))

    for sym in wanted:
        total += _member_days(periods, sym, sessions)
        df = raw.get(sym)
        if df is None or not len(df):
            no(sym, "no prices")
            continue
        df = df.assign(ts_utc=pd.to_datetime(df["ts_utc"], utc=True)).sort_values("ts_utc").reset_index(drop=True)
        d = AD._dates(df)
        df, d = df[((d >= start) & (d <= end)).to_numpy()].reset_index(drop=True), d[((d >= start) & (d <= end)).to_numpy()].reset_index(drop=True)
        try:
            parsed, bad = AD.parse({k: v for k, v in actions.items() if k in CONVERTED}, sym)
            breaks = events(actions, sym)
        except (KeyError, TypeError, ValueError) as e:
            no(sym, "an action without a usable day (%s)" % type(e).__name__)
            continue
        if bad:
            no(sym, "; ".join(bad))
            continue
        if not len(df):
            no(sym, "no prices inside the window")
            continue
        if d.iloc[-1] < sessions[-1]:
            how = [k for when, k in breaks if k in MERGERS and abs((when - d.iloc[-1]).days) <= 10]
            ended[sym] = how[0] if how else "unknown"
        inner = [(when, k) for when, k in breaks if d.iloc[0] < when <= d.iloc[-1]]
        edges = [d.iloc[0]] + sorted({when for when, _ in inner}) + [end + timedelta(1)]
        cuts += [dict(symbol=sym, day=str(when), kind=k) for when, k in inner]
        pieces = []
        for n, (a, z) in enumerate(zip(edges, edges[1:]), 1):
            name = sym if len(edges) == 2 else "%s#%d" % (sym, n)
            inside = ((d >= a) & (d < z)).to_numpy()
            part = df[inside].reset_index(drop=True)
            if a in {when for when, k in inner if k in MERGERS}:
                no(name, "prices after the company was taken over: whose are they?")
                continue
            if len(part) < MIN_BARS:
                no(name, "only %d days" % len(part))
                continue
            own = [x for x in parsed if d[inside].iloc[0] < x.ex_date <= d[inside].iloc[-1]]
            try:
                AD.usable(part, own, [], complete=complete)
            except AD.ActionsUnusable as e:
                no(name, str(e))
                continue
            if {x.ex_date for x in own if x.factor != 1.0} & {x.ex_date for x in own if x.cash}:
                no(name, "split and dividend on the same day")
                continue
            clean, _ = research_view(part)
            if len(clean) != len(part):
                no(name, "impossible prices on %d days" % (len(part) - len(clean)))
                continue
            first, final = d[inside].iloc[0], d[inside].iloc[-1]
            r = RD.assess({name: {"1D": part}}, cal, origin=origin, provider=provider, declared_convention={"1D": ST.START}, declared_basis="raw", actions_by_symbol={name: bridge(own, complete)},
                          window_start=first, window_end=final, run_parity=False, max_missing=max_missing)
            v = r["symbols"][name]["1D"]
            if v["verdict"] != RD.PASS:
                no(name, "; ".join("%s: %s" % (c["name"], ", ".join(c["reasons"]) or c["verdict"]) for c in v["checks"] if c["verdict"] != RD.PASS))
                continue
            one, _ = ST.to_close_stamped(AD.as_known(part, own, final), "1D", cal, ST.START)
            bars[name], acts_out[name] = one, bridge(own, complete)
            m = RD.membership_arrays(periods[periods["symbol"] == sym], {sym: one})[sym]
            member[name] = m
            kept += int(m.sum())
            pieces.append(one)
        if pieces:
            whole[sym] = pd.concat(pieces, ignore_index=True)
    lost = 1.0 - kept / total if total else 1.0
    if lost > max_lost:
        why.append("%.1f%% of the member days are missing or refused, %.1f%% are allowed" % (100 * lost, 100 * max_lost))
    panel = RD.survivorship_check(membership, whole, window_start=start, window_end=end)
    strict = [x for x in panel.reasons if not x.endswith("members_have_no_bars_(delisted_data_missing?)")]        # these are counted in ``lost`` above
    if panel.verdict != RD.PASS and strict and proof["complete"]:
        why.append("survivorship: %s" % ", ".join(strict))
    if not bars:
        why.append("nothing is left")
    report = dict(origin=origin, provider=provider, window=[str(start), str(end)], companies=len(wanted), papers=len(bars), member_days=total, kept_days=kept, lost=lost, max_lost=max_lost, refused=refused, cuts=cuts,
                  ended={k: ended[k] for k in sorted(ended)}, ended_unknown=sum(v == "unknown" for v in ended.values()), proof=proof, survivorship=dict(verdict=panel.verdict, reasons=list(panel.reasons), bias=_num(panel.detail.get("survivorship_bias_estimate"))),
                  ready=not why, why=list(why))
    report["digest"] = digest(dict(report=report, data={k: _data(bars[k], member[k]) for k in sorted(bars)}, actions={k: [acts_out[k].complete, [[str(x.ex_date), repr(x.ratio)] for x in acts_out[k].splits], [[str(x.ex_date), repr(x.amount)] for x in acts_out[k].dividends]] for k in sorted(bars)}))
    return Prepared(not why, tuple(why), bars, member, acts_out, report)


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else None


def _data(b: pd.DataFrame, m: np.ndarray) -> str:
    return digest([[str(t) for t in b["ts_utc"]], [[repr(float(x)) for x in b[c]] for c in ("open", "high", "low", "close", "volume")], [bool(x) for x in m]])


def study(p: Prepared, cfg: Any, *, ledger: Any, data_seed: int, name: str) -> Dict[str, Any]:
    """The walk-forward run. Refuses anything that is not ready; the digest of the data is in the ledger before the first result exists."""
    from research.optimiser import walkforward as W
    if not p.ready:
        raise ValueError("not ready: " + "; ".join(p.why))
    missing = sorted(set(p.bars) - set(p.actions))
    if missing:                                       # the driver would take a missing list for "no actions, proven"
        raise ValueError("no list of actions for %s" % ", ".join(missing))
    if p.report["origin"] == "real" and "full_membership" not in inspect.signature(W.run_template).parameters:
        raise ValueError("this driver forgets the membership in its last test (FS-2): not for real data")
    if ledger.entries("data_access", name):
        raise ValueError("this study has been run already")
    W.require_close_stamped(p.bars)
    ledger.append("data_access", dict(what="first study", report_digest=p.report["digest"], config=W._cfg_dict(cfg), origin=p.report["origin"]), ref_id=name)
    return dict(W.run(p.bars, cfg, ledger=ledger, data_seed=data_seed, origin=p.report["origin"], membership=p.member, actions=p.actions, holdout_name=name), input=p.report)

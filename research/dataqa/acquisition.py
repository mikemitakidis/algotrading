"""research.dataqa.acquisition — is a downloaded history good enough? (M21 B01/B02/E05; pure, no network)

The other ``dataqa`` modules judge bars that are there. These checks judge what a provider LEAVES OUT or mixes up:
  * ``delisted_coverage``  companies that disappeared: is their history there, up to their last trading day?
  * ``identity_segments``  one ticker used by two companies (a long silence, then trading again).
  * ``rename_continuity``  a renamed company: one unbroken history across the change.
  * ``compare_downloads``  the same request twice: identical, extended, or silently changed?
  * ``provider_verdict``   the written rule for keeping a free provider or recommending a paid one.
Expected dates must come from a source OTHER than the provider being judged.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd

from bot.scoring_truth.sessions import SessionCalendar

NY = "America/New_York"
END_TOLERANCE = 2            # sessions: sources date a last trading day differently by a day or two
SILENCE = 20                 # sessions without one daily bar that separate two possible companies
# Fixed before any data was seen (29 Dec 2026). Changing them after the pilot needs a recorded reason.
MIN_DELISTED = 0.95          # share of disappeared companies with a complete history
MIN_CONTROLS = 0.99          # the same for companies that still trade
MIN_SAMPLE = 40              # disappeared companies needed for a verdict


def _days(df: Optional[pd.DataFrame]) -> List[date]:
    if df is None or not len(df):
        return []
    return sorted(set(pd.to_datetime(df["ts_utc"], utc=True).dt.tz_convert(NY).dt.date))


def _sessions(cal: SessionCalendar, a: date, b: date) -> int:
    """Sessions after ``a`` up to and including ``b`` (negative if b is earlier)."""
    if b < a:
        return -_sessions(cal, b, a)
    return sum(cal.is_session(d.date()) for d in pd.date_range(a, b) if d.date() > a)


@dataclass(frozen=True)
class Expected:
    symbol: str
    first: date              # first day wanted that the company really traded
    last: date               # its last trading day (or the end of the period)


def classify(e: Expected, daily: Optional[pd.DataFrame], cal: SessionCalendar) -> str:
    """missing | late_start | cut_short | gaps | continues (another company under the ticker?) | complete"""
    days = _days(daily)
    inside = [d for d in days if e.first <= d <= e.last]
    if not inside:
        return "missing"
    if _sessions(cal, e.last, days[-1]) > END_TOLERANCE:
        return "continues"
    if _sessions(cal, inside[-1], e.last) > END_TOLERANCE:
        return "cut_short"
    if _sessions(cal, e.first, inside[0]) > END_TOLERANCE:
        return "late_start"
    want = _sessions(cal, inside[0], inside[-1]) + 1
    return "complete" if len(inside) >= 0.98 * want else "gaps"


def delisted_coverage(expected: Sequence[Expected], daily: Mapping[str, pd.DataFrame], cal: SessionCalendar) -> Dict[str, Any]:
    per = {(e.symbol, e.last.isoformat()): classify(e, daily.get(e.symbol), cal) for e in expected}
    if len(per) != len(expected):
        raise ValueError("an expected company is listed twice")
    counts = pd.Series(list(per.values()), dtype=object).value_counts().to_dict()
    return dict(companies=len(per), complete=int(counts.get("complete", 0)), counts={str(k): int(v) for k, v in counts.items()},
                share=(counts.get("complete", 0) / len(per)) if per else None, per_company={"%s@%s" % k: v for k, v in per.items()})


def identity_segments(daily: pd.DataFrame, cal: SessionCalendar, *, silence: int = SILENCE) -> List[Tuple[date, date]]:
    """Unbroken trading periods. More than one means that the ticker may belong to two companies: never join them."""
    out: List[Tuple[date, date]] = []
    for d in _days(daily):
        if out and _sessions(cal, out[-1][1], d) <= silence:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def rename_continuity(before: pd.DataFrame, after: pd.DataFrame, changed: date, cal: SessionCalendar) -> List[str]:
    """Problems at a ticker change; the old ticker's bars must end where the new one's begin."""
    a, b, out = _days(before), _days(after), []
    a, b = [d for d in a if d < changed], [d for d in b if d >= changed]
    if not a or not b:
        return ["no bars %s the change" % ("before" if not a else "after")]
    if _sessions(cal, a[-1], b[0]) != 1:
        out.append("%d session(s) missing at the change" % (_sessions(cal, a[-1], b[0]) - 1))
    if len(identity_segments(pd.concat([before, after]), cal)) > 1:
        out.append("a long silence inside the history")
    return out


def compare_downloads(old: pd.DataFrame, new: pd.DataFrame) -> Dict[str, int]:
    """The same request on two days. ``changed`` or ``removed`` above zero: the provider rewrites history, so a study
    must name its snapshot hash; it cannot be repeated by downloading again."""
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in old and c in new]
    o, n = old.set_index("ts_utc")[cols], new.set_index("ts_utc")[cols]
    if not o.index.is_unique or not n.index.is_unique:
        raise ValueError("repeated timestamps")
    both = o.index.intersection(n.index)
    return dict(same=int((o.loc[both] == n.loc[both]).all(axis=1).sum()), changed=int((o.loc[both] != n.loc[both]).any(axis=1).sum()),
                removed=len(o.index.difference(n.index)), added=len(n.index.difference(o.index)))


def provider_verdict(delisted: Mapping[str, Any], controls: Mapping[str, Any], *, rewritten_bars: int) -> Dict[str, Any]:
    """The rule agreed before the pilot. KEEP only if every condition holds; a small sample decides nothing."""
    reasons = []
    if delisted["companies"] < MIN_SAMPLE:
        return dict(verdict="INSUFFICIENT_SAMPLE", reasons=["%d disappeared companies, %d needed" % (delisted["companies"], MIN_SAMPLE)])
    if delisted["share"] < MIN_DELISTED:
        reasons.append("complete history for %.0f%% of disappeared companies (%.0f%% needed)" % (100 * delisted["share"], 100 * MIN_DELISTED))
    if not controls["companies"] or controls["share"] < MIN_CONTROLS:
        reasons.append("complete history for too few companies that still trade")
    out = dict(verdict="RECOMMEND_PAID" if reasons else "KEEP", reasons=reasons, notes=[])
    if rewritten_bars:
        out["notes"].append("the provider changed %d stored bar(s): results must name the snapshot hash" % rewritten_bars)
    return out


__all__ = ["Expected", "classify", "delisted_coverage", "identity_segments", "rename_continuity", "compare_downloads", "provider_verdict",
           "MIN_DELISTED", "MIN_CONTROLS", "MIN_SAMPLE"]

"""research.dataqa.membership — who was in the index on which day? (M21 B02/E05; pure, no network)

Testing only today's members makes a strategy look better than it was: the losers have already left. This rebuilds the
membership of every past day from today's list and the published changes, going backwards.

Rules
  * A change is effective before the open of its day: a new member counts from that day, a removed one up to the day before.
  * Every change needs a source. A change that contradicts the list (adding a member twice, removing a stranger) is an error
    in the data and stops everything; it is never repaired by a guess.
  * Agreement on some days proves nothing about the days between them: a company that came and went in between is missed by
    every list. ``usable`` therefore demands a SECOND, independent source of the changes that names exactly the same ones, and
    independent lists of earlier days as well. Without the second source it says how long an unseen visit can have been, and
    refuses unless the caller accepts exactly that. Then the result is marked "not complete".
  * Only ``usable`` can make a ``Proven``. The readiness report accepts nothing else as proof, and notices if the table was
    changed afterwards.
  * What both sources forgot stays unseen, unless a list lies on one of its days. That the sources are independent is a
    statement of the caller; the code can only refuse equal names.
  * What lies before the first known change is marked: the start of such a membership is unknown, not "the first day".
  * A new ticker of the same company is a rename, not an exit and an entry. A ticker used again later is another company.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import pandas as pd

COLUMNS = ["symbol", "start", "end", "start_known", "company"]


class MembershipError(ValueError):
    pass


@dataclass(frozen=True)
class Change:
    day: date
    source: str
    added: Optional[str] = None
    removed: Optional[str] = None
    rename: bool = False                 # the same company under a new ticker: ``removed`` becomes ``added``

    def __post_init__(self):
        if not isinstance(self.day, date) or not str(self.source).strip():
            raise MembershipError("a change needs a day and a source")
        if not (self.added or self.removed) or self.added == self.removed or (self.rename and not (self.added and self.removed)):
            raise MembershipError("the change of %s is not clear" % self.day)


def rebuild(members: Collection[str], as_of: date, changes: Sequence[Change], start: date) -> pd.DataFrame:
    """Membership periods between ``start`` and ``as_of`` (both days included; ``end`` empty = still a member on ``as_of``)."""
    if not start < as_of or not members or len(set(members)) != len(members):
        raise MembershipError("a start before the list's day and a list without repeats are needed")
    if len({(c.day, c.added, c.removed) for c in changes}) != len(changes):
        raise MembershipError("a change is listed twice")
    if any(c.day > as_of for c in changes):
        raise MembershipError("a change after the day of the list")
    now: Dict[str, Dict[str, Any]] = {s: dict(symbol=s, end=None, company=s) for s in members}
    done: List[Dict[str, Any]] = []
    by_day: Dict[date, List[Change]] = {}
    for c in changes:
        if c.day > start:                                       # a change on the first day itself belongs to its list already
            by_day.setdefault(c.day, []).append(c)
    for day in sorted(by_day, reverse=True):
        names = [x for c in by_day[day] for x in (c.added, c.removed) if x]
        if len(set(names)) != len(names):
            raise MembershipError("%s: one ticker in two changes on the same day" % day)
        for c in by_day[day]:                                   # undo the additions first, then bring back the removed
            if c.added:
                m = now.pop(c.added, None)
                if m is None:
                    raise MembershipError("%s: %s was added, but is no member afterwards" % (day, c.added))
                done.append(dict(m, start=day, start_known=True))
        for c in by_day[day]:
            if c.removed:
                if c.removed in now:
                    raise MembershipError("%s: %s was removed, but is a member afterwards" % (day, c.removed))
                company = done[[d["symbol"] == c.added and d["start"] == day for d in done].index(True)]["company"] if c.rename else "%s@%s" % (c.removed, day)
                now[c.removed] = dict(symbol=c.removed, end=day - timedelta(1), company=company)
    done += [dict(m, start=start, start_known=False) for m in now.values()]
    return pd.DataFrame(done, columns=COLUMNS).sort_values(["symbol", "start"]).reset_index(drop=True)


def members_on(periods: pd.DataFrame, day: date) -> Set[str]:
    return {r.symbol for r in periods.itertuples() if r.start <= day and (r.end is None or pd.isna(r.end) or day <= r.end)}


def compare(periods: pd.DataFrame, day: date, published: Collection[str]) -> Dict[str, List[str]]:
    have, want = members_on(periods, day), set(published)
    return dict(missing=sorted(want - have), extra=sorted(have - want))


@dataclass(frozen=True)
class Feed:
    """The changes from one origin, and the period for which this origin claims to name EVERY change."""
    origin: str
    first: date
    last: date
    changes: Tuple[Change, ...]

    def __post_init__(self):
        if not str(self.origin or "").strip() or not self.first <= self.last:
            raise MembershipError("a source of changes needs a name and a period")
        if any(not self.first <= c.day <= self.last for c in self.changes):
            raise MembershipError("%s names a change outside the period it covers" % self.origin)


class _Seal:
    """Made by ``usable`` alone, for exactly one content."""

    def __init__(self, *content: Any):
        self.digest = _digest(*content)


def _digest(periods: pd.DataFrame, *rest: Any) -> str:
    rows = [tuple("" if v is None or v is pd.NaT or v != v else str(v) for v in r) for r in periods[COLUMNS].itertuples(index=False)]
    return hashlib.sha256(repr((rows, rest)).encode()).hexdigest()


@dataclass(frozen=True)
class Proven:
    periods: pd.DataFrame
    start: date
    as_of: date
    complete: bool                       # two independent sources name the same changes over the whole period
    blind_days: int                      # so many calendar days can a visit, or an absence, have lasted without being seen
    origins: Tuple[str, ...]
    seal: Optional[_Seal] = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if not self.unchanged():
            raise MembershipError("a proof is made by ``usable``, not by hand")

    def unchanged(self) -> bool:
        return isinstance(self.seal, _Seal) and self.seal.digest == _digest(self.periods, self.start, self.as_of, self.complete, self.blind_days, self.origins)


def events(changes: Sequence[Change], after: date, until: date) -> Set[Tuple[date, str, str]]:
    """The changes in a form that does not depend on how a source pairs entries and exits. A rename stays a rename."""
    out: List[Tuple[date, str, str]] = []
    for c in changes:
        if after < c.day <= until:
            out += [(c.day, "renamed", "%s to %s" % (c.removed, c.added))] if c.rename else [(c.day, k, x) for k, x in (("added", c.added), ("removed", c.removed)) if x]
    if len(set(out)) != len(out):
        raise MembershipError("a change is listed twice")
    return set(out)


def _blind_days(start: date, as_of: date, lists: Sequence[date]) -> int:
    days = [start - timedelta(1), *sorted(lists), as_of]        # nothing is known before ``start``, so its first day is unseen too
    return max((b - a).days - 1 for a, b in zip(days, days[1:]))


def usable(members: Collection[str], as_of: date, feed: Feed, *, lists: Mapping[date, Collection[str]], lists_origin: str, size: range, start: date,
           second: Optional[Feed] = None, accept_blind_days: int = 0) -> Proven:
    """The gate before a study. ``lists``: published lists of earlier days; ``size``: how many members the index can have."""
    names = [str(x or "").strip().casefold() for x in (feed.origin, lists_origin, *([second.origin] if second else []))]
    if not all(names) or names[0] in names[1:]:
        raise MembershipError("the lists and the second source must come from another origin than the changes")
    for f in (feed, *([second] if second else [])):
        if f.first > start + timedelta(1) or f.last < as_of:
            raise MembershipError("%s does not cover the whole period from %s to %s" % (f.origin, start, as_of))
    periods = rebuild(members, as_of, feed.changes, start)
    earlier = [d for d in lists if start <= d < as_of]
    if not earlier:
        raise MembershipError("no independent list of an earlier day: the past is not proven")
    for d in sorted(earlier):
        c = compare(periods, d, lists[d])
        if c["missing"] or c["extra"]:
            raise MembershipError("%s differs from the published list: missing %s, extra %s" % (d, ", ".join(c["missing"][:5]) or "none", ", ".join(c["extra"][:5]) or "none"))
    days = {start, as_of} | {d for d in periods["start"]} | {d + timedelta(1) for d in periods["end"] if d is not None and not pd.isna(d)}
    for d in sorted(x for x in days if start <= x <= as_of):
        n = len(members_on(periods, d))
        if n not in size:
            raise MembershipError("%d members on %s cannot be right" % (n, d))
    if second is not None:
        one, two = events(feed.changes, start, as_of), events(second.changes, start, as_of)
        if one != two:
            raise MembershipError("the two sources of changes differ: " + "; ".join("%s %s %s only in %s" % (*e, f.origin) for e, f in sorted([(e, feed) for e in one - two] + [(e, second) for e in two - one], key=lambda t: t[0])[:5]))
        content = (periods, start, as_of, True, 0, (feed.origin, second.origin, lists_origin))
        return Proven(*content, _Seal(*content))
    blind = _blind_days(start, as_of, earlier)
    if blind > accept_blind_days:
        raise MembershipError("only one source of changes: a visit of up to %d days between two lists would not be seen" % blind)
    content = (periods, start, as_of, False, blind, (feed.origin, lists_origin))
    return Proven(*content, _Seal(*content))


__all__ = ["Change", "Feed", "Proven", "MembershipError", "rebuild", "members_on", "compare", "events", "usable"]

"""research.dataqa.membership — who was in the index on which day? (M21 B02/E05; pure, no network)

Testing only today's members makes a strategy look better than it was: the losers have already left. This rebuilds the
membership of every past day from today's list and the published changes, going backwards.

Rules
  * A change is effective before the open of its day: a new member counts from that day, a removed one up to the day before.
  * Every change needs a source. A change that contradicts the list (adding a member twice, removing a stranger) is an error
    in the data and stops everything; it is never repaired by a guess.
  * One published list proves nothing about the past. ``usable`` needs an independent list of an EARLIER day that agrees.
  * What lies before the first known change is marked: the start of such a membership is unknown, not "the first day".
  * A new ticker of the same company is a rename, not an exit and an entry. A ticker used again later is another company.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Collection, Dict, List, Mapping, Optional, Sequence, Set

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


def usable(periods: pd.DataFrame, as_of: date, lists: Mapping[date, Collection[str]], *, size: range, start: date) -> pd.DataFrame:
    """The gate before a study. ``lists``: published lists from a source other than the changes; ``size``: how many members the index can have."""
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
    return periods


__all__ = ["Change", "MembershipError", "rebuild", "members_on", "compare", "usable"]

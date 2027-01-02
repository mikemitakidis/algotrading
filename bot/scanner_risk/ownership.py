"""bot/scanner_risk/ownership.py — M22 C04, part 1: whose shares are these, and is every one of ours protected? NOT CONNECTED. Pure, no broker, no clock.

The real account is used by people too. Somebody buys by hand, closes one of our trades in the app, cancels a stop. A program that takes the account's
number of shares for its own then sells what is not its own, or leaves its own shares without a stop. This module keeps the two apart.

ONE EQUATION decides for each contract (number, not ticker):      shares at the last settled statement + every execution since = shares now
If it holds, each execution is attributed: to one of our orders by reference AND permanent id, otherwise to other people. If it does not hold, something is
missing, and NOBODY'S share is stated: UNKNOWN. It is never explained by a guess ("probably by hand").

FINDINGS, the most urgent first. Each has one proposed step for a person. Nothing is sent from here, and a step is proposed only if the contract is known:
  would_open_short    working sells together are more than the shares there are: if all are filled, the account is short
  unprotected         shares of ours without a working stop for all of them
  orphan_exit         an exit of ours still works although none of our shares are left: cancel it, it can only open a position
  not_whole           an entry of ours ended after a part was bought
  closed_by_others    our shares were sold by an order that is not ours: our exits must go
  foreign_order       an order of somebody else works in a contract in which we hold shares: our own numbers can change at any moment
  fee_missing         an execution of ours has no commission yet: its result is not final, and never counts as free
Anything that cannot be attributed with certainty (a reference without the permanent id we know, or the reverse) makes the contract UNKNOWN. That is also how
an order that was sent twice shows itself: our reference under an id that we do not know.
NEVER proposed: to sell shares of other people, to send an order again, to enlarge anything.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

KNOWN, UNKNOWN = "KNOWN", "UNKNOWN"
STOPS = ("STP", "STP LMT")
WORKING = ("PreSubmitted", "Submitted")
STEPS = {"would_open_short": "cancel our exits that are too many, now; then look again",
         "unprotected": "decide now: set a stop for these shares by hand, or sell them",
         "orphan_exit": "cancel this exit: there is nothing left for it to sell",
         "not_whole": "check that the exits fit the part that was bought",
         "closed_by_others": "cancel our remaining exits in this contract",
         "foreign_order": "finish the manual order or our trade first; no new automatic trade in this contract",
         "fee_missing": "wait for the broker's commission report; the result is not final"}
ORDER = tuple(STEPS)


class Contradiction(ValueError):
    """The input cannot be what a broker reported. The message is one of this file's own texts."""


@dataclass(frozen=True)
class Ours:
    """One order that our program was allowed to send, with the permanent ids it got. ``stop``/``target``/``entry``: id or None if never learned."""
    ref: str
    contract: int
    direction: str                       # long | short
    qty: int
    entry: Optional[int]
    stop: Optional[int]
    target: Optional[int]

    def ids(self) -> FrozenSet[int]:
        return frozenset(x for x in (self.entry, self.stop, self.target) if x is not None)


@dataclass(frozen=True)
class Execution:
    exec_id: str
    contract: int
    side: str                            # BUY | SELL
    qty: float
    perm_id: Optional[int]
    ref: str                             # "" = none
    fee: Optional[float]                 # None = not reported yet


@dataclass(frozen=True)
class Working:
    perm_id: Optional[int]
    contract: int
    side: str
    kind: str                            # LMT, STP, ...
    remaining: float                     # what can still be filled
    status: str
    ref: str
    group: str = ""                      # exits that cancel each other carry the same name


@dataclass(frozen=True)
class Contract:
    state: str
    why: str
    total: Optional[float]
    ours: Optional[float]
    others: Optional[float]
    findings: Tuple[Tuple[str, str], ...]    # (finding, reference or "")


def _whole(v: Any, *, zero: bool = True) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and (v > 0 or zero and v == 0)


def _sign(side: str) -> int:
    return 1 if side == "BUY" else -1


def _check(ours: Sequence[Ours], executions: Sequence[Execution], working: Sequence[Working], before: Mapping[int, Mapping[str, float]], now: Mapping[int, float]) -> None:
    if len({o.ref for o in ours}) != len(ours) or any(not o.ref or o.direction not in ("long", "short") or not _whole(o.qty, zero=False) for o in ours):
        raise Contradiction("our own list is not usable")
    ids = [i for o in ours for i in o.ids()]
    if len(ids) != len(set(ids)) or any(len(o.ids()) != sum(x is not None for x in (o.entry, o.stop, o.target)) for o in ours):
        raise Contradiction("one permanent id stands for two of our orders")
    if any(not e.exec_id or e.side not in ("BUY", "SELL") or not _whole(e.qty, zero=False) or e.fee is not None and not (isinstance(e.fee, (int, float)) and math.isfinite(e.fee)) for e in executions):
        raise Contradiction("an execution is not usable")
    if len({e.exec_id for e in executions}) != len(executions):
        raise Contradiction("an execution is listed twice")
    if any(w.side not in ("BUY", "SELL") or not _whole(w.remaining) for w in working):
        raise Contradiction("a working order is not usable")
    if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) for v in now.values()) or any(set(b) != {"ours", "others"} or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in b.values()) for b in before.values()):
        raise Contradiction("a number of shares is not usable")


def _owner(x: Any, by_ref: Mapping[str, Ours], by_id: Mapping[int, Ours]) -> Tuple[Optional[Ours], bool]:
    """(our order, certain). Reference and permanent id must say the same. An id that we never learned is no contradiction, but no certainty either."""
    a, b = by_ref.get(x.ref) if x.ref else None, by_id.get(x.perm_id) if x.perm_id is not None else None
    if a is None and b is None:
        return None, True
    if a is not None and b is a:
        return a, a.contract == x.contract
    return (a or b), False


def look(ours: Sequence[Ours], *, before: Mapping[int, Mapping[str, float]], executions: Sequence[Execution], executions_complete: bool, working: Sequence[Working], working_complete: bool,
         now: Mapping[int, float], positions_complete: bool) -> Dict[int, Contract]:
    """``before``: {contract: {"ours": n, "others": n}} of the last settled statement. ``executions``: all since then. ``now``: shares per contract; a contract that is missing has none.
    ``*_complete``: the reader proved that it saw everything of this kind."""
    _check(ours, executions, working, before, now)
    by_ref, by_id = {o.ref: o for o in ours}, {i: o for o in ours for i in o.ids()}
    out: Dict[int, Contract] = {}
    for c in sorted({o.contract for o in ours} | {e.contract for e in executions} | {w.contract for w in working} | set(before) | set(now)):
        out[c] = _one(c, [o for o in ours if o.contract == c], by_ref, by_id, before.get(c, dict(ours=0.0, others=0.0)), [e for e in executions if e.contract == c], [w for w in working if w.contract == c], float(now.get(c, 0.0)),
                      "" if executions_complete and working_complete and positions_complete else "the broker's answer is not complete")
    return out


def _one(c: int, mine: List[Ours], by_ref: Mapping[str, Ours], by_id: Mapping[int, Ours], before: Mapping[str, float], ex: List[Execution], wk: List[Working], total: float, gap: str) -> Contract:
    no = lambda why: Contract(UNKNOWN, why, None, None, None, ())                                                      # noqa: E731
    if gap:
        return no(gap)
    if abs(before["ours"] + before["others"] + sum(_sign(e.side) * e.qty for e in ex) - total) > 1e-9:
        return no("the executions do not explain the shares")
    owned, have, found = [], {o.ref: 0.0 for o in mine}, []
    bought = {o.ref: 0.0 for o in mine}
    share, others = float(before["ours"]), float(before["others"])
    for e in ex:
        o, sure = _owner(e, by_ref, by_id)
        if not sure:
            return no("an execution cannot be attributed with certainty")
        if o is None:
            others += _sign(e.side) * e.qty
            continue
        share += _sign(e.side) * e.qty
        have[o.ref] += _sign(e.side) * e.qty
        if e.perm_id == o.entry:
            bought[o.ref] += e.qty
        if e.fee is None:
            found.append(("fee_missing", o.ref))
    for w in wk:
        o, sure = _owner(w, by_ref, by_id)
        if not sure:
            return no("a working order carries our reference or our id, but not both: sent twice, or changed by somebody?")
        owned.append((w, o))
    # Somebody else sold what was ours: the others are then below zero although they never sold short themselves.
    taken = 0.0
    if share > 0 > others:
        taken = min(share, -others)
    elif share < 0 < others:
        taken = -min(-share, others)
    if taken:
        share, others = share - taken, others + taken
        found.append(("closed_by_others", ""))
    alive = [(w, o) for w, o in owned if w.remaining > 0]
    exits = [(w, o) for w, o in alive if o is not None and w.perm_id != o.entry]
    out_side = "SELL" if share > 0 or share == 0 and any(o.direction == "long" for o in mine) else "BUY"
    if share == 0:
        waiting = {o.ref for w, o in alive if o is not None and w.perm_id == o.entry}          # until the purchase the broker holds its exits back
        found += [("orphan_exit", o.ref) for w, o in exits if o.ref not in waiting]
    else:
        held = abs(share)
        stops = sum(w.remaining for w, o in exits if w.kind in STOPS and w.status in WORKING and w.side == out_side)
        if stops < held - 1e-9:
            found.append(("unprotected", ""))
        if any(o is None for _, o in alive):
            found.append(("foreign_order", ""))
    # Exits of one group cancel each other, so only the largest of a group counts. Without a group each counts by itself.
    for side, room in (("SELL", max(total, 0.0)), ("BUY", max(-total, 0.0))):
        groups: Dict[str, float] = {}
        for k, (w, o) in enumerate(alive):
            if w.side == side and not (o is not None and w.perm_id == o.entry):
                key = w.group or "alone %d" % k
                groups[key] = max(groups.get(key, 0.0), w.remaining)
        if share and side == out_side and any(w.side == side for w, _ in exits) and sum(groups.values()) > room + 1e-9:
            found.append(("would_open_short", ""))
    for o in mine:
        entries = [w for w, x in alive if x is o and w.perm_id == o.entry]
        if 0 < bought[o.ref] < o.qty - 1e-9 and not entries and have[o.ref] != 0:
            found.append(("not_whole", o.ref))
    found = sorted(set(found), key=lambda f: (ORDER.index(f[0]), f[1]))
    return Contract(KNOWN, "", total, share, others, tuple(found))


def may_trade(c: Optional[Contract]) -> bool:
    """May the program open something new in this contract? Only if everything is known and nothing waits for a person. A missing fee does not stop it."""
    return c is None or c.state == KNOWN and all(f == "fee_missing" for f, _ in c.findings)


def report(all_: Mapping[int, Contract]) -> List[str]:
    """For people. Contract numbers and counts only."""
    out = []
    for c, x in sorted(all_.items()):
        out.append("contract %d: %s" % (c, "UNKNOWN: " + x.why if x.state != KNOWN else "%g shares, %g ours, %g of others" % (x.total, x.ours, x.others)))
        out += ["  %s%s -> %s" % (f, " (%s)" % r if r else "", STEPS[f]) for f, r in x.findings]
    return out

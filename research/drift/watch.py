"""research.drift.watch — from daily records to ONE proposal for a person. (M23 D02, B23; pure, SHADOW ONLY)

Nothing here changes, stops or starts anything, and nothing imports it that could. It reads finished records and writes a report. A proposal is a
sentence for the operator; only his recorded decision ends it.

  * THE PLAN is fixed before the first day: streams, references, rate of false alarms, limits for missing data. Its digest stands in every report.
    Another plan is another watch, which begins at zero.
  * EVERY TRADING DAY must be there, in the order of the exchange's calendar. A missing day is an unknown day, never a quiet one.
  * UNKNOWN is not "no result". ``[]`` = nothing was closed on that day. ``None``, a missing stream or a value that is no number = not known. An
    unknown day moves no detector, but it is counted: too many of them and the watch calls itself BLIND and proposes not to rely on the strategy.
  * ONE PROPOSAL AT A TIME. While one is open, further alarms are added to it as evidence. No new one, no louder one, no flapping.
  * AFTER THE DECISION all detectors begin again at zero on the next day, and the promise about false alarms begins again with them.
  * WHAT IS PROPOSED is always the more careful step: rely on it less. Never a larger size, never a new strategy by itself. Training again is
    mentioned only if enough new results exist, and a model trained again is a new candidate that has to pass every gate like any other.
  * THE PAST MUST NOT CHANGE. The report carries a digest of all days so far; the next report refuses if they are no longer the same.
  * SILENCE PROVES LITTLE while there are few results. The report says how many there are; docs/research/M23_D02_* says how many are needed.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from research.drift.detectors import Detector, Stream, day_value

QUIET, OPEN, BLIND = "NO ALARM", "PROPOSAL OPEN", "BLIND"
# What an alarm of each kind leads to, the most careful first. The operator decides.
STEPS = (("result", "stop new trades of this strategy and go back to the last approved one (or to none)"),
         ("calibration", "do not use the probabilities of this model until they are calibrated again on new results"),
         ("cost", "check costs and fills before further trades: the results were judged with lower costs"),
         ("data", "do not rely on this strategy until the records are complete again"))
KINDS = tuple(k for k, _ in STEPS)
DECISIONS = ("KEEP", "STOPPED", "CHANGED")


@dataclass(frozen=True)
class Plan:
    subject: str                            # which strategy or model, with its version
    streams: Tuple[Tuple[str, Stream], ...]  # (kind, stream)
    false_alarm_days: int = 1250            # on average at least so many trading days until a false alarm of ANY stream: about 5 years
    blind_days: int = 3                     # so many unknown days ...
    blind_window: int = 20                  # ... among the last so many
    retrain_results: int = 200              # new results before training again is worth a thought

    def __post_init__(self) -> None:
        names = [s.name for _, s in self.streams]
        if not self.subject or not names or len(set(names)) != len(names) or any(k not in KINDS[:3] for k, _ in self.streams):
            raise ValueError("a plan needs a subject and streams with different names and known kinds")
        whole = (self.false_alarm_days, self.blind_days, self.blind_window, self.retrain_results)
        if any(type(v) is not int or v < 1 for v in whole) or self.false_alarm_days < 2 or self.blind_days > self.blind_window:
            raise ValueError("a setting of the plan is not usable")


def digest(x: Any) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _clean(v: Any) -> Optional[List[float]]:
    """The values of one stream on one day, or None if they are not known completely."""
    if not isinstance(v, (list, tuple)) or any(isinstance(x, bool) or not isinstance(x, (int, float)) or x != x or x in (float("inf"), float("-inf")) for x in v):
        return None
    return [float(x) for x in v]


def watch(plan: Plan, calendar: Sequence[str], records: Mapping[str, Mapping[str, Any]], decisions: Sequence[Mapping[str, str]] = (),
          before: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """``calendar``: all trading days from the first day of the watch to today. ``records``: {day: {stream: [values that became final on that day]}}.
    ``decisions``: {"day", "decision", "by"} in order; a decision counts from the following day on. ``before``: the last report, to prove that the past is the same."""
    days = list(calendar)
    if not days or not all(isinstance(d, str) and len(d) == 10 for d in days) or days != sorted(set(days)):
        raise ValueError("the calendar is not a list of different days in order")
    if set(records) - set(days):
        raise ValueError("there is a record of a day that is no trading day of this watch")
    told = [(d["day"], d["decision"], d["by"]) for d in decisions]
    if any(d not in days or what not in DECISIONS or not by for d, what, by in told) or [d for d, _, _ in told] != sorted({d for d, _, _ in told}):
        raise ValueError("a decision is not complete, or not in order")
    told_on, need = {d: (what, by) for d, what, by in told}, plan.false_alarm_days * len(plan.streams)
    found = {s.name: Detector(s) for _, s in plan.streams}
    unknown: List[str] = []                       # days not known since the last start
    proposal: Optional[Dict[str, Any]] = None
    log: List[Dict[str, Any]] = []
    chain, chain_at, results, since = digest(asdict(plan)), {}, 0, 0
    for n, day in enumerate(days):
        row = {s.name: _clean((records.get(day) or {}).get(s.name)) for _, s in plan.streams}
        lost = sorted(k for k, v in row.items() if v is None)
        since += 1
        if lost:
            unknown.append(day)
        alarms = []
        for kind, s in plan.streams:
            if row[s.name] is not None:
                if kind == "result":
                    results += len(row[s.name])
                level = found[s.name].step(day_value(s, row[s.name]))
                if level >= need:
                    alarms.append((kind, s.name))
        if len([d for d in unknown if d in days[max(0, n + 1 - plan.blind_window):n + 1]]) >= plan.blind_days:
            alarms.append(("data", "unknown days"))
        for kind, name in alarms:
            if proposal is None:
                proposal = dict(since=day, evidence=[])
                log.append(proposal)
            if name not in [e["stream"] for e in proposal["evidence"]]:
                proposal["evidence"].append(dict(day=day, kind=kind, stream=name))
        chain = digest([chain, day, row, told_on.get(days[n - 1]) if n else None])   # the decision of an evening belongs to the next day: the report of that evening came first
        chain_at[day] = chain
        if day in told_on:
            if proposal is None:
                raise ValueError("a decision without an open proposal")
            proposal["decision"], proposal["by"], proposal["ended"] = told_on[day] + (day,)
            proposal, unknown, since = None, [], 0
            for d in found.values():
                d.start()
            if told_on[day][0] == "CHANGED":
                results = 0                       # what came before belongs to the model of before
    if before is not None and chain_at.get(before.get("day")) != before.get("chain"):         # the chain begins with the plan
        raise ValueError("the plan or the past is not the one of the last report")
    for p in log:
        kinds = {e["kind"] for e in p["evidence"]}
        p["proposed"] = next(text for k, text in STEPS if k in kinds)
    blind = proposal is not None and any(e["kind"] == "data" for e in proposal["evidence"])
    return dict(subject=plan.subject, plan=digest(asdict(plan)), day=days[-1], chain=chain, state=BLIND if blind else OPEN if proposal else QUIET, acts=False,
                proposal=proposal, proposals=log, days=since, unknown_days=list(unknown), new_results=results, training_again_worth_a_thought=proposal is not None and results >= plan.retrain_results,
                level={k: dict(reached=d.value, needed=need, days_with_a_value=d.steps) for k, d in found.items()})


def text(r: Mapping[str, Any]) -> str:
    """The report for people."""
    out = ["%s, %s: %s" % (r["subject"], r["day"], r["state"]), "watched since the last start: %d trading days, %d of them not known" % (r["days"], len(r["unknown_days"]))]
    out += ["  %-24s %5.1f%% of the way to an alarm, %d days with a value" % (k, 100 * min(1.0, v["reached"] / v["needed"]), v["days_with_a_value"]) for k, v in r["level"].items()]
    if r["proposal"]:
        out.append("PROPOSAL since %s: %s" % (r["proposal"]["since"], r["proposal"]["proposed"]))
        out += ["  because of %s (%s), %s" % (e["stream"], e["kind"], e["day"]) for e in r["proposal"]["evidence"]]
        if r["training_again_worth_a_thought"]:
            out.append("  %d new results: a model trained again would be a new candidate and has to pass every gate" % r["new_results"])
        out.append("  Nothing has been changed. It stays open until the operator's decision is recorded.")
    else:
        out.append("No alarm does not prove that nothing has changed. With few results only large changes can be seen.")
    return "\n".join(out)

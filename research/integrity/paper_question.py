"""research.integrity.paper_question — the profit question of the paper period as a one-shot pre-registration (M21 C-5).

The operational side (tools/operations/day_rule.py) freezes the question and answers it once. This turns the same frozen
registration into an entry for the research ledger. It never passes there without an independently checked time stamp.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Mapping

from research.integrity.prereg import PreRegistration

FAMILY, HYPOTHESIS = "ibkr-paper-loop", "paper-mean-net-r"


def preregistration(registration: Mapping[str, Any], first_open: datetime, hypothesis_id: str = HYPOTHESIS) -> PreRegistration:
    if first_open.tzinfo is None:
        raise ValueError("the start needs a time zone")
    plan = registration["plan"]
    return PreRegistration(family_id=FAMILY, hypothesis_id=hypothesis_id, spec_digest=registration["digest"], metric="lower one-sided 95% limit of mean net R", comparator=">",
                           threshold=float(plan["better_than"]), min_effective_n=int(plan["trades"]), forward_window_start_utc=first_open.isoformat(),
                           analysis_plan="tools/operations/result_plan.py at commit %s: %s" % (registration["system"]["commit"], json.dumps(plan, sort_keys=True)))


__all__ = ["FAMILY", "HYPOTHESIS", "preregistration"]

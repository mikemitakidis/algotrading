"""What M14, the central risk control, says about the paper account as a whole: ready, stopped or unknown (R56-9).

The risk gate asks M14 about ONE new trade. That was not enough: with an order waiting or a position open nobody asked any more, and a stop that
M14 had already written down was heard only when the next candidate came. The loop therefore asks here as well:

  refresh=False   on every run, first of all: M14's own record in signals.db, read-only, signatures checked, no broker
  refresh=True    on every run that may trade, and after every closed trade: the account's positions, value and profit or loss are read anew
                  first (bot.paper_loop_d2.risk_refresh). That is also M14's evidence for the loss of the day (tools/operations/day_rule.py)

  ready     no stop, a signed starting point, and with ``refresh`` a value of the account from THIS reading
  stopped   M14's permanent stop. The loop makes it its own (scheduler._central)
  unknown   anything else, also that M14 has no drawdown protection yet. No new trade
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Tuple

from bot.paper_loop_d2 import risk_halt, stop_witness

READY, STOPPED, UNKNOWN = "ready", "stopped", "unknown"
SKEW_SEC = 2.0                                                      # the same computer, but its clock may be corrected in between
Central = Callable[[bool], Tuple[str, str]]


class Reread:
    """One refresh for both questions of a run. ``central`` always reads anew (``now``); the gate for one trade, which comes right after it, takes
    the same data if they are not older than ``reuse_sec``. M14's own limits for the age of each value stay as they are. A failure is never kept."""

    def __init__(self, refresher: Callable[[], Tuple[bool, str]], *, reuse_sec: float = 60.0, monotonic: Callable[[], float] = time.monotonic):
        self._refresher, self._reuse, self._clock, self._done = refresher, reuse_sec, monotonic, None

    def now(self) -> Tuple[bool, str]:
        self._done, began = None, self._clock()
        got = self._refresher()
        if isinstance(got, tuple) and len(got) == 2 and got[0] is True:
            self._done = began                                      # the age counts from the beginning of the reading
        return got

    def __call__(self) -> Tuple[bool, str]:
        if self._done is not None and 0 <= self._clock() - self._done <= self._reuse:
            return True, "read_in_this_run"
        return self.now()


def make_central(*, db_path: str, refresher: Callable[[], Tuple[bool, str]], clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> Central:
    def central(refresh: bool) -> Tuple[str, str]:
        failed: Optional[str] = None
        began = clock()
        if refresh:
            try:
                got: Any = refresher()
                if not isinstance(got, tuple) or len(got) != 2 or got[0] is not True:
                    failed = "refresh:%s" % (got[1] if isinstance(got, tuple) and len(got) == 2 else "invalid_result")
            except Exception as exc:
                failed = "refresh:%s" % type(exc).__name__
        r = stop_witness.read_record(db_path, risk_halt.M14)
        if r["stopped"]:                                            # whatever else is wrong
            return STOPPED, str(r["blocked"])
        why = r["error"] or r["blocked"] or failed
        if why is None and refresh:
            try:
                at, skew = datetime.fromisoformat(r["as_of"]), timedelta(seconds=SKEW_SEC)
                why = None if began - skew <= at <= clock() + skew else "no_account_value_of_now"       # M14's rule: a reading without a value leaves it unknown
            except (TypeError, ValueError):
                why = "no_account_value_of_now"
        return (UNKNOWN, why) if why else (READY, "ready")
    return central

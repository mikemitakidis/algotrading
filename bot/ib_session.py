"""bot/ib_session.py: did the start of an IBKR session really finish? (finding A51-1, 2 January 2027)

``ib_insync.IB.connect`` asks for the positions and for the account with its portfolio. If one of these requests gets no answer in time, the
library writes a line into its log and goes on. ``ib.positions()`` and ``ib.portfolio()`` then give back what has arrived so far, perhaps
nothing. An empty list looks like "no positions"; in truth nobody has answered.

    watch = StartWatch(ib)          # before connect
    ib.connect(...)
    watch.missing()                 # () only if both lists were answered completely

It sends nothing and asks nothing a second time. It only keeps the library's own two requests and looks whether the broker has closed them.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Tuple

POSITIONS, ACCOUNT = "reqPositionsAsync", "reqAccountUpdatesAsync"


class StartWatch:
    def __init__(self, ib: Any):
        self._asked: Dict[str, Any] = {}
        for name in (POSITIONS, ACCOUNT):
            setattr(ib, name, self._keep(name, getattr(ib, name)))
        ib.start_watch = self

    def _keep(self, name: str, ask: Any) -> Any:
        def asked(*args: Any, **kwargs: Any) -> Any:
            answer = ask(*args, **kwargs)
            self._asked[name] = answer if hasattr(answer, "done") else asyncio.ensure_future(answer)
            return self._asked[name]                                             # the library's own future, unchanged
        return asked

    def missing(self) -> Tuple[str, ...]:
        """The requests that were never made, not finished, given up after the time limit, or failed."""
        def answered(f: Any) -> bool:
            return f is not None and f.done() and not f.cancelled() and f.exception() is None
        return tuple(n for n in (POSITIONS, ACCOUNT) if not answered(self._asked.get(n)))


def missing(ib: Any) -> Tuple[str, ...]:
    """For whoever receives a session that somebody else has opened. Nobody watched: nothing is proven."""
    watch = getattr(ib, "start_watch", None)
    return watch.missing() if watch is not None else (POSITIONS, ACCOUNT)

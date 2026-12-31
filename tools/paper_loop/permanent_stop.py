#!/usr/bin/env python3
"""tools/paper_loop/permanent_stop.py: the paper loop's permanent stop and the operator's starting points (R56-1).

    python3 tools/paper_loop/permanent_stop.py                                             shows the state; writes nothing
    python3 tools/paper_loop/permanent_stop.py --text NUMBER FROM UNTIL > approval.txt      the exact text to sign (times like 2027-01-19T12:00:00Z)
        on the operator's own computer:  ssh-keygen -Y sign -f algo_operator -n algo-trader-approval approval.txt
    python3 tools/paper_loop/permanent_stop.py --approval approval.txt [--write]            checks the signature; with --write stores it

Which step it is follows from the journal: no event yet: the first starting point. Trading is stopped: the end of that stop, with a new
starting point. Otherwise there is nothing to approve. The value is the highest reading so far (first starting point) or the latest one
(after a stop); --peak gives a HIGHER one, never a lower one. The loop must have run once, so that a reading exists.

It sends nothing to a broker, enables nothing and prints no account number.
Exit 0: shown, or stored and read back. 1: shown, and trading is stopped. 3: checked only, nothing written. 2: refused, nothing changed.
"""
from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


class Refused(RuntimeError):
    pass


def state(c: sqlite3.Connection, *, limit: float) -> Dict[str, Any]:
    """The one account that is not simulated, what the loop says about it, and the step that would be next."""
    from bot.paper_loop_d2 import risk_halt as R
    from bot.paper_loop_d2.broker_port import DATA_SOURCE_SIMULATED
    who = c.execute("SELECT DISTINCT account, data_source FROM paper_equity_snapshots WHERE data_source<>?", (DATA_SOURCE_SIMULATED,)).fetchall()
    if len(who) != 1 or not who[0][0]:
        raise Refused("the journal must hold readings of exactly one account; it holds %d" % len(who))
    account, source = who[0]
    me = c.execute("SELECT value FROM loop_meta WHERE key='journal_id'").fetchone()[0]
    look = R.look(c, account=account, data_source=source, limit=limit, is_signed=lambda e, before: R.signed(e, before, me))
    rows = c.execute("SELECT net_liquidation, currency FROM paper_equity_snapshots WHERE account=? AND data_source=? ORDER BY rowid", (account, source)).fetchall()
    kind = R.BASELINE if not look["event"] else R.RESET if look["blocked"] else None
    good = [v for v, _ in rows if R._money(v)]
    least = None if not good else max(good) if kind == R.BASELINE else rows[-1][0] if R._money(rows[-1][0]) else None
    return dict(look, account=account, data_source=source, journal=me, kind=kind, least=least, currency=rows[-1][1])


def _step(c: sqlite3.Connection, *, limit: float, peak: Optional[float]):
    from bot.paper_loop_d2 import risk_halt as R
    s = state(c, limit=limit)
    if s["kind"] is None:
        raise Refused("trading is not stopped; there is nothing to approve")
    if s["least"] is None or not s["currency"]:
        raise Refused("the latest reading has no usable value; let the loop read the account again")
    value = math.ceil(s["least"] * 100 - 1e-6) / 100 if peak is None else peak
    if not (math.isfinite(value) and value >= s["least"] - 1e-9) or round(value, 2) != value:
        raise Refused("the starting point must be at least %.2f, with two decimals" % s["least"])
    return s, value, R.STEP[s["kind"]], R.subject(journal_id=s["journal"], account=s["account"], data_source=s["data_source"], currency=s["currency"], peak=value, before=s["event"])


def approve(c: sqlite3.Connection, approval: str, *, limit: float, peak: Optional[float] = None, write: bool = False, now: Optional[datetime] = None) -> str:
    """The kind of the event. Raises Refused or NotApproved. Everything happens in one transaction."""
    from bot import operator_approval as A
    from bot.paper_loop_d2 import risk_halt as R
    now = now or datetime.now(timezone.utc)
    c.isolation_level = None
    c.execute("BEGIN IMMEDIATE")
    try:
        s, value, step, subject = _step(c, limit=limit, peak=peak)
        text, signature = A.read(approval)
        number = A.verify(text, signature, step=step, subject=subject, now=now)
        if write:
            R.add(c, s["kind"], at_utc=now.astimezone(timezone.utc).isoformat(), account=s["account"], data_source=s["data_source"], currency=s["currency"], peak=value, why="signed", number=number, text=text, signature=signature)
            after = state(c, limit=limit)["blocked"]
            if after:
                raise Refused("trading would still be stopped (%s)" % after)
        c.execute("COMMIT" if write else "ROLLBACK")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    return s["kind"]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="The permanent stop of the paper loop")
    ap.add_argument("--db", default=str(REPO / "data" / "paper_lifecycles.db"))
    ap.add_argument("--peak", type=float)
    ap.add_argument("--text", nargs=3, metavar=("NUMBER", "FROM", "UNTIL"))
    ap.add_argument("--approval")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    from bot import operator_approval as A
    from bot.paper_loop_d2.scheduler import MAX_DRAWDOWN
    try:
        c = sqlite3.connect(Path(a.db).resolve().as_uri() + ("?mode=rw" if a.write else "?mode=ro"), uri=True, timeout=10)      # never creates a journal
        try:
            c.row_factory = sqlite3.Row
            if a.text:
                _, _, step, subject = _step(c, limit=MAX_DRAWDOWN, peak=a.peak)
                sys.stdout.write(A.text(step, *a.text, subject))
                return 0
            if a.approval:
                kind = approve(c, a.approval, limit=MAX_DRAWDOWN, peak=a.peak, write=a.write)
                print("%s %s" % (kind, "STORED and read back." if a.write else "is approved correctly. Nothing was written; add --write to store it."))
                return 0 if a.write else 3
            s = state(c, limit=MAX_DRAWDOWN)
        finally:
            c.close()
    except (Refused, A.NotApproved, sqlite3.Error) as exc:
        print("REFUSED, nothing was changed: %s" % exc, file=sys.stderr if a.text else sys.stdout)
        return 2
    print("highest since the starting point: %s, latest: %s %s" % (s["peak"], s["value"], s["currency"]))
    print("STOPPED: %s" % s["blocked"] if s["blocked"] else "not stopped")
    return 1 if s["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())

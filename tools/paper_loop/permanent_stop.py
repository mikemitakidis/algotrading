#!/usr/bin/env python3
"""tools/paper_loop/permanent_stop.py: the paper loop's permanent stop and the operator's starting points (R56-1).

    python3 tools/paper_loop/permanent_stop.py                                             shows the state; writes nothing
    python3 tools/paper_loop/permanent_stop.py --text NUMBER FROM UNTIL > approval.txt      the exact text to sign (times like 2027-01-19T12:00:00Z)
        on the operator's own computer:  ssh-keygen -Y sign -f algo_operator -n algo-trader-approval approval.txt
    python3 tools/paper_loop/permanent_stop.py --approval approval.txt [--write]            checks the signature; with --write stores it

    python3 tools/paper_loop/permanent_stop.py --checkpoint FILE                            writes the last known state into a new file, to be kept ELSEWHERE
    python3 tools/paper_loop/permanent_stop.py --compare FILE [--write]                     is this database at least as new as that file? With --write
                                                                                           a "no" becomes a permanent stop in the database

    with --m14 in each line: the same for M14's OWN record of the paper account (data/signals.db)

Which step it is follows from the record: no event yet: the first starting point. Trading is stopped: the end of that stop, with a new
starting point. Otherwise there is nothing to approve. The value is the highest reading so far (first starting point) or the latest one
(after a stop); --peak gives a HIGHER one, never a lower one. The loop must have run once, so that a reading exists.

The loop and M14 each have their own record and need their own signature: one text names one database, its number, and the event before.
One signature never ends two stops.

AFTER A RESTORE (or if the journal is not the one that was there last) the stop says "restored_from_backup" or "journal_not_the_latest". Before he
signs, the operator compares the broker's own statement of trades, orders and value with the journal. If trading was running when the
newest known state was written, the starting point is at least the highest value known then: a restore never lowers it.

THE WHOLE SERVER put back to an earlier day: database and witness are both old and agree with each other, so the program sees nothing. Only a file
of --checkpoint that was kept on another computer shows it. So: leave the loop off, --compare with the newest such file, --write if it says no,
then as after any restore. Without such a file, restore the newest backup with backup.py: that writes the stop.
If both records are stopped, end M14's first: as long as it is stopped the loop takes its stop over again.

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


def state(c: sqlite3.Connection, *, limit: float, store: Any = None, witness: Any = None) -> Dict[str, Any]:
    """The one account that is not simulated, what the loop says about it, and the step that would be next."""
    from bot.paper_loop_d2 import risk_halt as R
    from bot.paper_loop_d2.broker_port import DATA_SOURCE_SIMULATED
    from bot.paper_loop_d2 import stop_witness as W
    store = store or R.LOOP
    who = c.execute("SELECT DISTINCT account, data_source FROM %s WHERE data_source<>?" % store.readings, (DATA_SOURCE_SIMULATED,)).fetchall()
    if len(who) != 1 or not who[0][0]:
        raise Refused("the journal must hold readings of exactly one account; it holds %d" % len(who))
    account, source = who[0]
    me = R.own_id(c, store)
    look = R.look(c, account=account, data_source=source, limit=limit, is_signed=lambda e, before: R.signed(e, before, me, store), store=store)
    lost = W.why_not_latest(c, witness, store) if witness is not None else None
    if lost:
        raise Refused("this is not the record that was there last (%s). Let the program read the account once: it writes that down as a stop. Then compare with the broker and sign" % lost)
    rows = c.execute("SELECT net_liquidation, currency FROM %s WHERE account=? AND data_source=? ORDER BY rowid" % store.readings, (account, source)).fetchall()
    kind = R.BASELINE if not look["event"] else R.RESET if look["blocked"] else None
    good = [v for v, _ in rows if R._money(v)]
    least = None if not good else max(good) if kind == R.BASELINE else rows[-1][0] if R._money(rows[-1][0]) else None
    back = [h for h in look["halts"] if h["why"].startswith((W.NOT_LATEST, R.RESTORED))]
    if least is not None and back and not any(h["why"].endswith(":it_was_stopped") for h in back) and len(back) == len(look["halts"]):
        least = max([least] + [h["peak"] for h in back if h["peak"] is not None])          # trading was running: what was lost is not forgiven by a restore
    return dict(look, account=account, data_source=source, journal=me, kind=kind, least=least, currency=rows[-1][1])


def _step(c: sqlite3.Connection, *, limit: float, peak: Optional[float], store: Any = None, witness: Any = None):
    from bot.paper_loop_d2 import risk_halt as R
    store = store or R.LOOP
    s = state(c, limit=limit, store=store, witness=witness)
    if s["kind"] is None:
        raise Refused("trading is not stopped; there is nothing to approve")
    if s["least"] is None or not s["currency"]:
        raise Refused("the latest reading has no usable value; let the loop read the account again")
    value = math.ceil(s["least"] * 100 - 1e-6) / 100 if peak is None else peak
    if not (math.isfinite(value) and value >= s["least"] - 1e-9) or round(value, 2) != value:
        raise Refused("the starting point must be at least %.2f, with two decimals" % s["least"])
    return s, value, store.step[s["kind"]], R.subject(journal_id=s["journal"], account=s["account"], data_source=s["data_source"], currency=s["currency"], peak=value, before=s["event"])


def approve(c: sqlite3.Connection, approval: str, *, limit: float, peak: Optional[float] = None, write: bool = False, now: Optional[datetime] = None, store: Any = None, witness: Any = None) -> str:
    """The kind of the event. Raises Refused or NotApproved. Everything happens in one transaction."""
    from bot import operator_approval as A
    from bot.paper_loop_d2 import risk_halt as R
    from bot.paper_loop_d2 import stop_witness as W
    store = store or R.LOOP
    now = now or datetime.now(timezone.utc)
    c.isolation_level = None
    c.execute("BEGIN IMMEDIATE")
    try:
        s, value, step, subject = _step(c, limit=limit, peak=peak, store=store, witness=witness)
        text, signature = A.read(approval)
        number = A.verify(text, signature, step=step, subject=subject, now=now)
        if write:
            R.add(c, s["kind"], at_utc=now.astimezone(timezone.utc).isoformat(), account=s["account"], data_source=s["data_source"], currency=s["currency"], peak=value, why="signed", number=number, text=text, signature=signature, store=store)
            after = state(c, limit=limit, store=store)["blocked"]
            if after:
                raise Refused("trading would still be stopped (%s)" % after)
        c.execute("COMMIT" if write else "ROLLBACK")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    if write and witness is not None:
        W.save(c, witness, stopped=False, peak=value, store=store)
    return s["kind"]


def checkpoint(c: sqlite3.Connection, file: Path, *, store: Any, witness: Any) -> None:
    """A copy of the witness, only if the database is what was there last. It holds checksums, times and amounts; no account."""
    from bot.paper_loop_d2 import stop_witness as W
    lost = W.why_not_latest(c, witness, store)
    if lost or not witness.is_file():
        raise Refused("there is no valid last state to copy (%s)" % (lost or "no witness yet"))
    data = witness.read_bytes()
    try:
        with open(file, "xb") as f:
            f.write(data)
    except OSError as exc:
        raise Refused("the file could not be written (%s); it must be a new one" % type(exc).__name__) from None


def compare(c: sqlite3.Connection, file: Path, *, store: Any, witness: Any, write: bool, now: Optional[datetime] = None) -> Optional[str]:
    """Why this database is NOT at least as new as the checkpoint, or None. With ``write`` that becomes a permanent stop."""
    from bot.paper_loop_d2 import risk_halt as R, stop_witness as W
    if not file.is_file():
        raise Refused("there is no such checkpoint file")
    lost = W.why_not_latest(c, file, store)
    if lost == "unreadable":
        raise Refused("the checkpoint file cannot be used")
    if lost and write:
        who = R.real_accounts(c, store)
        if len(who) != 1:
            raise Refused("the database must hold exactly one account; it holds %d. Leave the loop off" % len(who))
        with c:
            R.add(c, R.HALT, at_utc=(now or datetime.now(timezone.utc)).isoformat(), account=who[0][0], data_source=who[0][1], store=store, **W.halt_text(lost, file))
        W.save(c, witness, stopped=True, peak=None, store=store)
    return lost


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="The permanent stop of the paper loop")
    ap.add_argument("--m14", action="store_true", help="M14's own record in signals.db instead of the loop's journal")
    ap.add_argument("--db", default=None, help="default: data/paper_lifecycles.db, with --m14 data/signals.db")
    ap.add_argument("--peak", type=float)
    ap.add_argument("--text", nargs=3, metavar=("NUMBER", "FROM", "UNTIL"))
    ap.add_argument("--approval")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--checkpoint", type=Path)
    ap.add_argument("--compare", type=Path)
    a = ap.parse_args(argv)
    from bot import operator_approval as A
    from bot.paper_loop_d2 import risk_halt as R, stop_witness as W
    from bot.paper_loop_d2.risk_halt import MAX_DRAWDOWN
    db = Path(a.db or REPO / "data" / ("signals.db" if a.m14 else "paper_lifecycles.db")).resolve()
    which = dict(store=R.M14 if a.m14 else R.LOOP, witness=W.place(db))
    try:
        c = sqlite3.connect(db.as_uri() + ("?mode=rw" if a.write else "?mode=ro"), uri=True, timeout=10)      # never creates a journal
        try:
            c.row_factory = sqlite3.Row
            if a.checkpoint:
                checkpoint(c, a.checkpoint, **which)
                print("WRITTEN. Keep this file on another computer, never beside the database.")
                return 0
            if a.compare:
                lost = compare(c, a.compare, write=a.write, **which)
                print("AT LEAST AS NEW as the checkpoint." if not lost else "NOT THE LATEST: %s. %s" % (lost, "Written down as a permanent stop." if a.write else "Leave the loop off. Add --write to make it a permanent stop."))
                return 1 if lost else 0
            if a.text:
                s, _, step, subject = _step(c, limit=MAX_DRAWDOWN, peak=a.peak, **which)
                if any(h["why"].startswith((R.RESTORED, W.NOT_LATEST)) for h in s["halts"]):
                    print("BEFORE YOU SIGN: compare the broker's own statement (every trade, every working order, every position, the value) with this record, "
                          "since the time of the backup. Your signature says that you have done it.", file=sys.stderr)
                sys.stdout.write(A.text(step, *a.text, subject))
                return 0
            if a.approval:
                kind = approve(c, a.approval, limit=MAX_DRAWDOWN, peak=a.peak, write=a.write, **which)
                print("%s %s" % (kind, "STORED and read back." if a.write else "is approved correctly. Nothing was written; add --write to store it."))
                return 0 if a.write else 3
            s = state(c, limit=MAX_DRAWDOWN, **which)
        finally:
            c.close()
    except (Refused, A.NotApproved, sqlite3.Error) as exc:
        print("REFUSED, nothing was changed: %s" % exc, file=sys.stderr if a.text else sys.stdout)
        return 2
    print("highest since the starting point: %s, latest: %s %s" % (s["peak"], s["value"], s["currency"]))
    print("STOPPED: %s" % s["blocked"] if s["blocked"] else "not stopped")
    for h in s["halts"]:
        print("  event %d, %s: %s%s" % (h["n"], h["at_utc"], h["why"], "" if h["peak"] is None else ", highest value known then: %s" % h["peak"]))
    return 1 if s["blocked"] else 0


if __name__ == "__main__":
    sys.exit(main())

"""tools/paper_loop/loop_journal_setup.py — M21 A14 (PR #42 review, finding C).

The monitor compares the broker's working orders with the loop journal, and an absent or
empty journal database is UNKNOWN by design. So the journal must exist BEFORE acceptance
test B6, not appear with the first trade.

  venv/bin/python3 -I -B tools/paper_loop/loop_journal_setup.py check    read-only
  venv/bin/python3 -I -B tools/paper_loop/loop_journal_setup.py create   separate approval

``create`` makes data/paper_lifecycles.db with the loop's own schema code
(``LoopJournal``), refuses if the loop's tables are already there, and proves that they are
empty. It adds tables only: an existing database file keeps its content. No broker, network,
order or authorisation is involved, and it does not make the loop runnable.
Exit 0 = the journal is ready; 1 = it is not; 2 = refused or failed.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

TABLES = ("loop_cycles", "loop_orders", "loop_meta", "loop_exec_claims",
          "paper_trade_outcomes", "loop_data_states", "paper_equity_snapshots",
          "loop_risk_events")


def state(db: str) -> dict:
    """{table: row count} for the journal tables that exist; read-only."""
    if not os.path.exists(db):
        return {}
    path = str(db).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    c = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    try:
        have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {t: c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in TABLES if t in have}
    finally:
        c.close()


def main(argv: Optional[List[str]] = None) -> int:
    from bot.paper_loop_d2.journal import LoopJournal, default_db_path
    from bot.monitoring.probe import read_journal
    ap = argparse.ArgumentParser(description="check or create the empty paper-loop journal")
    ap.add_argument("action", choices=("check", "create"))
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)
    db = args.db or default_db_path()
    try:
        before = state(db)
        if args.action == "create":
            if before:
                print("REFUSED: %d journal table(s) already exist; nothing was changed" % len(before))
                return 2
            LoopJournal(db)
        now = state(db)
        missing = [t for t in TABLES if t not in now]
        if missing:
            print("JOURNAL NOT READY: missing %s" % ", ".join(missing))
            return 1
        read_journal(db)                                  # exactly what the monitor will read
        print("JOURNAL READY: %s" % ", ".join("%s=%d" % x for x in now.items()))
        return 0
    except Exception as e:
        print("JOURNAL CHECK FAILED: %s" % type(e).__name__)
        return 2


if __name__ == "__main__":
    sys.exit(main())

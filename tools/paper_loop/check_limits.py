#!/usr/bin/env python3
"""tools/paper_loop/check_limits.py: are the limits of the paper loop set, and the ones the operator signed? (A50-1, R56-7)

M14 takes a limit of 0 in the stored policy for "no limit", and 0 is the default. This asks the same question of one database that the
loop asks before every entry: is each limit set, below the program's ceiling, and not above what the operator signed? Read-only: the database is opened read-only, nothing is written, no broker and no network.

    python3 tools/paper_loop/check_limits.py --db data/signals.db

Exit 0: yes. 1: no. 2: the database cannot be read. Run it before the first supervised trade.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Read-only check of the stored limits")
    ap.add_argument("--db", default=str(REPO / "data" / "signals.db"))
    args = ap.parse_args(argv)
    from bot.broker_allocation import POLICY_KEY
    from bot.paper_loop_d2 import limits as L
    try:
        conn = sqlite3.connect(Path(args.db).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
            policy = json.loads(row[0]) if row and row[0] else None
            why = L.why_not(conn, policy)
        finally:
            conn.close()
    except (sqlite3.Error, ValueError) as exc:
        print("RESULT: UNKNOWN, the policy cannot be read (%s)" % type(exc).__name__)
        return 2
    unset = L.limits_not_set(policy)
    for name, value in L.values(policy).items():
        print("%-34s %s" % (name, "NOT SET (M14 would apply no such limit)" if name in unset else value))
    print("RESULT: %s" % ("NOT OK, %s%s" % (why, "" if policy else ", no policy is stored") if why else "every limit is set and signed (ibkr_paper and ibkr_live)"))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main())

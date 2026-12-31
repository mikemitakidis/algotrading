#!/usr/bin/env python3
"""tools/paper_loop/check_limits.py: are the limits of the paper loop really set? (A50-1)

M14 takes a limit of 0 in the stored policy for "no limit", and 0 is the default. This reads the policy of one database and says which
limits are missing. Read-only: the database is opened read-only, nothing is written, no broker and no network.

    python3 tools/paper_loop/check_limits.py --db data/signals.db

Exit 0: every limit is set. 1: at least one is not. 2: the database cannot be read. Run it before the first supervised trade.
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
    from bot.paper_loop_d2.risk_gate import REQUIRED_LIMITS, limits_not_set
    try:
        conn = sqlite3.connect(Path(args.db).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
        finally:
            conn.close()
        policy = json.loads(row[0]) if row and row[0] else None
    except (sqlite3.Error, ValueError) as exc:
        print("RESULT: UNKNOWN, the policy cannot be read (%s)" % type(exc).__name__)
        return 2
    unset = limits_not_set(policy)
    for block, key in REQUIRED_LIMITS:
        name = "%s.%s" % (block, key)
        print("%-34s %s" % (name, "NOT SET (M14 would apply no such limit)" if name in unset else policy[block][key]))
    print("RESULT: %s" % ("NOT SET: %d of %d limits%s" % (len(unset), len(REQUIRED_LIMITS), "" if policy else ", no policy is stored") if unset else "every limit is set"))
    return 1 if unset else 0


if __name__ == "__main__":
    sys.exit(main())

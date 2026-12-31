#!/usr/bin/env python3
"""tools/paper_loop/set_limits.py: the operator stores the five limits of the paper loop (A50-1, A50-8).

Why: the loop trades nothing until these limits are set, and the page "Broker Allocation" of the dashboard cannot store them: it sends
a policy without the D0 lanes, which the server refuses.

It changes ONLY these five numbers: capital, one trade, daily loss and positions of the block ``ibkr`` and the global capital. It enables
nothing, clears no kill switch and touches no lane, no eToro value and no route. Without --write it only shows what would change.

    python3 tools/paper_loop/set_limits.py --capital 1500 --single 1500 --daily-loss 100 --positions 1 --global-capital 1500 --operator NAME [--write]

Exit 0: stored and read back. 3: shown only. 2: refused, nothing was changed. The values are the operator's decision; the ones above are an
example. Old and new values are written to ``risk_limit_changes`` in the same transaction.
"""
from __future__ import annotations

import argparse
import json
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


def numbers(policy: Dict[str, Any]) -> Dict[str, Any]:
    from bot.paper_loop_d2.risk_gate import REQUIRED_LIMITS
    return {"%s.%s" % (b, k): (policy.get(b) or {}).get(k) for b, k in REQUIRED_LIMITS}


def set_limits(conn: sqlite3.Connection, wanted: Dict[str, Any], *, operator: str, write: bool, now: Optional[datetime] = None) -> Dict[str, Dict[str, Any]]:
    """{"before": ..., "after": ...}. Raises Refused. ``wanted``: a value for each required limit."""
    from bot.broker_allocation import POLICY_KEY, _until_utc_active, load_policy, validate_policy
    from bot.paper_loop_d2.risk_gate import limits_not_set
    from tools.paper_loop.m21_1extra_d0_auth_cli import _ensure_d0_fields
    if not operator.strip():
        raise Refused("the operator's name is missing")
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
        if row is not None:
            try:
                readable = isinstance(json.loads(row[0]), dict)
            except (TypeError, ValueError):
                readable = False
            if not readable:                                     # load_policy would quietly take the defaults instead
                raise Refused("the stored policy cannot be read; it is not replaced")
        old = load_policy(conn)
        for block in ("global", "ibkr_paper", "ibkr_live"):
            b = old.get(block) or {}
            if b.get("auto_trading_enabled") is True and _until_utc_active(b):
                raise Refused("automatic trading is authorised right now (%s); revoke it first" % block)
        new = _ensure_d0_fields(old)
        before = numbers(new)
        if set(wanted) != set(before):
            raise Refused("exactly these limits are needed: %s" % ", ".join(sorted(before)))
        for name, value in wanted.items():
            block, key = name.split(".")
            new[block][key] = value
        unset = limits_not_set(new)
        if unset:
            raise Refused("not a number above 0: %s" % ", ".join(unset))
        checked = validate_policy(new)
        if not checked.ok:
            raise Refused("; ".join("%s: %s" % (e["path"], e["msg"]) for e in checked.errors))
        out = {"before": before, "after": numbers(new)}
        if write:
            at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
            conn.execute("CREATE TABLE IF NOT EXISTS risk_limit_changes (n INTEGER PRIMARY KEY AUTOINCREMENT, changed_at_utc TEXT NOT NULL, operator TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL)")
            conn.execute("INSERT INTO risk_limit_changes (changed_at_utc, operator, before_json, after_json) VALUES (?,?,?,?)", (at, operator.strip(), json.dumps(out["before"], sort_keys=True), json.dumps(out["after"], sort_keys=True)))
            conn.execute("INSERT OR REPLACE INTO portfolio_risk_state (key, value, updated_at) VALUES (?,?,?)", (POLICY_KEY, json.dumps(new, sort_keys=True), at))
        conn.execute("COMMIT" if write else "ROLLBACK")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    if write and load_policy(conn) != new:
        raise Refused("stored, but read back differently; do not trade")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Store the five limits of the paper loop")
    for name, kind in (("capital", float), ("single", float), ("daily-loss", float), ("positions", int), ("global-capital", float)):
        ap.add_argument("--" + name, type=kind, required=True)
    ap.add_argument("--operator", required=True)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--db", default=str(REPO / "data" / "signals.db"))
    a = ap.parse_args(argv)
    wanted = {"ibkr.max_auto_trading_capital": a.capital, "ibkr.max_single_trade_amount": a.single, "ibkr.max_daily_loss": a.daily_loss, "ibkr.max_open_positions": a.positions, "global.max_auto_trading_capital": a.global_capital}
    try:
        conn = sqlite3.connect(Path(a.db).resolve().as_uri() + "?mode=rw", uri=True, timeout=10)      # never creates a database
        try:
            r = set_limits(conn, wanted, operator=a.operator, write=a.write)
        finally:
            conn.close()
    except (Refused, sqlite3.Error) as exc:
        print("REFUSED, nothing was changed: %s" % exc if not str(exc).startswith("stored") else "PROBLEM: %s" % exc)
        return 2
    for k in sorted(r["after"]):
        print("%-34s %s -> %s" % (k, r["before"][k], r["after"][k]))
    print("STORED and read back." if a.write else "Shown only. Nothing was written; add --write to store it.")
    return 0 if a.write else 3


if __name__ == "__main__":
    sys.exit(main())

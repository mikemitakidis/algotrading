#!/usr/bin/env python3
"""tools/paper_loop/set_limits.py: stores the five limits that the operator has signed (A50-1, A50-8, R56-7).

THE BLOCK ``ibkr`` IS SHARED: these numbers are the limits of ibkr_paper AND of ibkr_live. Setting them enables neither.

It changes ONLY these five numbers: capital, one trade, daily loss and positions of the block ``ibkr`` and the global capital. It enables
nothing, clears no kill switch and touches no lane, no eToro value and no route. No name is asked for: a name proves nothing.

    N="--capital 1500 --single 1500 --daily-loss 100 --positions 1 --global-capital 1500"      an example; the values are the operator's decision
    python3 tools/paper_loop/set_limits.py $N                                              shows what would change
    python3 tools/paper_loop/set_limits.py $N --text NUMBER FROM UNTIL > approval.txt       the exact text to sign (times like 2027-01-19T12:00:00Z)
        on the operator's own computer:  ssh-keygen -Y sign -f algo_operator -n algo-trader-approval approval.txt
    python3 tools/paper_loop/set_limits.py $N --approval approval.txt --write               checks the signature and stores

The signature is for this database, the policy exactly as it is stored now, and these five numbers. If anything of that changes, a new one
is needed. It is kept with the old and new values in ``risk_limit_changes``, in the same transaction; a number is accepted once.
Exit 0: stored and read back. 3: shown only. 2: refused, nothing was changed.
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


def _stored(conn: sqlite3.Connection) -> Optional[str]:
    from bot.broker_allocation import POLICY_KEY
    row = conn.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
    return None if row is None else row[0]


def set_limits(conn: sqlite3.Connection, wanted: Dict[str, Any], *, database: str, approval: Optional[str] = None, write: bool = False, now: Optional[datetime] = None) -> Dict[str, Any]:
    """{"before", "after", "subject"}. Raises Refused or NotApproved. ``wanted``: a value for each required limit."""
    from bot import operator_approval as A
    from bot.broker_allocation import POLICY_KEY, _until_utc_active, load_policy, validate_policy
    from bot.paper_loop_d2 import limits as L
    from tools.paper_loop.m21_1extra_d0_auth_cli import _ensure_d0_fields
    now = now or datetime.now(timezone.utc)
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        raw = _stored(conn)
        if raw is not None:
            try:
                readable = isinstance(json.loads(raw), dict)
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
        before = L.values(new)
        if set(wanted) != set(before):
            raise Refused("exactly these limits are needed: %s" % ", ".join(sorted(before)))
        for name, value in wanted.items():
            block, key = name.split(".")
            new[block][key] = value
        for what, found in (("not a number above 0", L.limits_not_set(new)), ("above this program's ceiling", L.limits_too_high(new))):
            if found:
                raise Refused("%s: %s" % (what, ", ".join("%s (at most %s)" % (k, L.CEILINGS[k]) for k in found)))
        checked = validate_policy(new)
        if not checked.ok:
            raise Refused("; ".join("%s: %s" % (e["path"], e["msg"]) for e in checked.errors))
        sha = L.policy_sha256(raw)
        out = {"before": before, "after": L.values(new), "subject": L.subject(database=database, before=sha, wanted=wanted)}
        if approval is not None:
            text, signature = A.read(approval)
            number = A.verify(text, signature, step=L.STEP, subject=out["subject"], now=now)
        if write:
            if approval is None:
                raise Refused("the operator's signed approval is missing (--approval)")
            for statement in L.SCHEMA.split(";\n"):              # not executescript: that would end the transaction
                if statement.strip():
                    conn.execute(statement)
            at = now.astimezone(timezone.utc).isoformat()
            conn.execute("INSERT INTO risk_limit_changes (changed_at_utc, database, policy_before_sha256, before_json, after_json, approval_number, approval_text, approval_signature) VALUES (?,?,?,?,?,?,?,?)",
                         (at, database, sha, json.dumps(before, sort_keys=True), json.dumps(out["after"], sort_keys=True), number, text, signature))
            conn.execute("INSERT OR REPLACE INTO portfolio_risk_state (key, value, updated_at) VALUES (?,?,?)", (POLICY_KEY, json.dumps(new, sort_keys=True), at))
            why = L.why_not(conn, load_policy(conn)) if load_policy(conn) == new else "read back differently"
            if why:
                raise Refused("the stored result would not be accepted: %s" % why)
        conn.execute("COMMIT" if write else "ROLLBACK")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Store the five signed limits (paper and live)")
    for name, kind in (("capital", float), ("single", float), ("daily-loss", float), ("positions", int), ("global-capital", float)):
        ap.add_argument("--" + name, type=kind, required=True)
    ap.add_argument("--text", nargs=3, metavar=("NUMBER", "FROM", "UNTIL"))
    ap.add_argument("--approval")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--db", default=str(REPO / "data" / "signals.db"))
    a = ap.parse_args(argv)
    from bot import operator_approval as A
    from bot.paper_loop_d2.limits import STEP
    wanted = {"ibkr.max_auto_trading_capital": a.capital, "ibkr.max_single_trade_amount": a.single, "ibkr.max_daily_loss": a.daily_loss, "ibkr.max_open_positions": a.positions, "global.max_auto_trading_capital": a.global_capital}
    db = Path(a.db).resolve()
    try:
        conn = sqlite3.connect(db.as_uri() + ("?mode=rw" if a.write else "?mode=ro"), uri=True, timeout=10)      # never creates a database
        try:
            r = set_limits(conn, wanted, database=str(db), approval=a.approval, write=a.write)
        finally:
            conn.close()
        if a.text:
            sys.stdout.write(A.text(STEP, *a.text, r["subject"]))
            return 0
    except (Refused, A.NotApproved, sqlite3.Error) as exc:
        print("REFUSED, nothing was changed: %s" % exc, file=sys.stderr if a.text else sys.stdout)
        return 2
    print("For ibkr_paper AND ibkr_live:")
    for k in sorted(r["after"]):
        print("%-34s %s -> %s" % (k, r["before"][k], r["after"][k]))
    print("STORED and read back." if a.write else "Shown only%s. Nothing was written." % (", the approval is correct" if a.approval else ""))
    return 0 if a.write else 3


if __name__ == "__main__":
    sys.exit(main())

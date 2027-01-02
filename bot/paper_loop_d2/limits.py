"""The five limits of the paper loop: set, not absurd, and signed by the operator (A50-1, R56-7).

``ibkr_paper`` takes its limits from the ``ibkr`` block. THAT BLOCK IS SHARED WITH ibkr_live: whoever sets these numbers sets them for paper
AND for real money. Setting them enables neither.

CEILINGS are the most this loop accepts, whatever is stored or signed. They are this program's own, changed only by a reviewed change.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Any, Dict, List, Optional

REQUIRED_LIMITS = (("ibkr", "max_auto_trading_capital"), ("ibkr", "max_single_trade_amount"),
                   ("ibkr", "max_daily_loss"), ("ibkr", "max_open_positions"),
                   ("global", "max_auto_trading_capital"))
CEILINGS = {"ibkr.max_auto_trading_capital": 50_000.0, "ibkr.max_single_trade_amount": 5_000.0, "ibkr.max_daily_loss": 3_000.0,
            "ibkr.max_open_positions": 10, "global.max_auto_trading_capital": 50_000.0}
STEP = "set_limits_of_the_ibkr_block"
SCHEMA = """
CREATE TABLE IF NOT EXISTS risk_limit_changes (
  n INTEGER PRIMARY KEY AUTOINCREMENT, changed_at_utc TEXT NOT NULL, database TEXT NOT NULL, policy_before_sha256 TEXT NOT NULL,
  before_json TEXT NOT NULL, after_json TEXT NOT NULL, approval_number TEXT NOT NULL UNIQUE, approval_text BLOB NOT NULL, approval_signature BLOB NOT NULL);
CREATE TRIGGER IF NOT EXISTS risk_limit_changes_no_change BEFORE UPDATE ON risk_limit_changes BEGIN SELECT RAISE(ABORT, 'never changed'); END;
CREATE TRIGGER IF NOT EXISTS risk_limit_changes_no_delete BEFORE DELETE ON risk_limit_changes BEGIN SELECT RAISE(ABORT, 'never deleted'); END;
"""


def values(policy: Any) -> Dict[str, Any]:
    out = {}
    for block, key in REQUIRED_LIMITS:
        b = policy.get(block) if isinstance(policy, dict) else None
        out["%s.%s" % (block, key)] = b.get(key) if isinstance(b, dict) else None
    return out


def _number(v: Any) -> bool:
    return not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v > 0


def limits_not_set(policy: Any) -> List[str]:
    """The required limits that are missing, 0 or not a finite positive number."""
    return [k for k, v in values(policy).items() if not _number(v)]


def limits_too_high(policy: Any) -> List[str]:
    return [k for k, v in values(policy).items() if _number(v) and v > CEILINGS[k]]


def policy_sha256(raw: Optional[str]) -> str:
    """Of the stored text, character by character. "none" if nothing is stored."""
    return "none" if raw is None else hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()


def subject(*, database: str, before: str, wanted: Dict[str, Any]) -> Dict[str, str]:
    """What the operator signs: this database, this stored policy, these five numbers, for paper and live alike."""
    return dict({k: repr(float(v)) if k != "ibkr.max_open_positions" else str(int(v)) for k, v in wanted.items()},
                **{"database": database, "stored-policy-sha256": before, "applies-to": "ibkr_paper+ibkr_live"})


def why_not_signed(conn: sqlite3.Connection, policy: Any) -> Optional[str]:
    """None if the last recorded change carries the operator's signature for limits at least as high as the stored ones.
    A LOWER limit needs no signature: nobody has to wait for a key to become more careful."""
    from bot import operator_approval as A
    try:
        r = conn.execute("SELECT database, policy_before_sha256, after_json, approval_text, approval_signature FROM risk_limit_changes ORDER BY n DESC LIMIT 1").fetchone()
        if r is None:
            return "no_signed_limits"
        signed = json.loads(r[2])
        A.verify(bytes(r[3]), bytes(r[4]), step=STEP, subject=subject(database=r[0], before=r[1], wanted=signed), later=True)
        higher = [k for k, v in values(policy).items() if not v <= signed[k]]
    except sqlite3.OperationalError as exc:
        return "no_signed_limits" if "no such table" in str(exc) else "unreadable"
    except A.NotApproved:
        return "signature"
    except Exception as exc:
        return type(exc).__name__
    return "above_the_signed:" + ",".join(higher) if higher else None


def approved(conn: sqlite3.Connection) -> Dict[str, float]:
    """For M14 itself (m14_drawdown.patch.txt): the most that each of the five limits may be, signed by the operator and never above CEILINGS. {} if
    there is no valid signature; the reason is not needed there, because then nothing trades."""
    from bot import operator_approval as A
    try:
        r = conn.execute("SELECT database, policy_before_sha256, after_json, approval_text, approval_signature FROM risk_limit_changes ORDER BY n DESC LIMIT 1").fetchone()
        signed = json.loads(r[2])
        A.verify(bytes(r[3]), bytes(r[4]), step=STEP, subject=subject(database=r[0], before=r[1], wanted=signed), later=True)
        return {k: min(float(signed[k]), float(CEILINGS[k])) for k in CEILINGS}
    except Exception:                                               # no table, no row, no signature, damaged: nothing is approved
        return {}


def why_not(conn: sqlite3.Connection, policy: Any) -> Optional[str]:
    """Why the paper loop may not trade with this policy, or None."""
    for name, found in (("risk_limits_not_set", limits_not_set(policy)), ("risk_limits_too_high", limits_too_high(policy))):
        if found:
            return "%s:%s" % (name, ",".join(found))
    why = why_not_signed(conn, policy)
    return "risk_limits_not_signed:" + why if why else None

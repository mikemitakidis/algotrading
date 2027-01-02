"""Test helper: an operator with a real key, made here, and what he signs. The key is thrown away; it belongs to nobody."""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

from bot import operator_approval as A

_DIR = None
_N = [0]


def key(who="operator"):
    """(path of the private key, public half)."""
    global _DIR
    if _DIR is None:
        _DIR = tempfile.mkdtemp(prefix="operator_")
        atexit.register(shutil.rmtree, _DIR, True)
    p = os.path.join(_DIR, who)
    if not os.path.exists(p):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", p], check=True, stdin=subprocess.DEVNULL)
    with open(p + ".pub") as f:
        return p, " ".join(f.read().split()[:2])


def install(test):
    """The code under test knows this operator's public key until the test ends."""
    p = mock.patch.object(A, "OPERATOR_KEY", key()[1])
    p.start()
    test.addCleanup(p.stop)


def sign(step, subject, *, who="operator", number=None, start=-5, end=60):
    """(number, text, signature). Minutes from now."""
    _N[0] += 1
    number = number or "test-%06d" % _N[0]
    at = lambda m: (datetime.now(timezone.utc) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    text = A.text(step, number, at(start), at(end), subject).encode()
    r = subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", key(who)[0], "-n", A.NAMESPACE], input=text, check=True, capture_output=True)
    return number, text, r.stdout


def starting_point(test, db, account, peak=1_000_000.0, *, data_source="ibkr_paper", currency="USD", who="operator"):
    """The signed starting point of a journal that has none yet."""
    from bot.paper_loop_d2 import risk_halt as R
    from bot.paper_loop_d2.journal import LoopJournal
    install(test)
    j = LoopJournal(db)
    number, text, sig = sign(R.STEP[R.BASELINE], R.subject(journal_id=j.journal_id, account=account, data_source=data_source, currency=currency, peak=peak, before=0), who=who)
    with j._tx() as c:
        R.add(c, R.BASELINE, at_utc="2026-01-01T00:00:00+00:00", account=account, data_source=data_source, currency=currency, peak=peak, why="test", number=number, text=text, signature=sig)


def m14_starting_point(conn, account, peak=1_000_000.0, currency="USD"):
    """The same in M14's own record (docs/research/a50_protected_changes/m14_drawdown.patch.txt). Without that patch nobody reads it."""
    from bot.paper_loop_d2 import risk_halt as R
    conn.executescript(R.M14_SCHEMA)
    number, text, sig = sign(R.M14.step[R.BASELINE], R.subject(journal_id=R.own_id(conn, R.M14), account=account, data_source="ibkr_paper", currency=currency, peak=peak, before=0))
    R.add(conn, R.BASELINE, at_utc="2026-01-01T00:00:00+00:00", account=account, data_source="ibkr_paper", currency=currency, peak=peak, why="test", number=number, text=text, signature=sig, store=R.M14)
    conn.commit()


def m14_value(conn, value=None, *, at=None, account="DU0000001"):
    """M14 has just read this value of the paper account, and its row of today knows it. The test has to ``install`` the operator's key."""
    from datetime import datetime as now_of_the_test                     # some tests fix the clock
    from bot.paper_loop_d2 import risk_halt as R, stop_witness as W
    at = at or now_of_the_test.now(timezone.utc).isoformat()
    conn.executescript(R.M14_SCHEMA)
    have = R.events(conn, account, "ibkr_paper", R.M14)
    value = value or (have[-1]["peak"] if have else 100_000.0)
    if not have:
        m14_starting_point(conn, account, value)
    conn.execute("INSERT OR REPLACE INTO m14_equity_readings VALUES (?,?,?,?,?,?)", ("m14|" + at, at, account, value, "USD", "ibkr_paper"))
    conn.execute("UPDATE daily_state_per_broker SET lifecycle_json=json_set(lifecycle_json, '$.exposure_latest_reading.account_equity_as_of_utc', ?) WHERE broker_scope='ibkr_paper'", (at,))
    conn.commit()
    f = conn.execute("PRAGMA database_list").fetchone()[2]
    if f:
        W.save(conn, W.place(f), stopped=False, peak=value, store=R.M14, checked=True)


def highest_limits(conn):
    """For tests about something else: the operator has signed the highest limits this program accepts. Only if M14 itself asks for it
    (m14_drawdown.patch.txt) and nothing is signed yet. The test has to ``install`` the operator's key."""
    from bot.paper_loop_d2 import limits as L
    from bot.risk_authority import engine as E
    conn.executescript(L.SCHEMA)
    if hasattr(E, "LIMITS_SIGNED_SCOPES") and not conn.execute("SELECT 1 FROM risk_limit_changes").fetchone():
        _limits_row(conn, dict(L.CEILINGS))


def _limits_row(conn, want):
    from bot.paper_loop_d2 import limits as L
    number, text, sig = sign(L.STEP, L.subject(database="/test/signals.db", before="none", wanted=want))
    conn.execute("INSERT INTO risk_limit_changes (changed_at_utc, database, policy_before_sha256, before_json, after_json, approval_number, approval_text, approval_signature) VALUES ('t', '/test/signals.db', 'none', '{}', ?, ?, ?, ?)",
                 (json.dumps(want), number, text, sig))
    conn.commit()


def signed_limits(test, conn, policy=None):
    """The operator has signed the limits that ``policy`` (default: the stored one) has."""
    from bot.broker_allocation import load_policy
    from bot.paper_loop_d2 import limits as L
    install(test)
    want = L.values(policy or load_policy(conn))
    if L.limits_not_set(policy or load_policy(conn)):
        return                                            # nobody signs that
    conn.executescript(L.SCHEMA)
    _limits_row(conn, want)


def approval_file(test, printed, *, who="operator", start=-5, end=60, change=None):
    """What the operator does: he signs the text that the tool prints (``printed(number, from, until)``). None if it prints none."""
    _N[0] += 1
    at = lambda m: (datetime.now(timezone.utc) + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    text = printed("test-%06d" % _N[0], at(start), at(end))
    if text is None:
        return None
    d = tempfile.mkdtemp(prefix="approval_")
    test.addCleanup(shutil.rmtree, d, True)
    p = os.path.join(d, "approval.txt")
    with open(p, "w") as f:
        f.write(text)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", key(who)[0], "-n", A.NAMESPACE, p], check=True, stdin=subprocess.DEVNULL, capture_output=True)
    if change:
        with open(p, "w") as f:
            f.write(change(text))
    return p

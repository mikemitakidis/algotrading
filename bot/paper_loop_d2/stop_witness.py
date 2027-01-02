"""What the loop's journal (or M14's database) said last, kept OUTSIDE it. An older copy put back in its place is found at once.

The file lies beside the database as ``<database>.witness``, or, for the real databases in data/, in /var/lib/algo-trader/stop_witness. The backup tool
does not copy it, so a restored database meets the witness of what it has forgotten. It holds checksums, times and two amounts; no account.

``why_not_latest`` compares. The database must CONTAIN the state of the witness: the same id, the same events up to there, the same reading at that
place, no fewer orders. More is normal: the witness is written after the database, and a crash can come between.

  missing      the database has readings of a real account, but no witness exists
  unreadable   the witness cannot be read or is not in the expected form
  other        it belongs to another database (the journal was replaced by a new one)
  older        the database does not have what was there last

Each of these becomes a HALT in the database itself (journal.record_equity). Only then is the witness written anew; the old one is kept in
``.history``. What this cannot see: the whole server put back to an earlier day, database and witness together. Then the operator has to
stop it by hand first (runbook).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, Optional

from bot.paper_loop_d2 import risk_halt as R
from bot.paper_loop_d2.broker_port import DATA_SOURCE_SIMULATED

DATA = Path(__file__).resolve().parents[2] / "data"
STATE = Path("/var/lib/algo-trader/stop_witness")
NOT_LATEST = "journal_not_the_latest"
KEYS = {"id", "events", "events_sha256", "reading", "reading_sha256", "orders", "orders_until", "stopped", "peak"}


def place(db: Any) -> Path:
    p = Path(db).resolve()
    return STATE / (p.name + ".json") if p.parent == DATA else p.with_name(p.name + ".witness")


def _sha(rows: Any) -> str:
    h = hashlib.sha256()
    for r in rows:
        h.update(repr(tuple(r)).encode("utf-8", "surrogatepass"))
    return h.hexdigest()


def _events(c: Any, store: R.Store, until: int) -> str:
    return _sha(c.execute("SELECT n, at_utc, kind, account, data_source, currency, peak, value, why, after_snapshot, approval_number FROM %s WHERE n<=? ORDER BY n" % store.events, (until,)))


def _reading(c: Any, store: R.Store, rowid: int) -> str:
    return _sha(c.execute("SELECT snapshot_id, as_of_utc, net_liquidation, currency FROM %s WHERE rowid=?" % store.readings, (rowid,)))


def _orders(c: Any, store: R.Store) -> tuple:
    return tuple(c.execute("SELECT COUNT(*), COALESCE(MAX(updated_at_utc), '') FROM loop_orders").fetchone()) if store is R.LOOP else (0, "")


def read(path: Path) -> Optional[Dict[str, Any]]:
    """None = there is none. Raises ValueError for one that cannot be used."""
    try:
        w = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError(type(exc).__name__) from None
    if not isinstance(w, dict) or set(w) != KEYS or not all(isinstance(w[k], int) and not isinstance(w[k], bool) for k in ("events", "reading", "orders")):
        raise ValueError("form")
    return w


def why_not_latest(c: Any, path: Path, store: R.Store = R.LOOP) -> Optional[str]:
    try:
        w = read(path)
    except ValueError:
        return "unreadable"
    if w is None:
        real = c.execute("SELECT 1 FROM %s WHERE data_source<>? LIMIT 1" % store.readings, (DATA_SOURCE_SIMULATED,)).fetchone()
        return "missing" if real else None
    if w["id"] != R.own_id(c, store):
        return "other"
    n, until = _orders(c, store)
    same = _events(c, store, w["events"]) == w["events_sha256"] and _reading(c, store, w["reading"]) == w["reading_sha256"] and n >= w["orders"] and until >= w["orders_until"]
    return None if same else "older"


def halt_text(why: str, path: Path) -> Dict[str, Any]:
    """What the HALT says: why, and what was known last. ``peak`` only if trading was not stopped then."""
    try:
        w = read(path) or {}
    except ValueError:
        w = {}
    was = "state_unknown" if not w else "it_was_stopped" if w["stopped"] else "it_was_running"
    return dict(why="%s:%s:%s" % (NOT_LATEST, why, was), peak=w.get("peak") if w and not w["stopped"] else None)


def _write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".new")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    d = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(d)
    finally:
        os.close(d)


def save(c: Any, path: Path, *, stopped: bool, peak: Optional[float], store: R.Store = R.LOOP, checked: bool = False, keep_old: bool = False) -> None:
    """The present state. Without ``checked`` only if the database contains the old witness: a wrong or lost one is never repaired in silence.
    ``checked``: the caller has compared before he wrote; ``keep_old``: and has written the HALT about it."""
    if not checked and (not path.exists() or why_not_latest(c, path, store)):
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if keep_old and path.exists():
        with os.fdopen(os.open(path.with_name(path.name + ".history"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") as f:
            f.write(path.read_bytes()[:10000] + b"\n")
            f.flush()
            os.fsync(f.fileno())
    n = int(c.execute("SELECT COALESCE(MAX(n), 0) FROM %s" % store.events).fetchone()[0])
    last = R.last_snapshot(c, store)
    orders, until = _orders(c, store)
    _write(path, json.dumps({"id": R.own_id(c, store), "events": n, "events_sha256": _events(c, store, n), "reading": last, "reading_sha256": _reading(c, store, last),
                             "orders": orders, "orders_until": until, "stopped": bool(stopped), "peak": peak}, sort_keys=True))

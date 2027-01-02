"""tools/paper_loop/paper_live_isolation.py — M22 C02: proof that LIVE trading is unreachable.

  venv/bin/python3 -I -B tools/paper_loop/paper_live_isolation.py check
      READ-ONLY. Run it before P4 and on every activation day. Each line is one independent
      condition; every one must hold. A condition that cannot be read does not hold.
  ... preview-routing
      READ-ONLY. Every value of the complete stored policy that restrict-routing would change, before -> after.
  C02_APPROVAL_REF='<Issue #3 approval URL>' venv/bin/python3 -I -B \\
      tools/paper_loop/paper_live_isolation.py restrict-routing
      Changes ONE thing in the stored broker policy: routing allows only `paper` and
      `ibkr_paper`, with no other route. Caps, kill switches and lanes are not changed. The
      previous policy is saved next to the database first (mode 0600). Prints the complete before -> after record.
  ... restore-routing                 SWITCHED OFF (A50-13). It could bring a live route back, and the address of a comment proves no approval.
      It stays off until the way in which the operator approves it has been reviewed.
The change is a database write on the VPS: it needs its own approval, after the preview has been seen. It can only take routes away.

Prints yes/no, fixed words and the changed routing values: never a value from .env, an account or a policy amount.
Exit 0 = isolated / done; 1 = NOT isolated; 2 = refused or failed (nothing changed).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

PAPER_ONLY = ("paper", "ibkr_paper")
LIVE_PORTS = {4001, 7496}
APPROVAL = r"https://github\.com/mikemitakidis/algotrading/issues/3#issuecomment-[0-9]+"
# Every setting that takes part in a LIVE path, with the values that keep it off.
_OFF = ("", "0", "false", "no", "off")
ENV_RULES: Tuple[Tuple[str, Callable[[str], bool]], ...] = (
    ("BROKER", lambda v: v in ("", "paper", "ibkr", "ibkr_paper", "etoro_paper")),
    ("IBKR_LIVE_CONFIRMED", lambda v: v in _OFF),
    ("IBKR_LIVE_ACCOUNT", lambda v: v == ""),
    ("IBKR_PORT", lambda v: v in ("", "4002")),
    ("ETORO_LIVE_ENABLED", lambda v: v in _OFF),
    ("ETORO_ROUTING_LIVE_ENABLED", lambda v: v in _OFF),
)


def read_env(path: str) -> Dict[str, Set[str]]:
    """name -> every value assigned to it (a later duplicate must not hide an earlier one)."""
    out: Dict[str, Set[str]] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m:
                v = re.sub(r"\s+#.*$", "", m.group(2)).strip().strip("'\"").strip()
                out.setdefault(m.group(1), set()).add(v)
    return out


def listening_ports(paths: Tuple[str, ...] = ("/proc/net/tcp", "/proc/net/tcp6")) -> Set[int]:
    out: Set[int] = set()
    for p in paths:
        with open(p) as f:
            for l in f.readlines()[1:]:
                c = l.split()
                if c[3] == "0A":
                    out.add(int(c[1].rsplit(":", 1)[1], 16))
    return out


def policy_checks(policy: Any) -> List[Tuple[str, bool]]:
    p = policy if isinstance(policy, dict) else {}

    def block(name: str) -> dict:
        return p[name] if isinstance(p.get(name), dict) else {}
    r = block("routing")
    allowed, routes = r.get("allowed_brokers"), r.get("route_overrides")
    return [
        ("the broker policy is stored and readable", bool(p)),
        ("only paper brokers are allowed", isinstance(allowed, list) and bool(allowed)
         and all(isinstance(b, str) and b in PAPER_ONLY for b in allowed)),
        ("no route leads elsewhere", isinstance(routes, dict) and all(v in PAPER_ONLY for v in routes.values())
         and r.get("default_broker") in PAPER_ONLY),
        ("the IBKR LIVE lane is off", block("ibkr_live").get("auto_trading_enabled", False) is False),
        ("the shared IBKR flag is off", block("ibkr").get("auto_trading_enabled") is False),
        ("eToro is off", block("etoro").get("auto_trading_enabled") is False and r.get("etoro_live_enabled") is False),
    ]


def checks(*, env: Optional[Mapping[str, Set[str]]], process_env: Mapping[str, str], policy: Any,
           ports: Optional[Set[int]], health: Any) -> List[Tuple[str, bool]]:
    out: List[Tuple[str, bool]] = [("the settings file is readable", env is not None)]
    for name, ok in ENV_RULES:
        values = set((env or {}).get(name, set())) | ({process_env[name]} if name in process_env else set())
        out.append(("%s keeps LIVE off" % name, env is not None and all(ok(v.strip().lower()) for v in values)))
    out += policy_checks(policy)
    out.append(("no LIVE port is listening", ports is not None and not ports & LIVE_PORTS))
    h = health if isinstance(health, dict) else {}
    out.append(("the gateway is set up for paper", h.get("mode") == "paper" and h.get("expected_port") == 4002))
    from bot.brokers.ibkr_broker import PAPER_PORT
    from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT
    out.append(("the paper loop is fixed to a paper account and port",
                int(PAPER_PORT) == 4002 and re.fullmatch(r"D[A-Z]+\d+", EXPECTED_PAPER_ACCOUNT) is not None))
    return out


def stored_policy(db: str) -> Any:
    """The policy exactly as stored (no default), read-only."""
    from bot.broker_allocation import POLICY_KEY
    c = sqlite3.connect("file:%s?mode=ro" % str(db).replace("%", "%25").replace("?", "%3f").replace("#", "%23"), uri=True)
    try:
        row = c.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
    finally:
        c.close()
    return json.loads(row[0]) if row else None


def _try(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except Exception:
        return None                      # unreadable: the condition does not hold


def write_routing(db: str, change: Callable[[dict], dict]) -> Tuple[dict, dict]:
    """Replace the routing block in one transaction; nothing else may differ."""
    from bot.broker_allocation import POLICY_KEY, validate_policy
    c = sqlite3.connect(db, timeout=10, isolation_level=None)
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            row = c.execute("SELECT value FROM portfolio_risk_state WHERE key=?", (POLICY_KEY,)).fetchone()
            if not row:
                raise ValueError("no stored policy")
            old = json.loads(row[0])
            new = dict(old, routing=change(old))
            if not validate_policy(new).ok:
                raise ValueError("the changed policy is not valid")
            c.execute("UPDATE portfolio_risk_state SET value=?, updated_at=? WHERE key=?",
                      (json.dumps(new, sort_keys=True), datetime.now(timezone.utc).isoformat(), POLICY_KEY))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
    finally:
        c.close()
    return old, new


def paper_routing(old: dict) -> dict:
    """The routing block that allows paper only. Every other key of the block stays."""
    return dict(old["routing"], default_broker="paper", route_overrides={}, allowed_brokers=list(PAPER_ONLY), etoro_live_enabled=False)


def differences(old: Any, new: Any, path: str = "") -> List[str]:
    """Every value that differs between two policies, with its full path: the complete before/after record of a change."""
    if isinstance(old, dict) and isinstance(new, dict):
        return [line for k in sorted(set(old) | set(new)) for line in
                (differences(old[k], new[k], path + "." + k if path else k) if k in old and k in new else
                 ["%s: %s -> %s" % (path + "." + k if path else k, json.dumps(old[k], sort_keys=True) if k in old else "(absent)",
                                    json.dumps(new[k], sort_keys=True) if k in new else "(absent)")])]
    return [] if json.dumps(old, sort_keys=True) == json.dumps(new, sort_keys=True) else [
        "%s: %s -> %s" % (path, json.dumps(old, sort_keys=True), json.dumps(new, sort_keys=True))]


def show(old: dict, new: dict) -> None:
    d = differences(old, new)
    print("changed values in the complete stored policy: %d" % len(d))
    for line in d:
        print("  " + line)


def main(argv: Optional[List[str]] = None, *, app: Path = REPO, ports: Callable[[], Set[int]] = listening_ports,
         health: Optional[Callable[[], Any]] = None, process_env: Optional[Mapping[str, str]] = None) -> int:
    ap = argparse.ArgumentParser(description="paper/live isolation")
    ap.add_argument("action", choices=("check", "preview-routing", "restrict-routing", "restore-routing"))
    ap.add_argument("file", nargs="?")
    args = ap.parse_args(argv)
    pe = os.environ if process_env is None else process_env
    db = str(app / "data" / "signals.db")
    if args.action == "check":
        if health is None:
            from bot.gateway_health import assemble_health as health
        rs = checks(env=_try(lambda: read_env(str(app / ".env"))), process_env=pe, policy=_try(lambda: stored_policy(db)),
                    ports=_try(ports), health=_try(health))
        for what, ok in rs:
            print("  %-8s %s" % ("ok" if ok else "NOT MET", what))
        bad = sum(not ok for _, ok in rs)
        print("ISOLATED: LIVE trading is unreachable (%d conditions). Nothing was changed." % len(rs) if not bad else
              "NOT ISOLATED: %d of %d conditions are not met. Do not activate. Nothing was changed." % (bad, len(rs)))
        return 1 if bad else 0
    if args.action == "preview-routing":
        try:
            old = stored_policy(db)
            show(old, dict(old, routing=paper_routing(old)))
            print("PREVIEW of restrict-routing. Nothing was changed.")
            return 0
        except Exception as e:
            print("FAILED (%s): the stored policy could not be read. Nothing was changed." % type(e).__name__)
            return 2
    if args.action == "restore-routing":
        print("REFUSED: restore-routing is switched off (A50-13). Nothing was changed.")
        return 2
    if not re.fullmatch(APPROVAL, pe.get("C02_APPROVAL_REF", "")):
        print("REFUSED: C02_APPROVAL_REF must be the Issue #3 approval comment. Nothing was changed.")
        return 2
    try:
        before = stored_policy(db)
        keep = Path(db).parent / ("broker_policy_before_%s.json" % datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
        fd = os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(before, f, sort_keys=True)
        old, new = write_routing(db, paper_routing)
        assert old == before and {k: v for k, v in old.items() if k != "routing"} == {k: v for k, v in new.items() if k != "routing"}
        show(old, new)
        print("DONE: only paper and ibkr_paper are allowed; nothing else changed. Previous policy: data/%s. Run check." % keep.name)
        return 0
    except Exception as e:
        print("FAILED (%s): run check to see the state" % type(e).__name__)
        return 2


if __name__ == "__main__":
    sys.exit(main())

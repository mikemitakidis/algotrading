#!/usr/bin/env python3
"""IBKR PAPER phase P2: is the paper account free of short positions and of working orders? READ-ONLY, but it connects to the gateway.

NOT APPROVED, NEVER RUN. Why it exists: M14 subtracts the value of a short position from the capital in use
(docs/research/m14_short_exposure/README.md). Until that is corrected, the paper gateway may be ACCEPTED only if this check ends with 0.

1. APPROVAL. A text signed by the operator, for exactly this file and ``operator_approval.py``, once (see there). The address of a
   GitHub comment is no approval. Without the operator's key and signature nothing is connected.
2. NOBODY SENDS. The bot and the paper loop are switched off, before and after.
3. THE ACCOUNT. Working orders of all programs and people, positions, orders again, positions again. All four must fit together: a
   position or an order that comes or goes meanwhile gives UNKNOWN. Positions come from the existing reader (``readonly=True``, paper
   port, paper mode, both lists of the broker must agree), and the raw rows are judged here too, because that reader skips a row it
   cannot understand. The gateway must name exactly one account, a paper account: an empty account shows no rows, and no rows would fit every account.
   ANY working order stops the acceptance. A sell order can become a short position, and before day 1 no order has a reason to be there.
Everything that is not proven is UNKNOWN.
OUTPUT: counts and yes/no. No account number, no symbol, no quantity, no text of an error.
Exit 0 = proven for this moment; 3 = short position; 4 = working orders; 2 = unknown or refused. ONLY 0 ALLOWS THE ACCEPTANCE.
It proves one moment. Whatever is started on the strength of it starts within MINUTES; and nobody trades in the account until then. It is
repeated, each time with a new approval, before the first supervised trade and before day 1.
"""
import hashlib
import importlib.util
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

APP = "/opt/algo-trader"
HERE = os.path.dirname(os.path.realpath(__file__))
APPROVAL = "PAPER_SHORT_CHECK_APPROVAL"                  # the path of the signed text
USED = "/root/algo-trader-evidence/approvals_used"
OK, SHORT, ORDERS, UNKNOWN = 0, 3, 4, 2
MINUTES = 10
CLIENT_ID = 19                                          # 11/12 bot, 15 exposure, 16 P&L, 17 monitor, 18 loop
SENDERS = ("algo-trader.service", "algo-paper-loop.service", "algo-paper-loop.timer")


def approval_module():
    spec = importlib.util.spec_from_file_location("_operator_approval", os.path.join(HERE, "operator_approval.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def subject():
    """What the approval must be for: exactly these two files."""
    out = {"account": "ibkr_paper"}
    for name in ("paper_short_check.py", "operator_approval.py"):
        with open(os.path.join(HERE, name), "rb") as f:
            out["sha256-" + name] = hashlib.sha256(f.read()).hexdigest()
    return out


def senders_are_off():
    """True only if systemd says of every program that could send an order: not running, not starting, or not installed."""
    for unit in SENDERS:
        r = subprocess.run(["systemctl", "show", unit, "--property=LoadState", "--property=ActiveState"], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        got = sorted(r.stdout.split())
        if r.returncode != 0 or got not in (["ActiveState=inactive", "LoadState=loaded"], ["ActiveState=inactive", "LoadState=not-found"]):
            return False
    return True


def rows(items):
    """{contract number: signed quantity} and what is wrong with the list."""
    out, wrong = {}, []
    for it in items:
        n, q = getattr(getattr(it, "contract", None), "conId", None), getattr(it, "position", None)
        if type(n) is not int or n <= 0 or isinstance(q, bool) or not isinstance(q, (int, float)) or not math.isfinite(q):
            wrong.append("a row without contract number or quantity")
        elif n in out:
            wrong.append("a contract listed twice")
        else:
            out[n] = float(q)
    return out, wrong


def orders_of_gateway(*, host, port, connect_timeout, api_timeout, **_):
    """(accounts of this gateway, working orders of all programs and people). Read-only, connected only for this question."""
    from ib_insync import IB
    ib = IB()
    try:
        ib.RequestTimeout = api_timeout                 # otherwise a question without an answer waits for ever
        ib.connect(host, port, clientId=CLIENT_ID, readonly=True, timeout=connect_timeout)
        names, orders = list(ib.managedAccounts()), ib.reqAllOpenOrders()          # comes back only when the broker has said that the list is complete
        return names, list(orders) if isinstance(orders, (list, tuple)) and ib.isConnected() is True else None
    finally:
        ib.disconnect()


def side_of(trade):
    return getattr(getattr(trade, "order", None), "action", None)


def judge(raw, via_reader, looks, again):
    """``raw``/``again``: both position lists of the broker, first and second reading. ``via_reader``: what the existing reader made of the
    first. ``looks``: two times (accounts, working orders). Returns (exit code, lines)."""
    good = [r for r in (raw, again) if isinstance(r, dict) and r.get("snapshot_ready") is True and isinstance(r.get("portfolio_items"), list) and isinstance(r.get("position_records"), list)]
    lists, wrong, accounts = [], [], set()
    for r in good:
        for items in (r["portfolio_items"], r["position_records"]):
            got, bad = rows(items)
            lists.append({n: q for n, q in got.items() if q})
            wrong += bad
            accounts |= {str(getattr(it, "account", "") or "") for it in items}
    if len(good) != 2 or not isinstance(via_reader, list):
        wrong.append("the account could not be read completely")
    elif len(via_reader) != len(raw["portfolio_items"]) or any(not isinstance(p, dict) or p.get("side") not in ("long", "short") for p in via_reader):
        wrong.append("the reader and the raw rows differ")
    if any(x != lists[0] for x in lists):
        wrong.append("the lists of positions differ, or a position changed meanwhile")
    names = [n for n, _ in looks]
    if len(looks) != 2 or names[0] != names[1] or not isinstance(names[0], list) or len(names[0]) != 1 or not isinstance(names[0][0], str) or not re.fullmatch(r"D[A-Z]\d+", names[0][0], re.A):
        wrong.append("the gateway is not signed in to exactly one paper account")
    elif accounts - {names[0][0]}:
        wrong.append("a row belongs to another account")
    orders = [o for _, o in looks]
    if len(orders) != 2 or any(o is None for o in orders):
        wrong.append("the working orders could not be read completely")
    most = max((o for o in orders if o is not None), key=len, default=[])
    shorts = {n for x in lists for n, q in x.items() if q < 0}
    lines = ["positions: %d" % max((len(x) for x in lists), default=0), "short positions: %d" % len(shorts),
             "working orders: %d, of them to sell or unclear: %d" % (len(most), len([o for o in most if side_of(o) != "BUY"]))] + sorted(set(wrong))
    if shorts or isinstance(via_reader, list) and any(isinstance(p, dict) and p.get("side") == "short" for p in via_reader):
        return SHORT, lines
    return (UNKNOWN if wrong else ORDERS if most else OK), lines


def check(make_reader, session, look, off):
    """``session``: the function that reads the positions. ``look``: the one that reads the orders. ``off``: is every sender off?"""
    looks, kept, reason, via_reader, again = [], [], [], None, None

    def once(**kw):
        looks.append(look(**kw))
        kept.append((session(**kw), kw))
        return kept[-1][0]
    try:
        if off() is not True:
            return UNKNOWN, ["a program that can send orders is not switched off. Nothing was connected"]
        via_reader = make_reader(ib_session_factory=once)()
        if len(kept) != 1:
            return UNKNOWN, ["the account was not read exactly once"]
        looks.append(look(**kept[0][1]))
        again = session(**kept[0][1])
        if off() is not True:
            reason.append("a program that can send orders was started meanwhile")
    except Exception as exc:
        # The reader refuses if its two lists differ. A short that is visible anyway must still be reported as one.
        reason.append("the reading broke off: %s" % type(exc).__name__)
    code, lines = judge(kept[0][0] if kept else None, via_reader, looks, again)
    return (UNKNOWN if reason and code != SHORT else code), reason + lines


def main():
    start = datetime.now(timezone.utc)
    print("== Paper account: short positions and working orders (read-only) %s UTC" % start.strftime("%Y-%m-%d %H:%M:%S"))
    try:
        a = approval_module()
        number = a.check(os.environ.get(APPROVAL, ""), step="paper_short_check", subject=subject())
        a.use_once(USED, number)
    except Exception as exc:
        print("  REFUSED: %s. Nothing was connected." % (exc if type(exc).__name__ == "NotApproved" else type(exc).__name__))
        return UNKNOWN
    print("  approval %s: signed by the operator for exactly these files, now used" % number)
    sys.path.insert(0, APP)
    try:
        from bot.risk_authority import ibkr_paper_reader as r
        code, lines = check(r.make_ibkr_paper_positions_reader, r._read_portfolio_via_ib, orders_of_gateway, senders_are_off)
    except Exception as exc:
        code, lines = UNKNOWN, ["could not run: %s" % type(exc).__name__]
    for line in lines:
        print("  " + line)
    until = (datetime.now(timezone.utc) + timedelta(minutes=MINUTES)).strftime("%H:%M UTC")
    print("  RESULT: " + {OK: "NO SHORT POSITION AND NO WORKING ORDER. As far as this check is concerned the gateway may be accepted, until %s and only if nobody trades in the account." % until,
                          SHORT: "SHORT POSITION FOUND. DO NOT ACCEPT THE GATEWAY.", ORDERS: "WORKING ORDERS FOUND. DO NOT ACCEPT THE GATEWAY.", UNKNOWN: "UNKNOWN. DO NOT ACCEPT THE GATEWAY."}[code])
    return code


if __name__ == "__main__":
    sys.exit(main())

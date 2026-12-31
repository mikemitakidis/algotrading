#!/usr/bin/env python3
"""IBKR PAPER phase P2: does the paper account hold a short position? READ-ONLY, but it connects to the paper gateway.

NOT APPROVED. It needs the operator's approval of its own, after the approved start of the gateway.

Why: M14 subtracts the value of a short position from the capital in use (docs/research/m14_short_exposure/README.md). Until that
is corrected, the paper gateway may be ACCEPTED only if this check says: NO SHORT POSITION.

It uses the existing reader for the paper account (``readonly=True``, paper port, paper mode, both lists of the broker must agree)
and looks at the raw rows itself, because that reader skips a row it cannot understand. Everything that is not proven is UNKNOWN:
a reader that fails, a row without contract number or quantity, two lists that differ, a gateway that does not name exactly one
paper account. That name is asked for separately: an account without positions shows no rows, and no rows would fit every account.
OUTPUT: counts and yes/no. No account number, no symbol, no quantity, no text of an error.
Exit 0 = proven: no short position at this moment; 3 = there is one; 2 = unknown. ONLY 0 ALLOWS THE ACCEPTANCE.
It says nothing about working orders, and nothing about later: repeat it before the first supervised trade and before day 1.
"""
import math
import os
import re
import sys
from datetime import datetime, timezone

APP = "/opt/algo-trader"
APPROVAL = "PAPER_SHORT_CHECK_APPROVAL"
OK, SHORT, UNKNOWN = 0, 3, 2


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


def accounts_of_gateway(*, host, port, client_id, connect_timeout, api_timeout):
    """The accounts that this gateway is signed in to. Read-only, and connected only for this question."""
    from ib_insync import IB
    ib = IB()
    try:
        ib.connect(host, port, clientId=client_id, readonly=True, timeout=connect_timeout)
        return list(ib.managedAccounts())
    finally:
        ib.disconnect()


def judge(raw, via_reader, names):
    """``raw``: both lists of the broker. ``via_reader``: what the existing reader made of them. ``names``: accounts of the gateway. Returns (exit code, lines)."""
    if not isinstance(raw, dict) or raw.get("snapshot_ready") is not True or not isinstance(raw.get("portfolio_items"), list) or not isinstance(raw.get("position_records"), list) \
            or not isinstance(via_reader, list):
        return UNKNOWN, ["the account could not be read completely"]
    a, wrong_a = rows(raw["portfolio_items"])
    b, wrong_b = rows(raw["position_records"])
    wrong = wrong_a + wrong_b
    accounts = {str(getattr(it, "account", "") or "") for it in raw["portfolio_items"] + raw["position_records"]}
    if not isinstance(names, list) or len(names) != 1 or not isinstance(names[0], str) or not re.fullmatch(r"D[A-Z]\d+", names[0], re.A):
        wrong.append("the gateway is not signed in to exactly one paper account")
    elif accounts - {names[0]}:
        wrong.append("a row belongs to another account")
    if {n: q for n, q in a.items() if q} != {n: q for n, q in b.items() if q}:
        wrong.append("the two lists of the broker differ")
    if len(via_reader) != len(raw["portfolio_items"]) or any(not isinstance(p, dict) or p.get("side") not in ("long", "short") for p in via_reader):
        wrong.append("the reader and the raw rows differ")
    shorts = {n for x in (a, b) for n, q in x.items() if q < 0}
    lines = ["positions: %d" % len([q for q in b.values() if q]), "short positions: %d" % len(shorts)] + sorted(set(wrong))
    if shorts or any(isinstance(p, dict) and p.get("side") == "short" for p in via_reader):
        return SHORT, lines
    return (UNKNOWN if wrong else OK), lines


def check(make_reader, session, accounts):
    """``session``: the function that talks to the broker. Its answer is kept, so that the raw rows can be judged too."""
    kept, names = [], []

    def once(**kw):
        names[:] = accounts(**kw)
        kept.append(session(**kw))
        return kept[-1]
    try:
        via_reader = make_reader(ib_session_factory=once)()
        if len(kept) != 1:
            return UNKNOWN, ["the account was not read exactly once"]
        return judge(kept[0], via_reader, names)
    except Exception as exc:
        # The reader refuses if its two lists differ. A short that is visible anyway must still be reported as one.
        code, lines = judge(kept[0], [], names) if len(kept) == 1 else (UNKNOWN, [])
        return (SHORT if code == SHORT else UNKNOWN), ["the reader refused: %s" % type(exc).__name__] + lines


def main():
    print("== Paper account: short positions (read-only) %s UTC" % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
    if not re.fullmatch(r"https://github\.com/mikemitakidis/algotrading/issues/\d+#issuecomment-\d+", os.environ.get(APPROVAL, ""), re.A):
        print("  REFUSED: %s must name the comment with the operator's approval. Nothing was connected." % APPROVAL)
        return UNKNOWN
    sys.path.insert(0, APP)
    try:
        from bot.risk_authority import ibkr_paper_reader as r
        code, lines = check(r.make_ibkr_paper_positions_reader, r._read_portfolio_via_ib, accounts_of_gateway)
    except Exception as exc:
        code, lines = UNKNOWN, ["could not run: %s" % type(exc).__name__]
    for line in lines:
        print("  " + line)
    print("  RESULT: " + {OK: "NO SHORT POSITION. The gateway may be accepted, as far as this check is concerned.", SHORT: "SHORT POSITION FOUND. DO NOT ACCEPT THE GATEWAY.",
                          UNKNOWN: "UNKNOWN. DO NOT ACCEPT THE GATEWAY."}[code])
    return code


if __name__ == "__main__":
    sys.exit(main())

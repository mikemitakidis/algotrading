"""tools/monitoring/run_checks.py — M21 PR-d (BLK-5): read-only paper-loop monitoring run.

One run = one round of the WP10 checks plus the PR-d risk-data check, applied to the
persistent alarm state machine (bot.monitoring.alarms.Monitor). Intended to be run by
algo-paper-monitor.timer every 5 minutes; installed DISABLED (see
infra/systemd/install_paper_units.sh).

Inputs (all read-only):
  * the loop journal (SQLite ``mode=ro``);
  * gateway health (bot.gateway_health.assemble_health: systemctl / port probe / log tail);
  * the market clock (the same trusted D1 Alpaca source the loop uses; GET only);
  * the data states the loop saved with its newest scan (its own journal), for the
    WP10 data-freshness check; ``--observations FILE`` replaces them;
  * with ``--broker-orders``: the paper account's working orders, over a separate
    READ-ONLY connection (tools/monitoring/broker_orders_reader.py). Without the flag
    nothing connects to the broker and the broker half of the duplicate check is
    reported as UNKNOWN / CRITICAL / NOT_EVALUATED.

  * with ``--m14-stop``: M14's own record of the permanent stop in signals.db; UNKNOWN until M14's drawdown protection is installed;
  * with ``--host-checks``: free disk space, and age and completeness of the backups.

Writes ONLY the alarm database (``--alarms-db``) and the log (``--log``); LogSink only,
no messaging. Never places, changes or cancels an order.

The duplicate check is reported as two results: ``duplicate_orders_journal`` and
``duplicate_orders_broker``. ``coverage_complete`` is true only when every check could be
evaluated in this run.

Exit codes: 0 no open alarm and complete coverage; 1 at least one open alarm (ACTIVE or CLEARED_PENDING_ACK) or incomplete
coverage; 2 the run itself failed (nothing evaluated).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

log = logging.getLogger("paper_monitor")

DEFAULT_JOURNAL = REPO / "data" / "paper_lifecycles.db"
DEFAULT_ALARMS = REPO / "data" / "monitor_alarms.db"
DEFAULT_LOG = REPO / "logs" / "monitoring.log"


def market_open_now(now: datetime, market_state: Optional[Callable[[], Any]] = None
                    ) -> Optional[bool]:
    """True for a verified open session, False for a verified closed one, None when the
    clock cannot be verified (the checks then treat the market state as unknown)."""
    from bot.paper_loop_d2.risk_gate import make_market_state_provider, verify_market_open
    try:
        provider = market_state or make_market_state_provider()
        ok, why = verify_market_open(provider, now=now)
    except Exception:
        return None
    if ok is True:
        return True
    return False if why == "market_not_open:market_closed" else None


BROKER_DUPLICATES = "duplicate_orders_broker"
NOT_EVALUATED = ("NOT_EVALUATED: this run did not read the broker's open orders; "
                 "broker-side duplicate orders are unverified")


def split_duplicates(result):
    """The WP10 duplicate check needs the journal AND the broker's open orders; this
    runner reads only the journal. Report it as two results with stable names, so
    no rollup can present duplicate coverage as complete (review finding #39-1):

      * ``duplicate_orders_journal``: the journal half, accurately scoped: OK when the
        journal shows no duplicate or reused order_ref, ALARM (with the WP10 detail)
        when it does;
      * ``duplicate_orders_broker``: UNKNOWN / CRITICAL with NOT_EVALUATED here; ``collect``
        replaces it only when the broker's orders were requested.
    Any other check passes through unchanged."""
    from bot.monitoring.checks import ALARM, CheckResult, CRITICAL, OK, UNKNOWN
    if result.check != "duplicate_orders":
        return [result]
    if result.status == ALARM:
        journal = CheckResult("duplicate_orders_journal", ALARM, result.severity, result.detail)
    elif result.status == UNKNOWN and result.detail == "broker open orders unavailable":
        journal = CheckResult("duplicate_orders_journal", OK, result.severity,
                              "journal only: no duplicate or reused order_ref in the journal")
    else:
        journal = CheckResult("duplicate_orders_journal", UNKNOWN, result.severity,
                              "journal check gave an unexpected result: %s" % result.detail)
    return [journal, CheckResult(BROKER_DUPLICATES, UNKNOWN, CRITICAL, NOT_EVALUATED)]


def collect(*, journal_db: str, now: datetime, interval: timedelta,
            market_open: Optional[bool], gateway_health: Optional[Dict[str, Any]],
            observations: Optional[Dict[str, Dict[str, str]]],
            read_broker: Optional[Callable[[], Any]] = None, host: Optional[Dict[str, Any]] = None,
            signals_db: Optional[str] = None):
    """The check results for one run. ``observations=None``: use the states the loop saved
    with its newest scan; if they cannot be used, data freshness is UNKNOWN with the
    reason while the market is not verifiably closed. ``read_broker=None``: the broker's
    orders are not read (NOT_EVALUATED). ``host``: free_bytes and the state of the backups for the
    disk and backup checks; None = they are not part of this run. ``signals_db``: M14's own permanent stop is checked there too."""
    from bot.monitoring.broker_orders import BrokerOrdersUnavailable, check_broker_orders
    from bot.monitoring.data_states import read_states
    from bot.monitoring.checks import CheckResult, CRITICAL, UNKNOWN
    from bot.monitoring.probe import read_journal, run_checks
    from bot.monitoring.risk_data import M14_STOP_CHECK, check_permanent_stop, check_risk_data_blocks, read_stop
    extra: List[Any] = []
    # The broker is read BEFORE the journal (see bot.monitoring.broker_orders).
    reading, broker_why = None, ""
    if read_broker is not None:
        try:
            reading = read_broker()
        except BrokerOrdersUnavailable as e:
            broker_why = str(e)
        except Exception as e:
            broker_why = "read_failed:%s" % type(e).__name__
    if os.path.exists(journal_db):
        try:
            journal = read_journal(journal_db)
        except Exception as e:
            journal = {"cycles": [], "orders": []}
            extra.append(CheckResult("journal_readable", UNKNOWN, CRITICAL,
                                     "loop journal unreadable: %s" % type(e).__name__))
    else:
        journal = {"cycles": [], "orders": []}
    journal_ok = os.path.exists(journal_db) and not extra
    data_why = ""
    if observations is None:
        observations, data_why = read_states(journal_db, now=now,
                                             max_age=2 * interval + timedelta(minutes=2))
    results = run_checks(journal=journal, now=now, interval=interval, market_open=market_open,
                         gateway_health=gateway_health, observations=observations or {},
                         broker_open_orders=None)
    results = [x for r in results for x in split_duplicates(r)]
    if read_broker is not None:
        real = (check_broker_orders(journal["orders"], reading, now=now, unavailable=broker_why)
                if journal_ok else
                CheckResult(BROKER_DUPLICATES, UNKNOWN, CRITICAL,
                            "the loop journal is not available to compare with the broker"))
        results = [real if r.check == BROKER_DUPLICATES else r for r in results]
    if data_why:
        results = [CheckResult(r.check, r.status, r.severity, data_why)
                   if r.check == "data_freshness" and r.status == UNKNOWN else r for r in results]
    results.append(check_risk_data_blocks(journal["cycles"], market_open=market_open))
    stop = read_stop(journal_db) if os.path.exists(journal_db) else dict(error="there is no loop journal")
    results.append(check_permanent_stop(stop, now=now, market_open=market_open, max_age=2 * interval + timedelta(minutes=2)))
    if signals_db is not None:
        stop = read_stop(signals_db, m14=True) if os.path.exists(signals_db) else dict(error="there is no M14 database")
        results.append(check_permanent_stop(stop, now=now, market_open=market_open, max_age=None, name=M14_STOP_CHECK))
    if host is not None:
        from bot.monitoring.host import check_backups, check_disk
        results += [check_disk(host.get("free_bytes")), *check_backups(host.get("backups"), now)]
    return results + extra


def read_host(backups_dir: str) -> Dict[str, Any]:
    """Free space where the databases lie, and the state of the backups (None = could not be read)."""
    import shutil
    from tools.operations.backup import status
    out: Dict[str, Any] = {"free_bytes": None, "backups": None}
    try:
        out["free_bytes"] = shutil.disk_usage(str(REPO)).free
    except OSError as e:
        log.warning("disk space unavailable: %s", type(e).__name__)
    try:
        out["backups"] = status(Path(backups_dir))
    except OSError as e:
        log.warning("backup folder unavailable: %s", type(e).__name__)
    return out


def main(argv: Optional[List[str]] = None, *, now: Optional[datetime] = None,
         health: Optional[Callable[[], Dict[str, Any]]] = None,
         market_state: Optional[Callable[[], Any]] = None,
         read_broker: Optional[Callable[[], Any]] = None) -> int:
    ap = argparse.ArgumentParser(description="read-only paper-loop monitoring run")
    ap.add_argument("--journal", default=str(DEFAULT_JOURNAL))
    ap.add_argument("--alarms-db", default=str(DEFAULT_ALARMS))
    ap.add_argument("--log", default=str(DEFAULT_LOG))
    ap.add_argument("--observations", default=None)
    ap.add_argument("--broker-orders", action="store_true",
                    help="also read the paper account's working orders (read-only connection)")
    ap.add_argument("--host-checks", action="store_true", help="also check disk space and the backups")
    ap.add_argument("--backups-dir", default="/var/lib/algo-trader/backups")
    ap.add_argument("--m14-stop", action="store_true", help="also check M14's own permanent stop of the paper account")
    ap.add_argument("--signals-db", default=str(REPO / "data" / "signals.db"))
    ap.add_argument("--interval-minutes", type=int, default=15)
    args = ap.parse_args(argv)

    Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(args.log)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("ib_insync").setLevel(logging.WARNING)     # its INFO lines name the account
    try:
        from bot.monitoring.alarms import LogSink, Monitor
        t = now or datetime.now(timezone.utc)
        try:
            if health is not None:
                gh = health()
            else:
                from bot.gateway_health import assemble_health
                gh = assemble_health()
        except Exception as e:
            log.warning("gateway health unavailable: %s", type(e).__name__)
            gh = None
        observations: Optional[Dict[str, Dict[str, str]]] = None
        if args.observations:
            with open(args.observations) as f:
                observations = json.load(f)
        if args.broker_orders and read_broker is None:
            def read_broker():
                from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT
                from tools.monitoring.broker_orders_reader import BrokerOrdersReader
                return BrokerOrdersReader(expected_account=EXPECTED_PAPER_ACCOUNT).read()
        results = collect(journal_db=args.journal, now=t,
                          interval=timedelta(minutes=args.interval_minutes),
                          market_open=market_open_now(t, market_state),
                          gateway_health=gh, observations=observations,
                          read_broker=read_broker if args.broker_orders else None,
                          host=read_host(args.backups_dir) if args.host_checks else None,
                          signals_db=args.signals_db if args.m14_stop else None)
        mon = Monitor(args.alarms_db, sinks=(LogSink(),), clock=lambda: t)
        transitions = mon.evaluate(results)
        open_alarms = mon.open_alarms()
        for r in results:
            log.info("check %s %s/%s: %s", r.check, r.status, r.severity, r.detail)
        # UNKNOWN = that check has no usable evidence in this run
        not_evaluated = sorted({r.check for r in results if r.status == "UNKNOWN"})
        coverage_complete = not not_evaluated
        log.info("coverage %s; not evaluated: %s", "complete" if coverage_complete else "INCOMPLETE",
                 ",".join(not_evaluated) or "none")
        log.info("run done: %d transitions, %d open alarms", len(transitions), len(open_alarms))
        print(json.dumps({"checks": [[r.check, r.status, r.severity] for r in results],
                          "coverage_complete": coverage_complete,
                          "not_evaluated": not_evaluated,
                          "healthy": coverage_complete and not open_alarms,
                          "transitions": transitions, "open_alarms": len(open_alarms)}))
        return 0 if (coverage_complete and not open_alarms) else 1
    except Exception as e:
        log.error("monitoring run failed: %s: %s", type(e).__name__, e)
        print(json.dumps({"error": type(e).__name__}))
        return 2
    finally:
        root.removeHandler(handler)
        handler.close()


if __name__ == "__main__":
    sys.exit(main())

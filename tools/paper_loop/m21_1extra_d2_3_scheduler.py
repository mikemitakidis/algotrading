#!/usr/bin/env python3
"""M21.1extra-D2.3 — run the unattended paper learning loop.

Modes:
  --broker simulated   (default) deterministic simulated broker, synthetic
                       prices, fixture signals scored by the real M19 scoring
                       bridge. Writes ONLY under /tmp. Outcomes are tagged
                       data_source='simulated' and never count on the D3
                       dashboard. Gates are explicit always-allow stubs so the
                       loop mechanics can be exercised offline.
  --broker ibkr-paper  the real IBKR paper account via the loop's IBKR adapter
                       (orderRef on every leg, contract/account-scoped reads,
                       ownership-checked time-stop close). Requires --i-understand-this-runs-unattended-ibkr-paper-orders,
                       a time-boxed D0 authorization, an open market (D1), the
                       kill switch off and a Risk Authority allow for every
                       entry. Not exercised in this repository's tests beyond
                       its refusals; VPS verification needs explicit approval.

Scheduling: --ticks N runs N slots (sleeping until each next slot); --once
runs one tick (for a systemd timer). Nothing here installs a service.
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parents[2]
REAL_LOOP_FLAG = "--i-understand-this-runs-unattended-ibkr-paper-orders"


def _tmp_only(path: str, what: str) -> str:
    if not str(Path(path).resolve()).startswith("/tmp/"):
        raise SystemExit("simulated mode writes only under /tmp/ (%s=%s)" % (what, path))
    return path


def _simulated_parts(args):
    from bot.paper_loop_d2.sim_broker import SimulatedPaperBroker
    from tools.signal_scoring.score_rank_harness import fixture_signals
    from tools.signal_scoring.scanner_bridge import score_signal
    from bot.paper_loop_d2.candidates import candidate_from_scored_signal
    t0 = datetime.now(timezone.utc)
    signals = fixture_signals()
    base = {s["symbol"]: float(s["entry_price"]) for s in signals}

    def price_fn(symbol: str, now: datetime) -> float:
        # deterministic synthetic path: +-6% sine wave, ~1 cycle per 6 hours
        minutes = (now - t0).total_seconds() / 60.0
        return round(base.get(symbol, 100.0) * (1 + 0.06 * math.sin(minutes / 57.3)), 4)

    broker = SimulatedPaperBroker(price_fn=price_fn, clock=lambda: datetime.now(timezone.utc),
                                  state_path=_tmp_only(args.sim_state, "--sim-state"))

    def provider(now):
        out = []
        for sig in signals:
            sig = dict(sig, timestamp=now.isoformat(),          # synthetic: fresh each slot
                       entry_price=price_fn(sig["symbol"], now))
            sc = score_signal(sig)
            row = {"final_score_100": float(sc.final_score_100)}
            out.append(candidate_from_scored_signal(sig, row, strategy_prefix="fixture"))
        return out

    allow = lambda: (True, "simulated_stub_allow")          # noqa: E731
    return dict(broker=broker, d0_gate=allow, d1_gate=allow,
                kill_switch_active=lambda: False,
                risk_gate=lambda **kw: (True, "simulated_stub_allow", None),
                candidate_provider=provider)


def _scanner_provider(focus_size: int, allow_short: bool = False, ledger_writer=None,
                      shadow_store=None, context_audit=None, data_states_sink=None):
    """Real candidates (WP5 + WP6): a verified Alpaca trading calendar ->
    completed-bar scan (C01 §11: only bars proven complete at the decision
    time; no calendar -> no signals) -> observed evidence (completed daily
    bars, corporate-action record, the provider's own price basis) ->
    truthful M19 research rank -> fail-closed selection. Only candidates with
    no data-quality block are offered, ranked by research rank; M14 (the
    loop's risk gate) still decides every entry. Read-only: fetches market and
    reference data, writes nothing. The production scanner (main.py) is not
    affected: it keeps the default in-progress basis."""
    def provider(now):
        import logging
        import os
        from datetime import timedelta
        from bot.data import fetch_bars
        from bot.market_clock.calendar_feed import fetch_calendar
        from bot.providers.alpaca_corporate_actions import fetch_price_scale_actions
        from bot.scanner import scan_cycle
        from bot.scoring_truth import TruthPolicy
        from bot.scoring_truth.evidence_records import (
            calendar_fit_for_decision, session_calendar_from_rows,
        )
        from bot.universe.active_selection import get_scan_ready_symbols
        from tools.signal_scoring.completed_bars import CompletedBarPolicy, infer_hour_grid
        from tools.signal_scoring.evidence import (
            build_cycle_evidence, loop_candidates, rank_candidates, research_report,
        )
        log = logging.getLogger(__name__)
        focus = get_scan_ready_symbols()[:focus_size]
        today = now.date()
        cf = fetch_calendar(today - timedelta(days=150), today + timedelta(days=10),
                            now_utc=now)
        completion, cal = None, None
        policy = TruthPolicy(bar_basis="completed")
        if cf.ok:
            try:
                cal = session_calendar_from_rows(cf.rows, coverage_start=cf.start,
                                                 coverage_end=cf.end, source=cf.source,
                                                 fetched_at_utc=cf.fetched_at_utc)
                fit = calendar_fit_for_decision(cal, fetched_at_utc=cf.fetched_at_utc,
                                                evaluated_at=now, live=True)
                if fit.usable:
                    probe = fetch_bars(focus[:3], "5d", "1h") or {}
                    starts = [ts for df in probe.values() for ts in df.index]
                    completion = CompletedBarPolicy(cal, now,
                                                    hour_grid=infer_hour_grid(starts, cal))
                    policy = TruthPolicy(bar_basis="completed", specs=completion.specs)
            except Exception as exc:
                log.warning("[WP6] calendar unusable (%s): no completed-bar scan",
                            type(exc).__name__)
                completion = None
        config = {"strategy": "default",
                  "routing": {"etoro_min_tfs": 4, "ibkr_min_tfs": 2, "min_valid_tfs": 1},
                  "bar_basis": "completed", "bar_completion": completion}
        ledger_on = getattr(ledger_writer, "enabled", False) is True
        scan_conn = None
        if ledger_on:
            # M21 WP7: capture the scanner's own rejects (partial confluence,
            # watch only) through its flywheel hook into a throwaway in-memory
            # table; nothing is written to any production database here.
            import sqlite3
            from bot.flywheel import init_flywheel_tables
            scan_conn = sqlite3.connect(":memory:")
            init_flywheel_tables(scan_conn)
        signals, meta = scan_cycle(focus, config, conn=scan_conn, cycle_id=0)
        if data_states_sink is not None:
            # M21 A14: what data this scan used, for the monitor. Never affects the
            # candidates; if it fails, the monitor sees no fresh record and says so.
            try:
                from tools.signal_scoring.evidence import cycle_data_states
                data_states_sink(now, *cycle_data_states(focus, meta, now=now, policy=policy,
                                                         calendar=cal if completion is not None else None))
            except Exception as exc:
                log.warning("[A14] data states not saved (%s)", type(exc).__name__)
        cycle_key = "scan:%s" % now.isoformat()
        if ledger_on:
            from tools.signal_scoring.evidence import record_scanner_rejects
            scan_conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in scan_conn.execute(
                "SELECT * FROM candidate_snapshots WHERE stage != 'final_signal'")]
            record_scanner_rejects(ledger_writer, rows, cycle_key=cycle_key, now=now)
            scan_conn.close()
        ce = build_cycle_evidence(
            signals=signals, meta=meta, now_utc=now,
            fetch_daily=lambda syms: fetch_bars(syms, "6mo", "1d"),
            fetch_calendar=fetch_calendar, fetch_actions=fetch_price_scale_actions,
            provider_name=os.getenv("DATA_PROVIDER", "yfinance"), policy=policy,
            calendar_fetch=cf)
        ranked = rank_candidates(signals, ce, allow_short=allow_short)
        if ledger_on:
            from tools.signal_scoring.evidence import record_scored
            record_scored(ledger_writer, ranked, cycle_key=cycle_key, now=now)
        rep = research_report(ranked)
        log.info("[WP5] research ranking: %d selectable, %d blocked, reasons=%s",
                 rep["selectable"], rep["blocked"], rep["block_reason_counts"])
        cands, _notes = loop_candidates(ranked)
        if shadow_store is not None and completion is not None:
            # M21 WP8: templates 2-4 judge the newest completed daily bar in SHADOW.
            # Never affects the candidates above; a failure here is logged and ignored.
            try:
                from bot.templates.controls import read_active, shadow_params
                from tools.signal_scoring.template_shadow import run_template_shadow
                active = read_active(str(REPO / "data" / "template_controls.db"))      # read-only; never raises
                res = run_template_shadow(shadow_store, fetch_bars(focus, "1y", "1d") or {}, completion,
                                          now=now, params=shadow_params(active))
                log.info("[WP8] template shadow: recorded=%d already=%d skipped=%d", res["recorded"],
                         res["already_recorded"], len(res["skipped"]))
            except Exception as exc:
                log.warning("[WP8] template shadow skipped (%s)", type(exc).__name__)
        if context_audit is not None:
            # M21 E2: the point-in-time market context of this cycle, SHADOW only. Recorded after
            # the candidates are fixed: it never changes them, and any failure is logged and ignored.
            try:
                from tools.paper_loop.context_audit import CONTEXT_SYMBOLS, record_cycle
                daily = (fetch_bars(list(CONTEXT_SYMBOLS) + list(focus), "1y", "1d") or {}
                         if completion is not None else {})
                res = record_cycle(context_audit, cycle_key=cycle_key, now=now, daily_by_symbol=daily,
                                   classify=completion.classify if completion is not None else None,
                                   focus=focus, candidates=[(c.symbol, c.direction) for c in cands])
                log.info("[E2] market context shadow: recorded=%s abstain=%s unavailable=%d stale=%d",
                         res["recorded"], res["abstain"], res["unavailable"], res["stale"])
            except Exception as exc:
                log.warning("[E2] market context shadow skipped (%s)", type(exc).__name__)
        return cands
    return provider


def _template_shadow_store():
    """M21 WP8: the template shadow record, ON only with TEMPLATE_SHADOW_ENABLED=1."""
    from bot.templates.shadow import ShadowStore, shadow_enabled_from_env
    if not shadow_enabled_from_env():
        return None
    return ShadowStore(str(REPO / "data" / "template_shadow.db"))


def _context_audit():
    """M21 E2: the market-context shadow record, ON only with MARKET_CONTEXT_SHADOW_ENABLED=1."""
    from tools.paper_loop.context_audit import CycleContextAudit, enabled_from_env
    if not enabled_from_env():
        return None
    return CycleContextAudit(str(REPO / "data" / "market_context.db"),
                             events_path=str(REPO / "data" / "context_events.json"))


def _data_states_sink(journal):
    """M21 A14: save each scan's data states in the loop's own journal."""
    return lambda decided_at, states, reason: journal.record_data_states(
        decided_at, states, reason, datetime.now(timezone.utc))


def _ibkr_parts(args, journal=None):
    from tools.paper_loop.m21_1extra_a_run_once import _load_env_for_live
    _load_env_for_live()
    from bot.brokers.ibkr_broker import _get_connection_params
    from bot.paper_loop_d2.ibkr_adapter import IbkrLoopBroker
    from bot.paper_loop_d2 import make_d0_gate, make_d1_gate
    from bot.paper_loop_d2.risk_gate import (make_market_state_provider,
                                             make_risk_authority_gate)
    from bot.paper_loop_d2.central_risk import Reread, make_central
    from bot.paper_loop_d2.risk_refresh import make_paper_risk_refresher
    from bot.kill_switch import is_kill_switch_active

    host, port, _account, cid = _get_connection_params()

    def ib_factory():
        # dedicated client id for the loop; orders carry orderRef, so ownership
        # does not depend on the client id that placed them
        from ib_insync import IB
        from bot.ib_session import StartWatch
        ib = IB()
        StartWatch(ib)
        ib.connect(host, port, clientId=int(cid) + 7, readonly=False, timeout=15)
        ib.RequestTimeout = 30          # otherwise a question without an answer waits until systemd ends the run. Not before: it would also limit connect
        return ib

    broker = IbkrLoopBroker(ib_factory=ib_factory)
    signals_db = str(REPO / "data" / "signals.db")
    refresher = Reread(make_paper_risk_refresher(repo=REPO, db_path=signals_db, lock_path=str(REPO / "data" / "risk_refresh.lock")))
    # M21 WP7: candidate ledger — ON only with CANDIDATE_LEDGER_ENABLED=1 AND
    # a schema the operator has migrated (OP3); otherwise a no-op.
    from bot.candidate_ledger import CandidateLedgerWriter, ledger_enabled_from_env
    from bot.candidate_ledger.loop_sink import LoopLedger
    writer = CandidateLedgerWriter(lambda: sqlite3.connect(signals_db, timeout=10),
                                   enabled=ledger_enabled_from_env(), writer="paper_loop")
    return dict(broker=broker, d0_gate=make_d0_gate(), d1_gate=make_d1_gate(),
                kill_switch_active=is_kill_switch_active,
                # M21 PR-c: fail-closed refresh of the paper account's exposure and
                # P&L before every M14 call; M14 also enforces the reading ages.
                risk_gate=make_risk_authority_gate(
                    conn_factory=lambda: sqlite3.connect(signals_db),
                    market_state=make_market_state_provider(),
                    refresher=refresher),
                # R56-9: M14's state of the whole account, asked on every run and not only for a candidate
                central=make_central(db_path=signals_db, refresher=refresher.now),
                candidate_provider=_scanner_provider(args.focus_size, ledger_writer=writer,
                                                     shadow_store=_template_shadow_store(),
                                                     context_audit=_context_audit(),
                                                     data_states_sink=None if journal is None
                                                     else _data_states_sink(journal)),
                # reconcile verifies backfilled risk against M14 risk_decisions (read-only)
                ledger=LoopLedger(writer, m14_db=signals_db))


def main(argv: List[str] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broker", choices=("simulated", "ibkr-paper"), default="simulated")
    ap.add_argument(REAL_LOOP_FLAG, dest="confirm_real", action="store_true")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--ticks", type=int, default=1)
    ap.add_argument("--interval-minutes", type=int, default=15)
    ap.add_argument("--min-score", type=float, default=60.0)
    ap.add_argument("--focus-size", type=int, default=150)
    ap.add_argument("--db", default=None)
    ap.add_argument("--lock", default=None)
    ap.add_argument("--sim-state", default="/tmp/m21_d2_3_sim_broker.json")
    ap.add_argument("--json-out", default="/tmp/m21_d2_3_ticks.json")
    args = ap.parse_args(argv)
    _tmp_only(args.json_out, "--json-out")

    from bot.paper_loop_d2.journal import LoopJournal, default_db_path
    from bot.paper_loop_d2.scheduler import LoopConfig, PaperLearningLoop

    if args.broker == "simulated":
        db = _tmp_only(args.db or "/tmp/m21_d2_3_sim_loop.db", "--db")
        lock = _tmp_only(args.lock or "/tmp/m21_d2_3_sim_loop.lock", "--lock")
        journal = LoopJournal(db)
        parts = _simulated_parts(args)
    else:
        if not args.confirm_real:
            print("REFUSED: --broker ibkr-paper runs the unattended loop against the real IBKR "
                  "paper account; pass %s only with explicit approval." % REAL_LOOP_FLAG,
                  file=sys.stderr)
            return 2
        db = args.db or default_db_path()
        lock = args.lock or str(REPO / "data" / "d2_loop.lock")
        journal = LoopJournal(db)
        parts = _ibkr_parts(args, journal)

    loop = PaperLearningLoop(journal=journal, lock_path=lock,
                             config=LoopConfig(interval_minutes=args.interval_minutes,
                                               min_score=args.min_score),
                             **parts)
    results = loop.run(max_ticks=1 if args.once else max(1, args.ticks), sleep=time.sleep)
    Path(args.json_out).write_text(json.dumps(results, indent=2, default=str))
    for r in results:
        print("%s skipped=%s entry=%s block=%s opened=%d closed=%d errors=%d" % (
            r["cycle_key"], r["skipped"], bool(r["entry"]), r["entry_block"],
            len(r["opened"]), len(r["closed"]), len(r["errors"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())

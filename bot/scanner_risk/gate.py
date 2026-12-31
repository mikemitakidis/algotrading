"""bot/scanner_risk/gate.py — M22 C01 (IP-1, 2, 3, 7): one question before the scanner may send an order: legacy AND M14.

``ScannerRiskGate.decide`` takes the verdict of the existing risk checks and returns the final one.
  mode "off"      (default) the existing verdict, untouched; M14 is not asked and nothing is written
  mode "shadow"   M14 is asked and audited; the existing verdict stays, also if M14 fails or errs
  mode "enforce"  both must say yes. M14 can only add a refusal, never remove one
A mode that is not one of these words refuses every order. So does every error in mode "enforce".

What M14 needs and does not check by itself is verified here first: a market that is proven open (the same trusted clock as the
paper loop), a fresh quote with two sides, and the authority from the governor store. The amount is the size that would really be
ordered: the IBKR adapter rounds to whole shares and orders at least one.
Only the local ``PaperBroker`` is exempt, by its exact class, never by its name: it writes to a file and cannot reach a broker.

A yes is written down for exactly one order and can be used for no other (``permits``). A shadow run gives no permission.
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from bot.scanner_risk import governor_store, permits
from bot.scanner_risk.permits import ACTOR, order_quantity

MODES = ("off", "shadow", "enforce")
MODE_VARIABLE = "SCANNER_M14_MODE"
QUOTE_MAX_AGE_SEC, SPREAD_MAX_BPS = 30.0, 50.0


def mode_from(env: Mapping[str, str]) -> str:
    raw = env.get(MODE_VARIABLE)
    if raw is None or raw == "":
        return "off"
    return raw if raw in MODES else "invalid"


@dataclass(frozen=True)
class Quote:
    bid: Optional[float]
    ask: Optional[float]
    as_of_utc: Optional[datetime]


@dataclass(frozen=True)
class Answer:
    allow: bool
    reason: str
    decision_id: Optional[str] = None
    amount_usd: Optional[float] = None
    exempt: bool = False


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 else None


class ScannerRiskGate:
    def __init__(self, *, mode: str, conn_factory: Callable[[], sqlite3.Connection], market_state: Callable[[], Any], quote: Callable[[str], Quote],
                 refresher: Optional[Callable[[str], Tuple[bool, str]]] = None, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.mode, self._conn, self._market, self._quote, self._refresh, self._clock = mode, conn_factory, market_state, quote, refresher, clock

    def decide(self, broker: Any, intent: Any, legacy_passed: bool, legacy_reason: Optional[str], *, order_ref: Any = None, contract: Any = None, protection: Any = None) -> Tuple[bool, Optional[str], Dict[str, Any]]:
        """(passed, reason, record). Never raises. The record belongs into the intent's ``risk_checks``.

        ``order_ref``: this order's own reference; ``contract``: the broker's number; ``protection``: what the adapter will send around it. Without them nothing passes.
        """
        if self.mode == "off":
            return legacy_passed, legacy_reason, {}
        if self.mode not in MODES:
            return False, legacy_reason or "scanner_m14_mode_invalid", dict(mode="invalid", allow=False, reason="scanner_m14_mode_invalid")
        if self.mode == "enforce" and legacy_passed is not True:           # already refused: M14 is not asked
            return False, legacy_reason or "legacy_refused", dict(mode="enforce", allow=None, reason="not_asked")
        try:
            a = self._ask(broker, intent, order_ref, contract, protection)
        except permits.PermitError as exc:
            a = Answer(False, str(exc))
        except Exception as exc:
            a = Answer(False, "scanner_m14_error:%s" % type(exc).__name__)
        record = dict(mode=self.mode, allow=a.allow, reason=a.reason, decision_id=a.decision_id, amount_usd=a.amount_usd, exempt=a.exempt, order_ref=order_ref, legacy=bool(legacy_passed))
        if self.mode == "shadow":
            return legacy_passed, legacy_reason, record
        return (True, legacy_reason, record) if a.allow is True else (False, a.reason, record)

    def _ask(self, broker: Any, intent: Any, order_ref: Any, contract: Any, protection: Any) -> Answer:
        from bot.brokers.paper_broker import PaperBroker
        from bot.paper_loop_d2.risk_gate import verify_market_open
        from bot.risk_authority.engine import TradeRequest
        from bot.risk_authority.preflight import run_risk_preflight
        if type(broker) is PaperBroker:
            return Answer(True, "local_paper_broker_is_exempt", exempt=True)
        scope = broker.name
        if scope not in governor_store.SCOPES:
            return Answer(False, "unknown_broker_scope")
        symbol, side = intent.symbol, intent.direction
        entry, stop, target, qty = _number(intent.entry_price), _number(intent.stop_loss), _number(intent.target_price), order_quantity(intent.position_size)
        if not isinstance(symbol, str) or not symbol.strip() or side not in ("long", "short") or None in (entry, stop, target, qty):
            return Answer(False, "intent_incomplete")
        if not (stop < entry < target if side == "long" else target < entry < stop):
            return Answer(False, "intent_stop_or_target_on_the_wrong_side")
        order = permits.order_from(intent, scope=scope, order_ref=order_ref, contract=contract, protection=protection)
        now = self._clock()
        is_open, why = verify_market_open(self._market, now=now)
        if is_open is not True:
            return Answer(False, "market_state_block:%s" % why)
        q = self._quote(symbol)
        bid, ask = (_number(q.bid), _number(q.ask)) if isinstance(q, Quote) else (None, None)
        if bid is None or ask is None or ask < bid or not isinstance(q.as_of_utc, datetime) or q.as_of_utc.tzinfo is None:
            return Answer(False, "quote_missing_or_unusable")
        age = (now - q.as_of_utc).total_seconds()
        if age < -5.0:
            return Answer(False, "quote_from_the_future")
        amount = qty * max(entry, ask)
        if self._refresh is not None:
            ok, why = self._refresh(scope)
            if ok is not True:
                return Answer(False, "risk_refresh_block:%s" % why, amount_usd=amount)
        conn = self._conn()
        try:
            policy = permits.policy_digest(conn)
            state, _, unusable = governor_store.read(conn, scope)
            res = run_risk_preflight(conn, broker_scope=scope, request=TradeRequest(symbol=symbol, amount_usd=amount, side=side, sl=stop, tp=target), current_authority=state.authority,
                                     actor=ACTOR, audit_source="auto", market_open=True, quote_age_sec=max(0.0, age), quote_max_age_sec=QUOTE_MAX_AGE_SEC,
                                     spread_bps=(ask - bid) / ((ask + bid) / 2) * 1e4, spread_max_bps=SPREAD_MAX_BPS)
            if self.mode == "enforce":                                      # a shadow run must not change what the next decision may do
                state = governor_store.lower(conn, scope, res.decision, actor=ACTOR, now=now)
                if res.allowed is True:
                    permits.grant(conn, res.decision_id, order, policy=policy, authority=state.authority, now=now)
        finally:
            conn.close()
        if res.allowed is not True:
            return Answer(False, "risk_authority_block:%s" % ",".join([*res.reason_codes, *([unusable] if unusable else [])]), res.decision_id, amount)
        return Answer(True, "risk_authority_allow", res.decision_id, amount)


__all__ = ["MODES", "MODE_VARIABLE", "Answer", "Quote", "ScannerRiskGate", "mode_from", "order_quantity"]

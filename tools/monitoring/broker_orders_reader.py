"""M21 A14 (RD-12a) - read-only reader of the IBKR PAPER account's working orders.

Used by the monitoring runner only, on its own connection. Any doubt raises
``BrokerOrdersUnavailable``, which the check reports as UNKNOWN, never as "no orders":
  * paper port 4002 only; gateway health must prove PAPER mode first; ``readonly=True``;
    its own client id (17); exactly one managed account, the expected paper one;
  * the list counts only when IB finished it: ``reqAllOpenOrders`` returns at
    openOrderEnd, and a timeout raises;
  * every order must carry the fields that identify it (permId, side, type, symbol,
    quantity, account) and a filled quantity between zero and its size.
It places, changes and cancels nothing. Not yet run against the real gateway: that is
acceptance tests B6a (this file run directly: the reader alone, no journal needed) and B6b
(``run_checks.py --broker-orders``: the comparison with the loop journal).
"""
from __future__ import annotations

import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

if str(Path(__file__).resolve().parents[2]) not in sys.path:          # run directly with -I
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bot.monitoring.broker_orders import BrokerOrdersReading, BrokerOrdersUnavailable
from bot.paper_loop_d2.broker_port import OrderView

IBKR_PAPER_HOST, IBKR_PAPER_PORT = "127.0.0.1", 4002
MONITOR_CLIENT_ID = 17          # 11/12 bot, 15 exposure, 16 P&L, 18 loop
CONNECT_TIMEOUT_SEC, REQUEST_TIMEOUT_SEC = 10.0, 15.0


def _text(v: Any) -> Optional[str]:
    s = str(v).strip() if v is not None else ""
    return s if s and s not in ("0", "None", "?") else None


class BrokerOrdersReader:
    def __init__(self, *, expected_account: str, host: str = IBKR_PAPER_HOST,
                 port: int = IBKR_PAPER_PORT, client_id: int = MONITOR_CLIENT_ID,
                 health_checker: Optional[Callable[[], dict]] = None,
                 ib_factory: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        if not isinstance(expected_account, str) or not expected_account.startswith("D"):
            raise ValueError("expected_account must be an IBKR paper account id")
        if port != IBKR_PAPER_PORT:
            raise ValueError("paper port only (%d)" % IBKR_PAPER_PORT)
        self.account, self.host, self.port, self.client_id = expected_account, host, port, client_id
        self._health = health_checker
        self._ib_factory = ib_factory
        self._clock = clock

    def _gateway_is_paper(self) -> None:
        if self._health is not None:
            h = self._health()
        else:
            from bot.gateway_health import assemble_health
            h = assemble_health()
        if not isinstance(h, dict) or h.get("ready_for_ibkr_trading") is not True:
            raise BrokerOrdersUnavailable("gateway_not_ready")
        if h.get("mode") != "paper" or h.get("expected_port") != IBKR_PAPER_PORT:
            raise BrokerOrdersUnavailable("gateway_not_paper")
        if h.get("login_error_detected"):
            raise BrokerOrdersUnavailable("gateway_login_error")

    def _view(self, tr: Any) -> OrderView:
        o, c, st = tr.order, tr.contract, tr.orderStatus
        if (_text(getattr(o, "account", None))) != self.account:
            raise BrokerOrdersUnavailable("order_of_unknown_account")
        perm = _text(getattr(o, "permId", None)) or _text(getattr(st, "permId", None))
        side, kind = _text(getattr(o, "action", None)), _text(getattr(o, "orderType", None))
        sym = _text(getattr(c, "symbol", None))
        try:
            qty = float(o.totalQuantity)
        except (TypeError, ValueError):
            qty = float("nan")
        if not perm or side not in ("BUY", "SELL") or not kind or not sym \
                or not math.isfinite(qty) or qty <= 0:
            raise BrokerOrdersUnavailable("order_fields_incomplete")
        return OrderView(order_id=_text(getattr(o, "orderId", None)), symbol=sym, side=side, qty=qty,
                         status=_text(getattr(st, "status", None)),
                         order_ref=_text(getattr(o, "orderRef", None)), perm_id=perm,
                         parent_id=_text(getattr(o, "parentId", None)),
                         con_id=_text(getattr(c, "conId", None)), account=self.account,
                         order_type=kind)

    @staticmethod
    def _filled(tr: Any, qty: float) -> float:
        try:
            done = float(tr.orderStatus.filled)
        except (AttributeError, TypeError, ValueError):
            done = float("nan")
        if not 0 <= done <= qty:                             # NaN fails this too
            raise BrokerOrdersUnavailable("order_fields_incomplete")
        return done

    def read(self) -> BrokerOrdersReading:
        try:
            return self._read()
        except BrokerOrdersUnavailable:
            raise
        except Exception as e:
            raise BrokerOrdersUnavailable("read_failed:%s" % type(e).__name__)

    def _read(self) -> BrokerOrdersReading:
        self._gateway_is_paper()
        if self._ib_factory is not None:
            ib = self._ib_factory()
        else:
            from ib_insync import IB
            ib = IB()
        try:
            ib.RequestTimeout = REQUEST_TIMEOUT_SEC          # else an unanswered request hangs
            ib.connect(self.host, self.port, clientId=self.client_id, timeout=CONNECT_TIMEOUT_SEC,
                       readonly=True, account=self.account)
            if [str(a).strip() for a in (ib.managedAccounts() or [])] != [self.account]:
                raise BrokerOrdersUnavailable("unexpected_accounts")
            trades = ib.reqAllOpenOrders()                   # returns at openOrderEnd only
            if not isinstance(trades, (list, tuple)):
                raise BrokerOrdersUnavailable("open_orders_not_a_list")
            if ib.isConnected() is not True:
                raise BrokerOrdersUnavailable("connection_lost")
            views = tuple(self._view(t) for t in trades)
            filled = {}
            for v, t in zip(views, trades):
                filled[v.perm_id] = max(filled.get(v.perm_id, 0.0), self._filled(t, v.qty))
        finally:
            try:
                ib.disconnect()
            except Exception:
                pass
        return BrokerOrdersReading(self.account, self._clock().isoformat(), views, filled)


def main(read: Optional[Callable[[], BrokerOrdersReading]] = None) -> int:
    """B6a: prove the read-only connection by itself. Prints a count, never an order or
    account. Exit 0 = read completely; 1 = unavailable (with the fixed reason)."""
    import logging
    logging.disable(logging.CRITICAL)                        # ib_insync's messages name the account
    if read is None:
        from bot.paper_loop_d2.ibkr_adapter import EXPECTED_PAPER_ACCOUNT
        read = BrokerOrdersReader(expected_account=EXPECTED_PAPER_ACCOUNT).read
    try:
        r = read()
    except BrokerOrdersUnavailable as e:
        print("BROKER READER: UNAVAILABLE (%s)" % e)
        return 1
    finally:
        logging.disable(logging.NOTSET)
    print("BROKER READER: OK, %d working order record(s). Not compared with the loop journal." % len(r.orders))
    return 0


__all__ = ["BrokerOrdersReader", "MONITOR_CLIENT_ID"]


if __name__ == "__main__":
    sys.exit(main())

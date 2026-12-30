"""research.portfolio.identity — is this really the same paper? (M23 D03; pure, no network, SHADOW ONLY)

A ticker is a nickname: two markets use the same letters for different companies, and old letters are given away again. Two
positions may be set against each other only if both are proven to be the same instrument.

The proof is a hand-checked list, one row per broker and per number that this broker uses for the paper (IBKR: conId, eToro:
instrumentID). It names the ISIN and the exchange (MIC). Number, ticker and currency must all fit, and the check must be
recent. Otherwise the answer is "unknown", never "probably the same". The list itself is not built yet.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Optional, Sequence, Tuple

MAX_AGE_DAYS = 30                       # a merger or a reverse split can change the ISIN


def isin_ok(isin: Any) -> bool:
    """Form and check digit. A ticker can never pass."""
    if not isinstance(isin, str) or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{9}[0-9]", isin, re.ASCII):
        return False
    digits = [int(d) for d in "".join(str(int(c, 36)) for c in isin)]
    return sum(sum(divmod(d * (1 + k % 2), 10)) for k, d in enumerate(reversed(digits))) % 10 == 0


def valid(instrument: Any) -> bool:
    """``ISIN@MIC``, for example of the fund SPY: US78462F1030@ARCX."""
    if not isinstance(instrument, str) or instrument.count("@") != 1:
        return False
    isin, mic = instrument.split("@")
    return isin_ok(isin) and re.fullmatch(r"[A-Z0-9]{4}", mic, re.ASCII) is not None


def broker_number(v: Any) -> Optional[str]:
    """The broker's own number as text. IBKR uses 0 for "not known"."""
    if isinstance(v, bool) or not isinstance(v, (int, str)):
        return None
    s = str(v).strip()
    return s if s.strip("0") else None


@dataclass(frozen=True)
class Listing:
    broker: str
    broker_id: str
    symbol: str                         # as this broker spells it
    currency: str
    isin: str
    mic: str
    source: str                         # where a person has checked it
    checked_on: date

    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() for x in (self.broker, self.symbol, self.currency, self.source)) or broker_number(self.broker_id) != self.broker_id \
                or not valid(self.instrument) or not isinstance(self.checked_on, date):
            raise ValueError("the listing of %s at %s is not complete" % (self.symbol, self.broker))

    @property
    def instrument(self) -> str:
        return "%s@%s" % (self.isin, self.mic)


class IdentityMap:
    def __init__(self, listings: Sequence[Listing]):
        self._rows: Dict[Tuple[str, str], Listing] = {(x.broker, x.broker_id): x for x in listings}
        if len(self._rows) != len(listings):
            raise ValueError("a number of a broker is listed twice")

    def find(self, broker: str, broker_id: Any, symbol: str, currency: str, as_of: date) -> Tuple[Optional[str], str]:
        """(instrument, "") or (None, why not)."""
        n = broker_number(broker_id)
        if n is None:
            return None, "the broker's number is missing"
        x = self._rows.get((broker, n))
        if x is None:
            return None, "the number is not in the checked list"
        if x.symbol != symbol or x.currency != currency:
            return None, "ticker or currency do not fit the checked list"
        if not 0 <= (as_of - x.checked_on).days <= MAX_AGE_DAYS:
            return None, "the check is too old or in the future"
        return x.instrument, ""


__all__ = ["IdentityMap", "Listing", "broker_number", "isin_ok", "valid", "MAX_AGE_DAYS"]

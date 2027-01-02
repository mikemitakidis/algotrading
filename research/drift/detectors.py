"""research.drift.detectors — alarms with a known rate of false alarms. (M23 D02, B23; pure, no network, SHADOW ONLY)

THE QUESTION. Results are looked at every day, without an end. An ordinary test at 5 percent, asked every day, sooner or later gives a
false alarm with certainty. Here the promise is made for the whole time: as long as nothing has become worse than the reference, the first
false alarm comes ON AVERAGE not earlier than after the agreed number of trading days, however often anybody looks.

HOW. A bet against "nothing has become worse". Every day it is multiplied by 1 + f * (how much worse than the reference), a number that on
average cannot grow while the claim is true. A new bet starts every day, because nobody knows when a change begins. Their sum S follows
        S(today) = (S(yesterday) + 1) * factor(today)
and S minus the number of days cannot grow on average. So S needs on average at least L days to reach L (an "e-detector"; Shin, Ramdas and
Rinaldo 2022; for known distributions: Shiryaev 1963, Roberts 1966). Several stakes f are averaged: small ones find small changes, large ones find large changes fast.
With K streams each one must reach K * L. Then the promise holds for all of them TOGETHER, also if they depend on each other.

WHAT IT NEEDS, AND WHAT IT DOES NOT NEED. No normal distribution, no constant spread, no independence. It needs: values inside fixed bounds (they are
cut there, and the reference is the average of the cut values), one step a day at most, and a claim that is meant as it is said: on EVERY
day the expected value, knowing all the days before, is not worse than the reference. A bad phase of the market that makes it worse is no
false alarm. The reference must therefore be the worst level that is still acceptable, not the average of a backtest.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

STAKES = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8)          # shares of the largest stake that can never lose everything
TOP = 1e15                                         # a sum is never kept larger than this: far above every level, and a smaller sum breaks no promise
BELOW, ABOVE, BOTH = "below", "above", "both"


@dataclass(frozen=True)
class Stream:
    name: str
    worse: str                      # BELOW: a fall is bad (result). ABOVE: a rise is bad (costs). BOTH: any difference is bad (calibration)
    reference: float                # the worst average that is still acceptable
    low: float                      # values are cut here ...
    high: float                     # ... and here

    def __post_init__(self) -> None:
        if self.worse not in (BELOW, ABOVE, BOTH) or not all(_number(v) for v in (self.reference, self.low, self.high)) or not self.low < self.reference < self.high:
            raise ValueError("a stream needs a direction and low < reference < high")


def _number(v: Any) -> bool:
    return isinstance(v, (int, float, np.floating, np.integer)) and not isinstance(v, bool) and math.isfinite(v)


def day_value(s: Stream, values: Sequence[float]) -> Optional[float]:
    """The one value of a day: the average of its cut values. None = nothing happened. A value that is no number is an error, never a zero."""
    if not all(_number(v) for v in values):
        raise ValueError("a value is not a number")
    return None if not len(values) else float(np.mean([min(max(float(v), s.low), s.high) for v in values]))


def _sides(s: Stream) -> List[Tuple[int, float]]:
    """(direction, largest distance in which the bet can lose) for each side that counts as worse"""
    down, up = (-1, s.high - s.reference), (1, s.reference - s.low)
    return [down] if s.worse == BELOW else [up] if s.worse == ABOVE else [down, up]


class Detector:
    """One stream. ``value`` is S, averaged over stakes and sides."""

    def __init__(self, s: Stream) -> None:
        self.stream, self.sides = s, _sides(s)
        self.start()

    def start(self) -> None:
        self.sums, self.steps = np.zeros((len(self.sides), len(STAKES))), 0

    def step(self, x: Optional[float]) -> float:
        if x is not None:
            if not _number(x) or not self.stream.low <= x <= self.stream.high:
                raise ValueError("the value of the day is outside the bounds")
            f = np.array([[1 + k * d * (x - self.stream.reference) / m for k in STAKES] for d, m in self.sides])
            self.sums, self.steps = np.minimum((self.sums + 1) * f, TOP), self.steps + 1
        return self.value

    @property
    def value(self) -> float:
        return float(self.sums.mean())


def first_alarm(s: Stream, x: np.ndarray, threshold: float) -> np.ndarray:
    """For many invented histories at once (one per row): the day of the first alarm, or 0 if there is none. Same arithmetic as ``Detector``."""
    x = np.clip(np.asarray(x, float), s.low, s.high) - s.reference
    sides = _sides(s)
    k = np.array([[f * d / m for f in STAKES] for d, m in sides]).reshape(-1)
    sums, when = np.zeros((x.shape[0], k.size)), np.zeros(x.shape[0], int)
    for t in range(x.shape[1]):
        sums = np.minimum((sums + 1) * (1 + x[:, t:t + 1] * k), TOP)
        when[(when == 0) & (sums.mean(1) >= threshold)] = t + 1
    return when


# ─── the inputs of a model: only a hint ─────────────────────────────────────
def scores(reference: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Each value as its place among the reference days, from 0 (smallest) to 1, for each input by itself. Ties lie in the middle."""
    r, x = np.sort(np.asarray(reference, float), axis=0), np.asarray(x, float)
    if r.ndim != 2 or x.ndim != 2 or r.shape[1] != x.shape[1] or not np.isfinite(r).all() or not np.isfinite(x).all():
        raise ValueError("inputs must be complete tables with the same columns")
    return np.column_stack([(np.searchsorted(r[:, j], x[:, j], "left") + np.searchsorted(r[:, j], x[:, j], "right")) / (2 * len(r)) for j in range(r.shape[1])])


def shift(u: np.ndarray, window: int) -> np.ndarray:
    """How far the average place of the last ``window`` days lies from the middle, for each day that has so many before it."""
    c = np.vstack([np.zeros(u.shape[1]), np.cumsum(u, axis=0)])
    return np.abs((c[window:] - c[:-window]) / window - 0.5)


def hint_level(reference: np.ndarray, *, window: int, horizon: int, chance: float, block: int, repeats: int, seed: int) -> float:
    """The level of ``shift`` that ANY of the inputs reaches within ``horizon`` days with about this ``chance`` although nothing has changed.

    Inputs of one day depend on the days before, and on each other. So whole blocks of days of the reference are drawn, all inputs together. This is
    an ESTIMATE from the reference, no promise like the one above: a calm reference makes the level too low. That is why a hint proposes nothing."""
    n = len(reference)
    if not (0 < chance < 1 and 0 < window <= horizon and 0 < block <= n and repeats > 0) or n < 5 * block:
        raise ValueError("the reference is too short for this, or a setting is not usable")
    u, rng, top = scores(reference, reference), np.random.default_rng(seed), []
    for _ in range(repeats):
        starts = rng.integers(0, n - block + 1, size=math.ceil(horizon / block))
        top.append(shift(np.concatenate([u[a:a + block] for a in starts])[:horizon], window).max())
    return float(np.quantile(top, 1 - chance, method="higher"))

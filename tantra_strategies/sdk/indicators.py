"""Streaming technical indicators with exact ``Decimal`` arithmetic.

Indicators are fed one value (or one ``Bar`` for range-based indicators) at a
time, exactly as a live or backtest event loop delivers data.

Self-contained under ``tantra_strategies.sdk`` (zero ``tantra_library`` imports,
gap 0013), preserving bit-identical ``Decimal`` semantics with
``tantra_library`` and the ``tantra`` Rust wheel.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from tantra.indicators.volatility.chandelier_exit import ChandelierExitValue

from tantra_strategies.sdk.bar import Bar

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HUNDRED = Decimal(100)


@dataclass(frozen=True, slots=True)
class BandsValue:
    """Upper / middle / lower Bollinger band tuple."""

    upper: Decimal
    middle: Decimal
    lower: Decimal


class Indicator:
    """Base class for streaming indicators."""

    def __init__(self, period: int) -> None:
        if period <= 0:
            raise ValueError("period must be positive")
        self.period = period

    @property
    def ready(self) -> bool:
        raise NotImplementedError

    @property
    def value(self) -> Decimal:
        raise NotImplementedError


class SMA(Indicator):
    """Simple moving average over the trailing ``period`` values."""

    def __init__(self, period: int) -> None:
        super().__init__(period)
        self._buf: deque[Decimal] = deque()
        self._sum = _ZERO
        self._seen = 0
        self._warmup: list[Decimal] = []
        self._current: Decimal | None = None
        self._previous: Decimal | None = None

    def update(self, value: Decimal) -> None:
        self._seen += 1
        if self._seen <= self.period:
            self._warmup.append(value)
        self._buf.append(value)
        self._sum += value
        if len(self._buf) > self.period:
            self._sum -= self._buf.popleft()
        self._previous = self._current
        self._current = self._sum / self.period if len(self._buf) >= self.period else None

    @property
    def ready(self) -> bool:
        return self._seen >= self.period

    @property
    def value(self) -> Decimal:
        if self._current is not None:
            return self._current
        return sum(self._warmup, _ZERO) / Decimal(len(self._warmup))

    @property
    def previous_value(self) -> Decimal | None:
        """SMA over the window one step ago (used for cross detection)."""
        if self._seen < self.period + 1:
            return None
        return self._previous


class EMA(Indicator):
    """Exponential moving average seeded with the first value."""

    def __init__(self, period: int) -> None:
        super().__init__(period)
        self._mult = Decimal(2) / Decimal(period + 1)
        self._value: Decimal | None = None

    def update(self, value: Decimal) -> None:
        prev = self._value
        if prev is None:
            self._value = value
        else:
            self._value = value * self._mult + prev * (_ONE - self._mult)

    @property
    def ready(self) -> bool:
        return self._value is not None

    @property
    def value(self) -> Decimal:
        if self._value is None:
            raise ValueError("EMA is not ready")
        return self._value


class RSI(Indicator):
    """Wilder's Relative Strength Index (SMA-seeded averages, then Wilder smoothing)."""

    def __init__(self, period: int = 14) -> None:
        super().__init__(period)
        self._gains: list[Decimal] = []
        self._losses: list[Decimal] = []
        self._avg_gain: Decimal | None = None
        self._avg_loss: Decimal | None = None
        self._prev: Decimal | None = None

    def update(self, value: Decimal) -> None:
        prev = self._prev
        if prev is not None:
            change = value - prev
            gain = max(change, _ZERO)
            loss = max(-change, _ZERO)
            n = Decimal(self.period)
            if self._avg_gain is None:
                self._gains.append(gain)
                self._losses.append(loss)
                if len(self._gains) >= self.period:
                    self._avg_gain = sum(self._gains[-self.period :], _ZERO) / n
                    self._avg_loss = sum(self._losses[-self.period :], _ZERO) / n
                    self._gains.clear()
                    self._losses.clear()
            elif self._avg_loss is not None:
                self._avg_gain = (self._avg_gain * (n - 1) + gain) / n
                self._avg_loss = (self._avg_loss * (n - 1) + loss) / n
        self._prev = value

    @property
    def ready(self) -> bool:
        return self._avg_gain is not None and self._avg_loss is not None

    @property
    def value(self) -> Decimal:
        if self._avg_gain is None or self._avg_loss is None:
            raise ValueError("RSI is not ready")
        if self._avg_loss == 0:
            return _HUNDRED
        return _HUNDRED - _HUNDRED / (_ONE + self._avg_gain / self._avg_loss)


class ATR(Indicator):
    """Wilder's Average True Range, fed one ``Bar`` at a time."""

    def __init__(self, period: int = 14) -> None:
        super().__init__(period)
        self._prev_close: Decimal | None = None
        self._count = 0
        self._sum = _ZERO
        self._value: Decimal | None = None

    def update(self, bar: Bar) -> None:
        hl = bar.high - bar.low
        if self._prev_close is None:
            tr = hl
        else:
            tr = max(hl, abs(bar.high - self._prev_close), abs(bar.low - self._prev_close))
        self._prev_close = bar.close
        if self._value is None:
            self._count += 1
            self._sum += tr
            if self._count == self.period:
                self._value = self._sum / self.period
        else:
            self._value = (self._value * (self.period - 1) + tr) / self.period

    @property
    def ready(self) -> bool:
        return self._value is not None

    @property
    def value(self) -> Decimal:
        if self._value is None:
            raise ValueError("ATR is not ready")
        return self._value


class AdrPct(Indicator):
    """Average Daily Range %, fed one ``Bar`` at a time."""

    def __init__(self, period: int = 20) -> None:
        super().__init__(period)
        from tantra.indicators.volatility.adr_pct import AdrPct as _AdrPct

        self._inner = _AdrPct(period)

    def update(self, bar: Bar) -> None:
        self._inner.update(bar.high, bar.low)

    @property
    def ready(self) -> bool:
        return self._inner.value is not None

    @property
    def value(self) -> Decimal:
        v = self._inner.value
        if v is None:
            raise ValueError("AdrPct is not ready")
        return v


class ChandelierExit:
    """Chandelier Exit (long and short trailing stops), fed one ``Bar`` at a time."""

    def __init__(self, period: int = 22, mult: Decimal | int | str = 3) -> None:
        if period <= 0:
            raise ValueError("period must be positive")
        from tantra.indicators.volatility.chandelier_exit import (
            ChandelierExit as _ChandelierExit,
        )

        self.period = period
        self.mult = mult if isinstance(mult, Decimal) else Decimal(str(mult))
        if not self.mult.is_finite() or self.mult < 0:
            raise ValueError("mult must be a finite, non-negative Decimal")
        self._inner = _ChandelierExit(period, self.mult, include_first_bar=True)

    def update(self, bar: Bar) -> None:
        self._inner.update(bar.high, bar.low, bar.close)

    @property
    def ready(self) -> bool:
        return self._inner.value is not None

    @property
    def value(self) -> ChandelierExitValue:
        v = self._inner.value
        if v is None:
            raise ValueError("ChandelierExit is not ready")
        return v

    @property
    def long_stop(self) -> Decimal:
        return self.value.long_stop

    @property
    def short_stop(self) -> Decimal:
        return self.value.short_stop


class BollingerBands:
    """Bollinger Bands around a simple moving average."""

    def __init__(self, period: int = 20, deviations: Decimal | int = 2) -> None:
        if period <= 0:
            raise ValueError("period must be positive")
        self.period = period
        self.deviations = (
            deviations if isinstance(deviations, Decimal) else Decimal(str(deviations))
        )
        if not self.deviations.is_finite() or self.deviations < 0:
            raise ValueError("deviations must be a finite, non-negative Decimal")
        self._buf: deque[Decimal] = deque(maxlen=period)
        self._partial: list[Decimal] = []
        self._value: BandsValue | None = None

    def _compute(self, window: list[Decimal]) -> BandsValue:
        n = Decimal(len(window))
        mean = sum(window, _ZERO) / n
        std = (sum(((v - mean) ** 2 for v in window), _ZERO) / n).sqrt()
        off = self.deviations * std
        return BandsValue(mean + off, mean, mean - off)

    def update(self, value: Decimal) -> None:
        if len(self._partial) < self.period:
            self._partial.append(value)
        self._buf.append(value)
        if len(self._buf) >= self.period:
            self._value = self._compute(list(self._buf))

    @property
    def ready(self) -> bool:
        return self._value is not None

    def _bands(self) -> BandsValue:
        if self._value is not None:
            return self._value
        if not self._partial:
            raise ValueError("BollingerBands has no values")
        return self._compute(self._partial)

    @property
    def middle(self) -> Decimal:
        return self._bands().middle

    @property
    def upper(self) -> Decimal:
        return self._bands().upper

    @property
    def lower(self) -> Decimal:
        return self._bands().lower


def crosses_above(fast: Indicator, slow: Indicator) -> bool:
    """True when ``fast`` crossed above ``slow`` on the latest update."""
    return _cross(fast, slow, above=True)


def crosses_below(fast: Indicator, slow: Indicator) -> bool:
    """True when ``fast`` crossed below ``slow`` on the latest update."""
    return _cross(fast, slow, above=False)


def _cross(fast: Indicator, slow: Indicator, *, above: bool) -> bool:
    if not (fast.ready and slow.ready):
        return False
    fast_prev = getattr(fast, "previous_value", None)
    slow_prev = getattr(slow, "previous_value", None)
    if fast_prev is None or slow_prev is None:
        return False
    if above:
        return fast_prev <= slow_prev and fast.value > slow.value
    return fast_prev >= slow_prev and fast.value < slow.value


__all__ = [
    "ATR",
    "EMA",
    "RSI",
    "SMA",
    "AdrPct",
    "BandsValue",
    "BollingerBands",
    "ChandelierExit",
    "ChandelierExitValue",
    "Indicator",
    "crosses_above",
    "crosses_below",
]

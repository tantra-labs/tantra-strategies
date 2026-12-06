"""Streaming indicators built from primitives (all Decimal, no floats)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from decimal import Decimal

from tantra_library.errors import InvalidParam
from tantra_library.primitives import (
    RMA,
    SMA,
    SOURCES,
    TrueRange,
    UpDownVolume,
    _check_period,
    median_price,
    source_value,
)
from tantra_strategies.sdk.bar import Bar

_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_ONE = Decimal(1)


@dataclass(frozen=True, slots=True)
class BandsValue:
    upper: Decimal
    middle: Decimal
    lower: Decimal


@dataclass(frozen=True, slots=True)
class AlligatorValue:
    jaw: Decimal | None
    teeth: Decimal | None
    lips: Decimal | None


@dataclass(frozen=True, slots=True)
class MacdValue:
    macd: Decimal
    signal: Decimal
    histogram: Decimal


@dataclass(frozen=True, slots=True)
class StochasticValue:
    k: Decimal
    d: Decimal | None


class ATR:
    def __init__(self, period: int) -> None:
        self._tr = TrueRange()
        self._rma = RMA(period)

    @property
    def value(self) -> Decimal | None:
        return self._rma.value

    def update(self, bar: Bar) -> Decimal | None:
        return self._rma.update(self._tr.update(bar))

    def reset(self) -> None:
        self._tr.reset()
        self._rma.reset()


class EMA:
    """Exponential moving average seeded with the first value."""

    def __init__(self, period: int) -> None:
        _check_period(period)
        self.period = period
        self._mult = Decimal(2) / Decimal(period + 1)
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    def update(self, x: Decimal) -> Decimal | None:
        prev = self._value
        if prev is None:
            self._value = x
        else:
            self._value = x * self._mult + prev * (_ONE - self._mult)
        return self._value

    def reset(self) -> None:
        self._value = None


class RSI:
    """Wilder's Relative Strength Index (SMA-seeded averages, then Wilder smoothing)."""

    def __init__(self, period: int = 14) -> None:
        _check_period(period)
        self.period = period
        self._gains: list[Decimal] = []
        self._losses: list[Decimal] = []
        self._avg_gain: Decimal | None = None
        self._avg_loss: Decimal | None = None
        self._prev: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        if self._avg_gain is None or self._avg_loss is None:
            return None
        if self._avg_loss == 0:
            return _HUNDRED
        return _HUNDRED - _HUNDRED / (_ONE + self._avg_gain / self._avg_loss)

    def update(self, x: Decimal) -> Decimal | None:
        prev = self._prev
        if prev is not None:
            change = x - prev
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
        self._prev = x
        return self.value

    def reset(self) -> None:
        self._gains.clear()
        self._losses.clear()
        self._avg_gain = None
        self._avg_loss = None
        self._prev = None


class BollingerBands:
    """SMA +/- ``deviations`` population standard deviations."""

    def __init__(self, period: int = 20, deviations: Decimal = Decimal(2)) -> None:
        _check_period(period)
        if not isinstance(deviations, Decimal) or not deviations.is_finite() or deviations < 0:
            raise InvalidParam("deviations must be a non-negative finite Decimal")
        self.period = period
        self.deviations = deviations
        self._buf: deque[Decimal] = deque(maxlen=period)
        self._value: BandsValue | None = None

    @property
    def value(self) -> BandsValue | None:
        return self._value

    def update(self, x: Decimal) -> BandsValue | None:
        self._buf.append(x)
        if len(self._buf) < self.period:
            return None
        window = list(self._buf)
        n = Decimal(len(window))
        mean = sum(window, _ZERO) / n
        std = (sum(((v - mean) ** 2 for v in window), _ZERO) / n).sqrt()
        off = self.deviations * std
        self._value = BandsValue(mean + off, mean, mean - off)
        return self._value

    def reset(self) -> None:
        self._buf.clear()
        self._value = None


class ATRBands:
    def __init__(self, period: int, multiplier: Decimal, source: str = "close") -> None:
        if not isinstance(multiplier, Decimal) or not multiplier.is_finite() or multiplier < 0:
            raise InvalidParam("multiplier must be a non-negative finite Decimal")
        if source not in SOURCES:
            raise InvalidParam(f"unknown source '{source}'")
        self._atr = ATR(period)
        self.multiplier = multiplier
        self.source = source
        self._value: BandsValue | None = None

    @property
    def value(self) -> BandsValue | None:
        return self._value

    def update(self, bar: Bar) -> BandsValue | None:
        atr = self._atr.update(bar)
        if atr is None:
            self._value = None
            return None
        mid = source_value(bar, self.source)
        off = atr * self.multiplier
        self._value = BandsValue(mid + off, mid, mid - off)
        return self._value

    def reset(self) -> None:
        self._atr.reset()
        self._value = None


class CMO:
    """Chande Momentum Oscillator over input changes."""

    def __init__(self, period: int) -> None:
        _check_period(period)
        self.period = period
        self._prev: Decimal | None = None
        self._changes: deque[tuple[Decimal, Decimal]] = deque()
        self._up = _ZERO
        self._down = _ZERO
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    def update(self, x: Decimal) -> Decimal | None:
        if self._prev is not None:
            d = x - self._prev
            up, down = (d, _ZERO) if d > 0 else (_ZERO, -d)
            self._changes.append((up, down))
            self._up += up
            self._down += down
            if len(self._changes) > self.period:
                ou, od = self._changes.popleft()
                self._up -= ou
                self._down -= od
            if len(self._changes) == self.period:
                total = self._up + self._down
                self._value = _ZERO if total == 0 else _HUNDRED * (self._up - self._down) / total
        self._prev = x
        return self._value

    def reset(self) -> None:
        self._prev = None
        self._changes.clear()
        self._up = _ZERO
        self._down = _ZERO
        self._value = None


class VIDYA:
    def __init__(self, length: int, momentum: int, smoothing: int = 0) -> None:
        _check_period(length, "length")
        _check_period(momentum, "momentum")
        if smoothing < 0:
            raise InvalidParam("smoothing must be >= 0")
        self._alpha = Decimal(2) / (length + 1)
        self._cmo = CMO(momentum)
        self._smooth = SMA(smoothing) if smoothing > 1 else None
        self._smoothing = smoothing
        self._seed: Decimal | None = None
        self._prev: Decimal | None = None
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    def update(self, x: Decimal) -> Decimal | None:
        if self._seed is None:
            self._seed = x
            self._prev = x
        cmo = self._cmo.update(x)
        if cmo is None:
            return None
        k = self._alpha * abs(cmo) / _HUNDRED
        assert self._prev is not None
        vid = k * x + (1 - k) * self._prev
        self._prev = vid
        self._value = vid if self._smooth is None else self._smooth.update(vid)
        return self._value

    def reset(self) -> None:
        self._cmo.reset()
        if self._smooth is not None:
            self._smooth.reset()
        self._seed = None
        self._prev = None
        self._value = None


class VolumeDeltaPct:
    def __init__(self, window: int, normalization: str = "average") -> None:
        _check_period(window, "window")
        if normalization not in ("average", "total"):
            raise InvalidParam("normalization must be 'average' or 'total'")
        self.window = window
        self.normalization = normalization
        self._udv = UpDownVolume()
        self._buf: deque[tuple[int, int]] = deque()
        self._u = 0
        self._d = 0
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    def update(self, bar: Bar) -> Decimal | None:
        u, d = self._udv.update(bar)
        self._buf.append((u, d))
        self._u += u
        self._d += d
        if len(self._buf) > self.window:
            ou, od = self._buf.popleft()
            self._u -= ou
            self._d -= od
        if len(self._buf) < self.window:
            return None
        total = self._u + self._d
        if total == 0:
            self._value = _ZERO
        else:
            denom = Decimal(total) if self.normalization == "total" else Decimal(total) / 2
            self._value = _HUNDRED * (self._u - self._d) / denom
        return self._value

    def reset(self) -> None:
        self._buf.clear()
        self._u = 0
        self._d = 0
        self._value = None


class Alligator:
    def __init__(
        self,
        jaw: int = 13,
        teeth: int = 8,
        lips: int = 5,
        jaw_shift: int = 8,
        teeth_shift: int = 5,
        lips_shift: int = 3,
    ) -> None:
        for s in (jaw_shift, teeth_shift, lips_shift):
            if s < 0:
                raise InvalidParam("shifts must be >= 0")
        self._lines: list[tuple[RMA, int, list[Decimal | None]]] = [
            (RMA(jaw), jaw_shift, []),
            (RMA(teeth), teeth_shift, []),
            (RMA(lips), lips_shift, []),
        ]
        self._hist: list[list[Decimal | None]] = [line[2] for line in self._lines]
        self._value: AlligatorValue | None = None

    @property
    def value(self) -> AlligatorValue | None:
        return self._value

    def update(self, bar: Bar) -> AlligatorValue:
        m = median_price(bar)
        outs: list[Decimal | None] = []
        for rma, shift, hist in self._lines:
            hist.append(rma.update(m))
            idx = len(hist) - 1 - shift
            outs.append(hist[idx] if idx >= 0 else None)
        self._value = AlligatorValue(outs[0], outs[1], outs[2])
        return self._value

    def reset(self) -> None:
        for rma, _, hist in self._lines:
            rma.reset()
            hist.clear()
        self._value = None


class AwesomeOscillator:
    def __init__(self, fast: int = 5, slow: int = 34) -> None:
        if fast >= slow:
            raise InvalidParam("fast must be < slow")
        self._fast = SMA(fast)
        self._slow = SMA(slow)
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    def update(self, bar: Bar) -> Decimal | None:
        m = median_price(bar)
        f = self._fast.update(m)
        s = self._slow.update(m)
        self._value = None if f is None or s is None else f - s
        return self._value

    def reset(self) -> None:
        self._fast.reset()
        self._slow.reset()
        self._value = None


class MACD:
    """MACD: fast/slow first-seeded EMAs of the input, signal = EMA of the MACD line."""

    def __init__(self, fast: int = 12, slow: int = 26, signal: int = 9) -> None:
        if fast <= 0 or slow <= 0 or signal <= 0:
            raise InvalidParam("periods must be > 0")
        if fast >= slow:
            raise InvalidParam("fast must be < slow")
        self._fast = EMA(fast)
        self._slow = EMA(slow)
        self._signal = EMA(signal)
        self._value: MacdValue | None = None

    @property
    def value(self) -> MacdValue | None:
        return self._value

    def update(self, x: Decimal) -> MacdValue:
        f = self._fast.update(x)
        s = self._slow.update(x)
        assert f is not None and s is not None
        line = f - s
        sig = self._signal.update(line)
        assert sig is not None
        self._value = MacdValue(line, sig, line - sig)
        return self._value

    def reset(self) -> None:
        self._fast.reset()
        self._slow.reset()
        self._signal.reset()
        self._value = None


class Supertrend:
    """ATR-band trend follower (mirrors tantra-market-indicators supertrend.rs)."""

    def __init__(self, period: int, multiplier: Decimal) -> None:
        _check_period(period)
        if not isinstance(multiplier, Decimal) or not multiplier.is_finite() or multiplier < _ZERO:
            raise InvalidParam("multiplier must be a non-negative finite Decimal")
        self.period = period
        self.multiplier = multiplier
        self._atr = ATR(period)
        self._prev_close: Decimal | None = None
        self._prev_upper: Decimal | None = None
        self._prev_lower: Decimal | None = None
        self._up = True
        self._value: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._value

    @property
    def is_uptrend(self) -> bool:
        return self._up

    def update(self, bar: Bar) -> Decimal | None:
        atr = self._atr.update(bar)
        prior_close = self._prev_close
        self._prev_close = bar.close
        if atr is None:
            return None
        hl2 = (bar.high + bar.low) / 2
        band = self.multiplier * atr
        basic_upper = hl2 + band
        basic_lower = hl2 - band
        pu, pl = self._prev_upper, self._prev_lower
        if pu is not None and prior_close is not None and basic_upper >= pu and prior_close <= pu:
            final_upper = pu
        else:
            final_upper = basic_upper
        if pl is not None and prior_close is not None and basic_lower <= pl and prior_close >= pl:
            final_lower = pl
        else:
            final_lower = basic_lower
        if self._value is not None and not self._up:
            up = bar.close > final_upper
        else:
            up = bar.close >= final_lower
        st = final_lower if up else final_upper
        self._prev_upper = final_upper
        self._prev_lower = final_lower
        self._up = up
        self._value = st
        return st

    def reset(self) -> None:
        self._atr.reset()
        self._prev_close = None
        self._prev_upper = None
        self._prev_lower = None
        self._up = True
        self._value = None


class ADX:
    """Wilder ADX (mirrors tantra-market-indicators adx.rs; first value after 2*period bars)."""

    def __init__(self, period: int) -> None:
        _check_period(period)
        self.period = period
        self._prev_high: Decimal | None = None
        self._prev_low: Decimal | None = None
        self._prev_close: Decimal | None = None
        self._dm_samples = 0
        self._tr = _ZERO
        self._plus = _ZERO
        self._minus = _ZERO
        self._dx_samples = 0
        self._dx_sum = _ZERO
        self._adx: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._adx

    def update(self, bar: Bar) -> Decimal | None:
        high, low, close = bar.high, bar.low, bar.close
        if self._prev_close is None:
            self._prev_high, self._prev_low, self._prev_close = high, low, close
            return None
        assert self._prev_high is not None and self._prev_low is not None
        prev_high, prev_low, prev_close = self._prev_high, self._prev_low, self._prev_close
        self._prev_high, self._prev_low, self._prev_close = high, low, close

        up = high - prev_high
        down = prev_low - low
        plus_dm = up if up > down and up > _ZERO else _ZERO
        minus_dm = down if down > up and down > _ZERO else _ZERO
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))

        n = Decimal(self.period)
        self._dm_samples += 1
        if self._dm_samples <= self.period:
            self._tr += tr
            self._plus += plus_dm
            self._minus += minus_dm
            if self._dm_samples < self.period:
                return None
        else:
            decay = n - _ONE
            self._tr = self._tr * decay / n + tr
            self._plus = self._plus * decay / n + plus_dm
            self._minus = self._minus * decay / n + minus_dm

        if self._tr == _ZERO:
            plus_di = minus_di = _ZERO
        else:
            plus_di = _HUNDRED * self._plus / self._tr
            minus_di = _HUNDRED * self._minus / self._tr
        di_sum = plus_di + minus_di
        dx = _ZERO if di_sum == _ZERO else _HUNDRED * abs(plus_di - minus_di) / di_sum

        if self._adx is not None:
            self._adx = (self._adx * (n - _ONE) + dx) / n
            return self._adx
        self._dx_samples += 1
        self._dx_sum += dx
        if self._dx_samples == self.period:
            self._adx = self._dx_sum / n
            return self._adx
        return None

    def reset(self) -> None:
        self._prev_high = None
        self._prev_low = None
        self._prev_close = None
        self._dm_samples = 0
        self._tr = _ZERO
        self._plus = _ZERO
        self._minus = _ZERO
        self._dx_samples = 0
        self._dx_sum = _ZERO
        self._adx = None


class Stochastic:
    """Stochastic %K/%D (mirrors tantra-market-indicators stochastic.rs; flat window -> 50)."""

    def __init__(self, period: int, d_period: int) -> None:
        _check_period(period)
        _check_period(d_period)
        self.period = period
        self.d_period = d_period
        self._highs: deque[Decimal] = deque()
        self._lows: deque[Decimal] = deque()
        self._ks: deque[Decimal] = deque()
        self._k_sum = _ZERO
        self._value: StochasticValue | None = None

    @property
    def value(self) -> StochasticValue | None:
        return self._value

    def update(self, bar: Bar) -> StochasticValue | None:
        self._highs.append(bar.high)
        self._lows.append(bar.low)
        if len(self._highs) > self.period:
            self._highs.popleft()
            self._lows.popleft()
        if len(self._highs) < self.period:
            return None
        hh = max(self._highs)
        ll = min(self._lows)
        denom = hh - ll
        k = Decimal(50) if denom == _ZERO else _HUNDRED * (bar.close - ll) / denom
        self._ks.append(k)
        self._k_sum += k
        if len(self._ks) > self.d_period:
            self._k_sum -= self._ks.popleft()
        d = self._k_sum / Decimal(self.d_period) if len(self._ks) == self.d_period else None
        self._value = StochasticValue(k, d)
        return self._value

    def reset(self) -> None:
        self._highs.clear()
        self._lows.clear()
        self._ks.clear()
        self._k_sum = _ZERO
        self._value = None

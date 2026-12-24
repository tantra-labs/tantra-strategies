"""M1 Session Context: IST clock, anchor candle O (09:16 close), ATR/ADX, and volatility regime."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.clock import to_ist

_SESSION_START = time(9, 15)
_SESSION_END = time(15, 30)
_LATE_ENTRY_BLOCK = time(15, 0)
_SQUARE_OFF_TIME = time(15, 15)


@dataclass(frozen=True, slots=True)
class PreviousDayOhlc:
    """Completed prior session OHLC levels (zero lookahead)."""

    session_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class CompletedSessionHistory:
    """Archived completed session paths for causal percentile calculation (date < current)."""

    session_date: date
    open_anchor: Decimal
    # Per-minute cumulative high/low path within session: index i corresponds to m = i + 1
    cum_highs: tuple[Decimal, ...]
    cum_lows: tuple[Decimal, ...]
    day_high: Decimal
    day_low: Decimal
    day_close: Decimal


@dataclass(frozen=True, slots=True)
class SessionContextSnapshot:
    """Confirmed 1-minute bar M1 context snapshot."""

    session_date: date
    m: int
    bar_time_ist: time
    in_session: bool
    open_anchor: Decimal
    anchor_candle: Bar
    session_high: Decimal
    session_low: Decimal
    regime: str  # "LOW" | "NORM" | "HIGH"
    daily_atr_pct: Decimal | None
    is_expiry: bool
    first_5_min_block: bool
    late_session_block: bool
    square_off_due: bool
    atr20: Decimal
    adx14: Decimal
    sma_vol20: Decimal
    prev_day: PreviousDayOhlc | None
    prev_bar: Bar | None


class _WilderAtrTracker:
    """Causal Wilder ATR tracker using exact Decimal."""

    def __init__(self, period: int) -> None:
        self._period = period
        self._prev_close: Decimal | None = None
        self._seed_trs: list[Decimal] = []
        self._atr: Decimal | None = None

    @property
    def value(self) -> Decimal | None:
        return self._atr

    def update(self, high: Decimal, low: Decimal, close: Decimal) -> Decimal | None:
        tr = high - low
        if self._prev_close is not None:
            tr = max(
                tr,
                abs(high - self._prev_close),
                abs(low - self._prev_close),
            )
        self._prev_close = close

        if self._atr is None:
            self._seed_trs.append(tr)
            if len(self._seed_trs) < self._period:
                return sum(self._seed_trs, Decimal(0)) / Decimal(len(self._seed_trs))
            self._atr = sum(self._seed_trs, Decimal(0)) / Decimal(self._period)
            return self._atr

        p = Decimal(self._period)
        self._atr = (self._atr * (p - Decimal(1)) + tr) / p
        return self._atr


class _WilderAdxTracker:
    """Causal Wilder ADX(period) tracker using exact Decimal."""

    def __init__(self, period: int = 14) -> None:
        self._period = period
        self._prev_high: Decimal | None = None
        self._prev_low: Decimal | None = None
        self._prev_close: Decimal | None = None
        self._tr_smooth: Decimal | None = None
        self._plus_dm_smooth: Decimal | None = None
        self._minus_dm_smooth: Decimal | None = None
        self._tr_seed: list[Decimal] = []
        self._pdm_seed: list[Decimal] = []
        self._mdm_seed: list[Decimal] = []
        self._dx_seed: list[Decimal] = []
        self._adx: Decimal = Decimal(0)

    @property
    def value(self) -> Decimal:
        return self._adx

    def update(self, high: Decimal, low: Decimal, close: Decimal) -> Decimal:
        if self._prev_high is None or self._prev_low is None or self._prev_close is None:
            self._prev_high = high
            self._prev_low = low
            self._prev_close = close
            return Decimal(0)

        up_move = high - self._prev_high
        down_move = self._prev_low - low
        plus_dm = up_move if (up_move > down_move and up_move > 0) else Decimal(0)
        minus_dm = down_move if (down_move > up_move and down_move > 0) else Decimal(0)
        tr = max(
            high - low,
            abs(high - self._prev_close),
            abs(low - self._prev_close),
        )
        self._prev_high = high
        self._prev_low = low
        self._prev_close = close

        p = Decimal(self._period)
        if self._tr_smooth is None:
            self._tr_seed.append(tr)
            self._pdm_seed.append(plus_dm)
            self._mdm_seed.append(minus_dm)
            if len(self._tr_seed) < self._period:
                return Decimal(0)
            self._tr_smooth = sum(self._tr_seed, Decimal(0))
            self._plus_dm_smooth = sum(self._pdm_seed, Decimal(0))
            self._minus_dm_smooth = sum(self._mdm_seed, Decimal(0))
        else:
            assert self._plus_dm_smooth is not None and self._minus_dm_smooth is not None
            decay = (p - Decimal(1)) / p
            self._tr_smooth = self._tr_smooth * decay + tr
            self._plus_dm_smooth = self._plus_dm_smooth * decay + plus_dm
            self._minus_dm_smooth = self._minus_dm_smooth * decay + minus_dm

        if self._tr_smooth <= 0:
            dx = Decimal(0)
        else:
            assert self._plus_dm_smooth is not None and self._minus_dm_smooth is not None
            plus_di = Decimal(100) * self._plus_dm_smooth / self._tr_smooth
            minus_di = Decimal(100) * self._minus_dm_smooth / self._tr_smooth
            di_sum = plus_di + minus_di
            dx = Decimal(100) * abs(plus_di - minus_di) / di_sum if di_sum > 0 else Decimal(0)

        if self._adx == 0 and len(self._dx_seed) < self._period:
            self._dx_seed.append(dx)
            if len(self._dx_seed) == self._period:
                self._adx = sum(self._dx_seed, Decimal(0)) / p
        else:
            self._adx = (self._adx * (p - Decimal(1)) + dx) / p
        return self._adx


@dataclass
class SessionContextEngine:
    """Tracks IST session state, anchor O, daily regime, and completed history (N=120)."""

    max_history_sessions: int = 120
    expiry_dates: frozenset[date] = field(default_factory=frozenset)
    force_expiry: bool = False
    _history: deque[CompletedSessionHistory] = field(init=False)
    _daily_atr: _WilderAtrTracker = field(init=False)
    _atr20_1m: _WilderAtrTracker = field(init=False)
    _adx14_1m: _WilderAdxTracker = field(init=False)
    _vol_window: deque[Decimal] = field(init=False)
    _prev_day: PreviousDayOhlc | None = field(init=False, default=None)
    _prev_daily_atr: Decimal | None = field(init=False, default=None)

    _cur_date: date | None = field(init=False, default=None)
    _cur_anchor: Bar | None = field(init=False, default=None)
    _cur_open_anchor: Decimal = field(init=False, default=Decimal(0))
    _cur_bars: list[Bar] = field(init=False, default_factory=list)
    _cur_cum_highs: list[Decimal] = field(init=False, default_factory=list)
    _cur_cum_lows: list[Decimal] = field(init=False, default_factory=list)
    _cur_high: Decimal = field(init=False, default=Decimal(0))
    _cur_low: Decimal = field(init=False, default=Decimal(0))
    _prev_bar: Bar | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self._history = deque(maxlen=max(1, self.max_history_sessions))
        self._daily_atr = _WilderAtrTracker(14)
        self._atr20_1m = _WilderAtrTracker(20)
        self._adx14_1m = _WilderAdxTracker(14)
        self._vol_window = deque(maxlen=20)

    @property
    def completed_history(self) -> tuple[CompletedSessionHistory, ...]:
        """Causal history strictly excluding the active session."""
        return tuple(self._history)

    def _finalize_current_session(self) -> None:
        if self._cur_date is None or not self._cur_bars or self._cur_anchor is None:
            return
        day_open = self._cur_bars[0].open
        day_close = self._cur_bars[-1].close
        day_high = self._cur_high
        day_low = self._cur_low

        self._prev_day = PreviousDayOhlc(
            session_date=self._cur_date,
            open=day_open,
            high=day_high,
            low=day_low,
            close=day_close,
        )
        self._prev_daily_atr = self._daily_atr.update(day_high, day_low, day_close)

        self._history.append(
            CompletedSessionHistory(
                session_date=self._cur_date,
                open_anchor=self._cur_open_anchor,
                cum_highs=tuple(self._cur_cum_highs),
                cum_lows=tuple(self._cur_cum_lows),
                day_high=day_high,
                day_low=day_low,
                day_close=day_close,
            )
        )

    def _compute_regime(self) -> tuple[str, Decimal | None]:
        if self._prev_day is None or self._prev_daily_atr is None or self._prev_day.close <= 0:
            return "NORM", None
        pct = (self._prev_daily_atr / self._prev_day.close) * Decimal(100)
        if pct < Decimal("0.4"):
            return "LOW", pct
        if pct > Decimal("2.0"):
            return "HIGH", pct
        return "NORM", pct

    def update(self, bar: Bar) -> SessionContextSnapshot:
        """Advance M1 context on a confirmed 1-minute bar close."""
        ist_dt = to_ist(bar.ts)
        bar_date = ist_dt.date()
        bar_time = ist_dt.time()

        if self._cur_date is not None and bar_date != self._cur_date:
            self._finalize_current_session()
            self._cur_date = None
            self._cur_anchor = None
            self._cur_bars = []
            self._cur_cum_highs = []
            self._cur_cum_lows = []

        if self._cur_date is None:
            self._cur_date = bar_date
            self._cur_anchor = bar
            self._cur_open_anchor = bar.close
            self._cur_bars = [bar]
            self._cur_high = bar.high
            self._cur_low = bar.low
            self._cur_cum_highs = [bar.high]
            self._cur_cum_lows = [bar.low]
        else:
            self._cur_bars.append(bar)
            self._cur_high = max(self._cur_high, bar.high)
            self._cur_low = min(self._cur_low, bar.low)
            self._cur_cum_highs.append(self._cur_high)
            self._cur_cum_lows.append(self._cur_low)

        m = len(self._cur_bars)

        atr20_raw = self._atr20_1m.update(bar.high, bar.low, bar.close)
        bar_range = max(bar.high - bar.low, bar.close * Decimal("0.001"), Decimal("0.01"))
        atr20 = max(atr20_raw if atr20_raw is not None else bar_range, Decimal("0.01"))
        adx14 = self._adx14_1m.update(bar.high, bar.low, bar.close)

        prior_vols = list(self._vol_window)
        self._vol_window.append(Decimal(bar.volume))
        if len(self._vol_window) >= 20:
            sma_vol20 = sum(self._vol_window, Decimal(0)) / Decimal(20)
        elif prior_vols:
            sma_vol20 = sum(prior_vols, Decimal(0)) / Decimal(len(prior_vols))
        else:
            sma_vol20 = Decimal(bar.volume)

        regime, daily_atr_pct = self._compute_regime()
        prev_bar = self._prev_bar
        self._prev_bar = bar

        assert self._cur_anchor is not None
        in_session = _SESSION_START <= bar_time <= _SESSION_END
        is_expiry = self.force_expiry or (bar_date in self.expiry_dates)

        return SessionContextSnapshot(
            session_date=bar_date,
            m=m,
            bar_time_ist=bar_time,
            in_session=in_session,
            open_anchor=self._cur_open_anchor,
            anchor_candle=self._cur_anchor,
            session_high=self._cur_high,
            session_low=self._cur_low,
            regime=regime,
            daily_atr_pct=daily_atr_pct,
            is_expiry=is_expiry,
            first_5_min_block=(m <= 5),
            late_session_block=(bar_time >= _LATE_ENTRY_BLOCK),
            square_off_due=(bar_time >= _SQUARE_OFF_TIME),
            atr20=atr20,
            adx14=adx14,
            sma_vol20=sma_vol20,
            prev_day=self._prev_day,
            prev_bar=prev_bar,
        )

"""Strategy base class: lifecycle hooks, order helpers, indicator registry."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_DOWN, Decimal

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.context import StrategyContext
from tantra_strategies.sdk.indicators import (
    ATR,
    EMA,
    RSI,
    SMA,
    AdrPct,
    BollingerBands,
    ChandelierExit,
    Indicator,
)
from tantra_strategies.sdk.order import (
    OrderEvent,
    OrderRequest,
    OrderSide,
    OrderType,
)
from tantra_strategies.sdk.parameter import Parameter
from tantra_strategies.sdk.portfolio import CashFlowEvent, PortfolioBaseline, PortfolioUnavailable
from tantra_strategies.sdk.stop_protection import StopProtection, StopUpdate, TrailMode
from tantra_strategies.sdk.tick import Tick
from tantra_strategies.sdk.trade_plan import TradeAction, TradeActionKind
from tantra_strategies.sdk.universe import (
    InstrumentClassification,
    ScreenQuery,
    ScreenResult,
)


class IndicatorRegistry:
    """Per-(instrument, kind, params) indicator store.

    A strategy requests ``self.indicators.sma("NSE:NIFTY50-INDEX", 20)`` once
    in ``on_start``; the same streaming instance is then fed by every bar.
    """

    def __init__(self) -> None:
        self._store: dict[tuple[object, ...], Indicator | BollingerBands | ChandelierExit] = {}

    def sma(self, instrument: str, period: int) -> SMA:
        return self._get(("sma", instrument, period), SMA(period))  # type: ignore[return-value]

    def ema(self, instrument: str, period: int) -> EMA:
        return self._get(("ema", instrument, period), EMA(period))  # type: ignore[return-value]

    def rsi(self, instrument: str, period: int = 14) -> RSI:
        return self._get(("rsi", instrument, period), RSI(period))  # type: ignore[return-value]

    def atr(self, instrument: str, period: int = 14) -> ATR:
        return self._get(("atr", instrument, period), ATR(period))  # type: ignore[return-value]

    def adr_pct(self, instrument: str, period: int = 20) -> AdrPct:
        return self._get(("adr_pct", instrument, period), AdrPct(period))  # type: ignore[return-value]

    def bollinger(
        self, instrument: str, period: int = 20, deviations: Decimal | int = 2
    ) -> BollingerBands:
        key = ("bollinger", instrument, period, str(deviations))
        if key not in self._store:
            self._store[key] = BollingerBands(period, deviations)
        return self._store[key]  # type: ignore[return-value]

    def chandelier_exit(
        self,
        instrument: str,
        period: int = 22,
        mult: Decimal | int | str = Decimal("3"),
    ) -> ChandelierExit:
        key = ("chandelier_exit", instrument, period, str(mult))
        if key not in self._store:
            self._store[key] = ChandelierExit(period, mult)
        return self._store[key]  # type: ignore[return-value]

    def _get(
        self, key: tuple[object, ...], indicator: Indicator | BollingerBands | ChandelierExit
    ) -> Indicator | BollingerBands | ChandelierExit:
        if key not in self._store:
            self._store[key] = indicator
        return self._store[key]


class Strategy:
    """Base class for Tantra strategies.

    Lifecycle hooks (Jesse-style): ``on_start``, ``on_bar``, ``on_tick``,
    ``on_order_event``, ``on_stop_update``, ``on_trade_action``,
    ``on_rebalance``, ``on_cashflow``, ``on_stop``. Orders are authored
    through ``self.buy`` / ``self.sell`` / ``self.partial_exit`` or
    ``self.submit``; indicators are declared in ``on_start`` via
    ``self.indicators``.
    """

    def __init__(self, **overrides: object) -> None:
        self._context: StrategyContext | None = None
        self._indicators = IndicatorRegistry()
        self._logger = logging.getLogger(f"{type(self).__module__}.{type(self).__name__}")
        cls = type(self)
        for name, value in overrides.items():
            descriptor = getattr(cls, name, None)
            if not isinstance(descriptor, Parameter):
                raise ValueError(f"unknown strategy parameter {name!r} for {cls.__name__}")
            setattr(self, name, value)

    # -- lifecycle hooks (overridable) -------------------------------------
    def on_start(self) -> None: ...
    def on_bar(self, bar: Bar) -> None: ...
    def on_tick(self, tick: Tick) -> None: ...
    def on_order_event(self, event: OrderEvent) -> None: ...
    def on_stop_update(self, event: StopUpdate) -> None: ...
    def on_trade_action(self, action: TradeAction) -> None: ...
    def on_rebalance(self, universe_snapshot: Sequence[str]) -> None: ...
    def on_stop(self) -> None: ...
    def on_cashflow(self, event: CashFlowEvent) -> None: ...

    # -- execution ----------------------------------------------------------
    def buy(
        self, instrument: str, quantity: Decimal | int | str, limit_price: Decimal | None = None
    ) -> OrderEvent:
        return self.submit(
            OrderRequest(
                instrument=instrument,
                side=OrderSide.BUY,
                quantity=self._qty(quantity),
                order_type=OrderType.MARKET if limit_price is None else OrderType.LIMIT,
                limit_price=limit_price,
                tag="strategy.buy",
            )
        )

    def sell(
        self, instrument: str, quantity: Decimal | int | str, limit_price: Decimal | None = None
    ) -> OrderEvent:
        return self.submit(
            OrderRequest(
                instrument=instrument,
                side=OrderSide.SELL,
                quantity=self._qty(quantity),
                order_type=OrderType.MARKET if limit_price is None else OrderType.LIMIT,
                limit_price=limit_price,
                tag="strategy.sell",
            )
        )

    def partial_exit(
        self,
        instrument: str,
        position_side: OrderSide,
        fraction: Decimal | int | str,
        *,
        limit_price: Decimal | None = None,
    ) -> OrderEvent:
        """Close ``fraction`` in ``(0, 1]`` of the current open position in ``instrument``."""
        frac = fraction if isinstance(fraction, Decimal) else Decimal(str(fraction))
        if not frac.is_finite() or frac <= 0 or frac > 1:
            raise ValueError(f"partial_exit fraction must be in (0, 1], got {fraction}")
        held = abs(self.position(instrument))
        if held <= 0:
            raise ValueError(f"partial_exit: no open position in {instrument}")
        qty = (held * frac).to_integral_value(rounding=ROUND_DOWN)
        if qty <= 0:
            qty = held * frac
        exit_side = OrderSide.SELL if position_side is OrderSide.BUY else OrderSide.BUY
        event = self.submit(
            OrderRequest(
                instrument=instrument,
                side=exit_side,
                quantity=qty,
                order_type=OrderType.MARKET if limit_price is None else OrderType.LIMIT,
                limit_price=limit_price,
                tag="strategy.partial_exit",
            )
        )
        self.on_trade_action(
            TradeAction(
                instrument=instrument,
                kind=TradeActionKind.PARTIAL_EXIT,
                side=exit_side,
                quantity=event.filled_quantity,
                price=event.price,
                reason="partial_exit",
            )
        )
        return event

    def bracket(
        self,
        instrument: str,
        *,
        position_side: OrderSide,
        quantity: Decimal | int | str,
        stop: Decimal,
        target: Decimal,
        group: str | None = None,
    ) -> tuple[OrderEvent, OrderEvent]:
        """Place OCO exit legs for an open position; returns ``(stop_event, target_event)``.

        Legs are on the side opposite ``position_side``: a ``STOP_MARKET`` at
        ``stop`` (tag ``bracket.stop``) and a ``LIMIT`` at ``target`` (tag
        ``bracket.target``) sharing one ``oco_group``. ``SimulatedContext``
        enforces the OCO natively and fills intrabar; live OCO enforcement is
        delegated to the ``ExecutionGateway`` (runtime synthetic-OCO).
        """
        self._bracket_count = getattr(self, "_bracket_count", 0) + 1
        oco = group if group is not None else f"bracket-{self._bracket_count}"
        exit_side = OrderSide.SELL if position_side is OrderSide.BUY else OrderSide.BUY
        qty = self._qty(quantity)
        stop_event = self.submit(
            OrderRequest(
                instrument=instrument,
                side=exit_side,
                quantity=qty,
                order_type=OrderType.STOP_MARKET,
                stop_price=stop,
                tag="bracket.stop",
                oco_group=oco,
            )
        )
        target_event = self.submit(
            OrderRequest(
                instrument=instrument,
                side=exit_side,
                quantity=qty,
                order_type=OrderType.LIMIT,
                limit_price=target,
                tag="bracket.target",
                oco_group=oco,
            )
        )
        return stop_event, target_event

    def submit(self, request: OrderRequest) -> OrderEvent:
        context = self._require_context()
        event = context.submit(request)
        self.on_order_event(event)
        return event

    def position(self, instrument: str) -> Decimal:
        context = self._require_context()
        return context.position(instrument)

    def current_price(self, instrument: str) -> Decimal:
        return self._require_context().current_price(instrument)

    def cash(self) -> Decimal:
        return self._require_context().cash()

    def equity(self) -> Decimal:
        """Mark-to-market account equity (cash + open positions valued at current price)."""
        context = self._require_context()
        total = context.cash()
        positions = getattr(context, "_positions", None)
        if isinstance(positions, dict):
            for inst, qty in positions.items():
                if qty != 0:
                    total += Decimal(qty) * context.current_price(str(inst))
        return total

    def portfolio_baseline(self) -> PortfolioBaseline:
        return self._require_context().portfolio_baseline()

    def universe(self, name: str, as_of: date | None = None) -> list[str]:
        return self._require_context().universe(name, as_of=as_of)

    def classification(self, instrument: str) -> InstrumentClassification:
        return self._require_context().classification(instrument)

    def screen(self, query: str | ScreenQuery) -> ScreenResult:
        return self._require_context().screen(query)

    def stop_loss(
        self,
        side: OrderSide,
        level_band: tuple[Decimal, Decimal],
        buffer_atr: Decimal,
    ) -> StopProtection:
        """Initial SL beyond the level band (long: band_low - buffer; short: band_high + buffer)."""
        band_low, band_high = level_band
        if not isinstance(band_low, Decimal):
            band_low = Decimal(str(band_low))
        if not isinstance(band_high, Decimal):
            band_high = Decimal(str(band_high))
        if not isinstance(buffer_atr, Decimal):
            buffer_atr = Decimal(str(buffer_atr))
        if band_low >= band_high:
            raise ValueError("level band must satisfy band_low < band_high")
        if buffer_atr < 0:
            raise ValueError("buffer_atr must be >= 0")
        sl = band_low - buffer_atr if side is OrderSide.BUY else band_high + buffer_atr
        if band_low < sl < band_high:
            raise ValueError("stop inside level band")
        return StopProtection(sl=sl)

    def trail_stop(
        self,
        side: OrderSide,
        stop: StopProtection,
        *,
        atr: Decimal | None = None,
        extreme: Decimal | None = None,
        swing_level: Decimal | None = None,
        entry_price: Decimal | None = None,
        current_price: Decimal | None = None,
        instrument: str | None = None,
    ) -> StopProtection:
        """Return the updated StopProtection after trailing (ATR or SWING).

        When ``entry_price`` and ``current_price`` are provided and
        ``stop.activation_after_r > 0``, trailing remains inactive until
        unrealized favorable excursion reaches ``activation_after_r * 1R``.
        """
        if stop.trail is TrailMode.OFF:
            return stop
        if entry_price is not None and current_price is not None and stop.activation_after_r > 0:
            one_r = abs(entry_price - stop.sl)
            if one_r > 0:
                progress_r = (
                    (current_price - entry_price)
                    if side is OrderSide.BUY
                    else (entry_price - current_price)
                ) / one_r
                if progress_r < stop.activation_after_r:
                    return stop
        if stop.trail is TrailMode.ATR:
            if atr is None or extreme is None:
                raise ValueError("ATR trail requires atr and extreme")
            if not isinstance(atr, Decimal):
                atr = Decimal(str(atr))
            if not isinstance(extreme, Decimal):
                extreme = Decimal(str(extreme))
            distance = stop.trail_distance * atr
            if side is OrderSide.BUY:
                new_sl = max(stop.sl, extreme - distance)
            else:
                new_sl = min(stop.sl, extreme + distance)
        else:
            if swing_level is None:
                raise ValueError("SWING trail requires swing_level")
            if not isinstance(swing_level, Decimal):
                swing_level = Decimal(str(swing_level))
            if side is OrderSide.BUY:
                new_sl = max(stop.sl, swing_level)
            else:
                new_sl = min(stop.sl, swing_level)
        if new_sl != stop.sl and instrument is not None:
            self.on_trade_action(
                TradeAction(
                    instrument=instrument,
                    kind=TradeActionKind.STOP_UPDATED,
                    side=side,
                    new_stop=new_sl,
                    old_stop=stop.sl,
                    reason="trail_stop",
                )
            )
        return StopProtection(
            sl=new_sl,
            trail=stop.trail,
            trail_distance=stop.trail_distance,
            activation_after_r=stop.activation_after_r,
        )

    def _emit_stop_update(
        self,
        instrument: str,
        side: OrderSide,
        new_stop: Decimal,
        old_stop: Decimal | None = None,
    ) -> None:
        """Build a StopUpdate and dispatch it to on_stop_update."""
        self.on_stop_update(
            StopUpdate(
                instrument=instrument,
                side=side,
                new_stop=new_stop,
                old_stop=old_stop,
            )
        )

    @property
    def indicators(self) -> IndicatorRegistry:
        return self._indicators

    @property
    def logger(self) -> logging.Logger:
        return self._logger

    # -- harness ------------------------------------------------------------
    def run(
        self,
        context: StrategyContext,
        bars: list[Bar],
        cashflows: Sequence[CashFlowEvent] = (),
    ) -> None:
        """Drive the strategy through a bar sequence (sim or live parity)."""
        drive = getattr(context, "run", None)
        if drive is not None:
            if cashflows:
                drive(self, bars, cashflows=cashflows)
            else:
                drive(self, bars)
        else:
            if cashflows:
                raise PortfolioUnavailable("context cannot deliver cash flows (gap 0020)")
            self._context = context
            self.on_start()
            for bar in bars:
                self.on_bar(bar)
            self.on_stop()

    def run_ticks(self, context: StrategyContext, ticks: list[Tick]) -> None:
        """Drive the strategy through a tick sequence (sim or live parity)."""
        drive = getattr(context, "run_ticks", None)
        if drive is not None:
            drive(self, ticks)
        else:
            self._context = context
            self.on_start()
            for tick in ticks:
                self.on_tick(tick)
            self.on_stop()

    def _require_context(self) -> StrategyContext:
        if self._context is None:
            raise RuntimeError("strategy has no execution context; call run(context, bars)")
        return self._context

    @staticmethod
    def _qty(value: Decimal | int | str) -> Decimal:
        return value if isinstance(value, Decimal) else Decimal(str(value))

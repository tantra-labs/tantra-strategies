"""Bridge a ``tantra`` wheel strategy host to an SDK :class:`Strategy`.

The SDK strategy runs against a private :class:`SimulatedContext`. After every
bar the bridge *reconciles positions*: it sends the wheel host the signed delta
between the SDK position (which only moves on fills) and the host position.
Resting orders (e.g. OCO bracket legs) are therefore never forwarded until they
fill, a fill that arrives while the host is ``busy`` is retried on the next bar
instead of being lost, and an SDK exit can never open an unintended host short.

ADVISORY ONLY (tantra-strategies gap 0009): fills, stops, bracket legs and
rejections are simulated by the private simulator, not the host's, so
host-side rejections, partial fills and slippage never reach the strategy.
Bridges refuse to start unless constructed with ``advisory=True``.

This module deliberately does not import the ``tantra`` wheel at import time;
the wheel side is typed structurally with strictly typed :class:`typing.Protocol`
interfaces (gap 0017).
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Generic, Protocol, TypeVar, cast

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.context import SimulatedContext
from tantra_strategies.sdk.portfolio import CashFlowEvent, PortfolioBaseline
from tantra_strategies.sdk.scene import OverlayScene
from tantra_strategies.sdk.strategy import Strategy

_log = logging.getLogger("tantra.wheel_bridge")

NumericScalar = Decimal | int | str
TimestampValue = dt.datetime | int | str


class AdvisoryBridgeRefused(RuntimeError):
    """Raised when a wheel bridge starts without acknowledging it is advisory-only."""


def _check_advisory(advisory: bool) -> None:
    if not advisory:
        raise AdvisoryBridgeRefused(
            "the wheel bridge runs the strategy on a private simulator — fills, stops and "
            "rejections are simulated, not the host's; pass advisory=True to acknowledge "
            "(tantra-strategies gap 0009)"
        )
    _log.warning("wheel bridge is advisory-only: fills are simulated, not host-driven (gap 0009)")


class WheelInstrument(Protocol):
    @property
    def symbol(self) -> str: ...
    @property
    def exchange(self) -> object: ...


_Inst = TypeVar("_Inst", bound=WheelInstrument)
_Inst_co = TypeVar("_Inst_co", bound=WheelInstrument, covariant=True)
_Inst_contra = TypeVar("_Inst_contra", bound=WheelInstrument, contravariant=True)


class WheelMoney(Protocol):
    @property
    def currency(self) -> object: ...
    @property
    def amount(self) -> NumericScalar: ...


class WheelBaseline(Protocol[_Inst]):
    @property
    def holdings_value(self) -> Mapping[_Inst, WheelMoney]: ...
    @property
    def sectors(self) -> Mapping[_Inst, str]: ...
    @property
    def sector_caps(self) -> Mapping[str, Decimal]: ...
    @property
    def default_sector_cap(self) -> Decimal | None: ...


class WheelCashFlow(Protocol):
    @property
    def date(self) -> dt.date: ...
    @property
    def amount(self) -> WheelMoney: ...
    @property
    def installment(self) -> int: ...


class WheelContext(Protocol[_Inst_contra]):
    def busy(self, instrument_id: _Inst_contra, /) -> bool: ...
    def cash(self) -> WheelMoney: ...
    def portfolio_baseline(self) -> WheelBaseline[WheelInstrument] | None: ...


class WheelBar(Protocol[_Inst_co]):
    @property
    def instrument_id(self) -> _Inst_co: ...
    @property
    def ts(self) -> TimestampValue: ...
    @property
    def open(self) -> NumericScalar: ...
    @property
    def high(self) -> NumericScalar: ...
    @property
    def low(self) -> NumericScalar: ...
    @property
    def close(self) -> NumericScalar: ...


class WheelHost(Protocol[_Inst_contra]):
    def buy(self, instrument_id: _Inst_contra, quantity: Decimal, /) -> object: ...

    def sell(self, instrument_id: _Inst_contra, quantity: Decimal, /) -> object: ...

    def position(self, instrument_id: _Inst_contra, /) -> NumericScalar: ...


class SceneEmittingStrategy(Protocol):
    def emit_scene(self) -> OverlayScene: ...


def _as_sdk_instrument(symbol: str, exchange: str) -> str:
    return symbol if ":" in symbol else f"{exchange}:{symbol}"


def _coerce_datetime(ts: object) -> dt.datetime:
    """Normalise a wheel bar timestamp to an aware UTC ``datetime``."""
    if isinstance(ts, dt.datetime):
        return ts
    if isinstance(ts, int) and not isinstance(ts, bool):
        seconds, nanos = divmod(ts, 1_000_000_000)
        return dt.datetime.fromtimestamp(seconds, tz=dt.UTC) + dt.timedelta(
            microseconds=nanos // 1_000
        )
    return dt.datetime.fromisoformat(str(ts))


class WheelSdkBridge:
    """Run an SDK strategy inside a wheel strategy host."""

    def __init__(
        self,
        factory: Callable[[str], Strategy],
        *,
        symbol: str,
        exchange: str,
        empty_scene_id: str,
        advisory: bool = False,
    ) -> None:
        self._advisory = advisory
        self._factory = factory
        self._config_symbol = symbol
        self._instrument = _as_sdk_instrument(symbol, exchange)
        self._empty_scene_id = empty_scene_id
        self._sim = SimulatedContext()
        self._strategy: Strategy | None = None
        self._bars_seen = 0

    @property
    def sdk_strategy(self) -> Strategy | None:
        return self._strategy

    @property
    def instrument(self) -> str:
        return self._instrument

    def start(self) -> None:
        _check_advisory(self._advisory)
        self._sim = SimulatedContext()
        self._bars_seen = 0
        self._build()

    def _build(self) -> None:
        strategy = self._factory(self._instrument)
        strategy._context = self._sim
        strategy.on_start()
        self._strategy = strategy

    def on_wheel_bar(self, host: WheelHost[_Inst], bar: WheelBar[_Inst]) -> None:
        if self._strategy is None:
            self.start()
        assert self._strategy is not None

        iid = bar.instrument_id
        bar_instrument = f"{iid.exchange}:{iid.symbol}"
        if bar_instrument != self._instrument and iid.symbol != self._config_symbol:
            if self._bars_seen:
                return
            self._instrument = bar_instrument
            self._build()
        assert self._strategy is not None

        sdk_bar = Bar(
            instrument=self._instrument,
            ts=_coerce_datetime(bar.ts),
            open=Decimal(str(bar.open)),
            high=Decimal(str(bar.high)),
            low=Decimal(str(bar.low)),
            close=Decimal(str(bar.close)),
            volume=int(getattr(bar, "volume", 0)),
        )
        self._bars_seen += 1
        self._sim.feed(sdk_bar)
        for event in self._sim._drain_outbox():
            self._strategy.on_order_event(event)
        self._strategy.on_bar(sdk_bar)
        self.reconcile(host, iid)

    def reconcile(self, host: WheelHost[_Inst], iid: _Inst) -> None:
        """Bring the host position to the SDK position (no-op while the host is busy)."""
        ctx = cast(WheelContext[_Inst] | None, getattr(host, "ctx", None))
        if ctx is not None and ctx.busy(iid):
            return  # pending host intent: retry on the next bar, never drop the delta
        target = self._sim.position(self._instrument)
        held = Decimal(str(host.position(iid)))
        delta = target - held
        if delta > 0:
            host.buy(iid, delta)
        elif delta < 0:
            host.sell(iid, -delta)

    def emit_scene(self) -> OverlayScene:
        if self._strategy is None:
            return OverlayScene(
                strategy_id=self._empty_scene_id, symbol=self._instrument, timeframe="1m"
            )
        return cast(SceneEmittingStrategy, self._strategy).emit_scene()

    def stop(self) -> None:
        if self._strategy is not None:
            self._strategy.on_stop()


def _require_inr(currency: object, what: str) -> None:
    """The SDK simulates in INR only; refuse anything else instead of relabelling it."""
    code = str(getattr(currency, "value", currency)).upper()
    if code != "INR":
        raise ValueError(f"{what} is in {code}; the SDK bridge supports INR only")


class BasketWheelSdkBridge(Generic[_Inst]):
    """Run a multi-instrument SDK strategy inside a wheel strategy host.

    Mirrors :class:`WheelSdkBridge` for baskets: every wheel bar is mapped to an SDK
    instrument (``EXCHANGE:SYMBOL``), the SDK strategy runs against a private
    :class:`SimulatedContext` seeded from the host's cash and portfolio baseline, cash-flow
    deposits are forwarded to ``on_cashflow``, and every known instrument is reconciled.

    Caveat: the SDK simulator fills at the bar close / deposit, while the host fills at the
    next open with costs, so host cash can run short and reject a mirrored buy; the bridge
    retries the remaining delta on later bars.
    """

    def __init__(self, factory: Callable[[], Strategy], *, advisory: bool = False) -> None:
        self._advisory = advisory
        self._factory = factory
        self._sim = SimulatedContext()
        self._strategy: Strategy | None = None
        self._iids: dict[str, _Inst] = {}

    @property
    def sdk_strategy(self) -> Strategy | None:
        return self._strategy

    def start(self, host: WheelHost[_Inst]) -> None:
        _check_advisory(self._advisory)
        self._sim = SimulatedContext()
        self._iids = {}
        ctx = cast(WheelContext[_Inst] | None, getattr(host, "ctx", None))
        if ctx is not None:
            cash = ctx.cash()
            _require_inr(cash.currency, "host cash")
            self._sim.seed_cash(Decimal(str(cash.amount)))
            baseline = ctx.portfolio_baseline()
            if baseline is not None:
                for value in baseline.holdings_value.values():
                    _require_inr(value.currency, "host holding value")
                self._sim.seed_portfolio_baseline(
                    PortfolioBaseline(
                        holdings_value={
                            f"{iid.exchange}:{iid.symbol}": Decimal(str(m.amount))
                            for iid, m in baseline.holdings_value.items()
                        },
                        sectors={
                            f"{iid.exchange}:{iid.symbol}": sector
                            for iid, sector in baseline.sectors.items()
                        },
                        sector_caps=dict(baseline.sector_caps),
                        default_sector_cap=baseline.default_sector_cap,
                    )
                )
        strategy = self._factory()
        strategy._context = self._sim
        strategy.on_start()
        self._strategy = strategy

    def on_wheel_bar(self, host: WheelHost[_Inst], bar: WheelBar[_Inst]) -> None:
        if self._strategy is None:
            self.start(host)
        assert self._strategy is not None
        iid = bar.instrument_id
        instrument = f"{iid.exchange}:{iid.symbol}"
        self._iids[instrument] = iid
        sdk_bar = Bar(
            instrument=instrument,
            ts=_coerce_datetime(bar.ts),
            open=Decimal(str(bar.open)),
            high=Decimal(str(bar.high)),
            low=Decimal(str(bar.low)),
            close=Decimal(str(bar.close)),
            volume=int(getattr(bar, "volume", 0)),
        )
        self._sim.feed(sdk_bar)
        for event in self._sim._drain_outbox():
            self._strategy.on_order_event(event)
        self._strategy.on_bar(sdk_bar)
        self.reconcile_all(host)

    def on_wheel_cashflow(self, host: WheelHost[_Inst], flow: WheelCashFlow) -> None:
        _require_inr(flow.amount.currency, "cash flow")
        event = CashFlowEvent(
            date=flow.date,
            amount=Decimal(str(flow.amount.amount)),
            installment=flow.installment,
        )
        if self._strategy is None:
            self.start(host)
        else:
            self._sim.deposit(event)
        assert self._strategy is not None
        self._strategy.on_cashflow(event)
        for order_event in self._sim._drain_outbox():
            self._strategy.on_order_event(order_event)
        self.reconcile_all(host)

    def reconcile_all(self, host: WheelHost[_Inst]) -> None:
        """Bring every known host position to the SDK position (busy instruments retry later)."""
        ctx = cast(WheelContext[_Inst] | None, getattr(host, "ctx", None))
        for instrument in sorted(self._iids):
            iid = self._iids[instrument]
            if ctx is not None and ctx.busy(iid):
                continue
            delta = self._sim.position(instrument) - Decimal(str(host.position(iid)))
            if delta > 0:
                host.buy(iid, delta)
            elif delta < 0:
                held = Decimal(str(host.position(iid)))
                quantity = min(-delta, max(held, Decimal(0)))
                if quantity > 0:
                    host.sell(iid, quantity)

    def stop(self) -> None:
        if self._strategy is not None:
            self._strategy.on_stop()

"""Live / feed-backed execution context: strategy-side parity seam (gap 0002).

The canonical Rust traits are owned by ``tantra-market`` (``MarketDataFeed``)
and ``tantra-exec`` (``ExecutionGateway``); the production wiring that bridges
this Python seam to those actors is tracked by gap 0002 (cross-repo).
"""

from __future__ import annotations

import dataclasses
import logging
from datetime import date
from decimal import Decimal
from typing import Protocol, runtime_checkable

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.context import LevelsUnavailable, OptionsUnavailable
from tantra_strategies.sdk.idempotency import ClientOrderIdAllocator, RecentOrderIds
from tantra_strategies.sdk.levels import LevelMap, OptionsSnapshot
from tantra_strategies.sdk.order import (
    OrderEvent,
    OrderRequest,
    OrderSide,
    OrderStatus,
)
from tantra_strategies.sdk.portfolio import (
    PortfolioBaseline,
    PortfolioPort,
    PortfolioUnavailable,
)
from tantra_strategies.sdk.tick import Tick
from tantra_strategies.sdk.universe import (
    ClassificationUnavailable,
    InstrumentClassification,
    ScreenQuery,
    ScreenResult,
    ScreenUnavailable,
    UniverseUnavailable,
)


@runtime_checkable
class MarketDataFeed(Protocol):
    """Canonical feed seam: live prices (mirrors ``tantra-market`` ``MarketDataFeed``)."""

    def current_price(self, instrument: str) -> Decimal: ...


@runtime_checkable
class ExecutionGateway(Protocol):
    """Canonical execution seam: order submission (mirrors ``tantra-exec`` ``ExecutionGateway``)."""

    def submit(self, request: OrderRequest) -> OrderEvent: ...


@runtime_checkable
class CancellableGateway(Protocol):
    """Optional gateway capability: cancel a resting order (tantra-strategies gap 0009)."""

    def cancel(self, order_id: str) -> OrderEvent: ...


@runtime_checkable
class OpenOrdersGateway(Protocol):
    """Optional gateway capability: list the host's open orders (gap 0009)."""

    def open_orders(self) -> list[OrderRequest]: ...


@runtime_checkable
class PositionsGateway(Protocol):
    """Optional gateway capability: authoritative position snapshot (gap 0009)."""

    def positions(self) -> dict[str, Decimal]: ...


@runtime_checkable
class EventSourceGateway(Protocol):
    """Optional gateway capability: drain asynchronous broker events (late fills, gap 0009)."""

    def drain_events(self) -> list[OrderEvent]: ...


class CancelUnsupported(RuntimeError):
    """The gateway cannot cancel / list orders.

    Resting-order cancel needs gateway cancel; tantra-strategies gap 0009.
    """


_FILLING = (OrderStatus.COMPLETE, OrderStatus.PARTIALLY_FILLED)


class LiveContext:
    """Feed + gateway backed execution context for live / paper trading.

    Orders are routed through the injected ``ExecutionGateway``; fills update
    exact ``Decimal`` positions. Prices come from the ``MarketDataFeed`` with a
    locally fed fallback (``feed_bar`` / ``feed_tick``).
    """

    def __init__(
        self,
        feed: MarketDataFeed,
        gateway: ExecutionGateway,
        logger: logging.Logger | None = None,
        portfolio: PortfolioPort | None = None,
        *,
        strategy_id: str = "default",
    ) -> None:
        self._allocator = ClientOrderIdAllocator(strategy_id)
        self._recent = RecentOrderIds()
        self._feed = feed
        self._gateway = gateway
        self._portfolio = portfolio
        self._prices: dict[str, Decimal] = {}
        self._positions: dict[str, Decimal] = {}
        self._filled: dict[str, Decimal] = {}
        self._seen: set[tuple[str, OrderStatus, Decimal]] = set()
        self._pending: list[OrderEvent] = []
        self.events: list[OrderEvent] = []
        self.orders: list[OrderRequest] = []
        self.logger = logger or logging.getLogger("tantra.live")

    def feed_bar(self, bar: Bar) -> None:
        """Record a bar close as the locally known price."""
        self._allocator.observe(bar.instrument, bar.ts)
        self._prices[bar.instrument] = bar.close

    def feed_tick(self, tick: Tick) -> None:
        """Record a tick's last price as the locally known price."""
        self._allocator.observe(tick.instrument, tick.ts)
        self._prices[tick.instrument] = tick.last_price

    def current_price(self, instrument: str) -> Decimal:
        try:
            return self._feed.current_price(instrument)
        except KeyError:
            price = self._prices.get(instrument)
            if price is None:
                raise
            return price

    def position(self, instrument: str) -> Decimal:
        return self._positions.get(instrument, Decimal(0))

    def level_map(self) -> LevelMap:
        raise LevelsUnavailable("no level feed wired; tracked by tantra-market/docs/gaps/0005")

    def options_snapshot(self, instrument: str, expiry: str | None = None) -> OptionsSnapshot:
        raise OptionsUnavailable(
            f"no options feed wired for {instrument} expiry={expiry}; "
            "tracked by tantra-data/docs/gaps/0016"
        )

    def universe(self, name: str, as_of: date | None = None) -> list[str]:
        raise UniverseUnavailable(
            f"no universe feed wired for {name!r} (as_of={as_of}); "
            "tracked by tantra-data/docs/gaps/0009"
        )

    def classification(self, instrument: str) -> InstrumentClassification:
        raise ClassificationUnavailable(
            f"no classification feed wired for {instrument!r}; "
            "tracked by tantra-data/docs/plans/0002"
        )

    def screen(self, query: str | ScreenQuery) -> ScreenResult:
        key = query if isinstance(query, str) else query.key()
        raise ScreenUnavailable(
            f"no screener feed wired for {key!r}; tracked by tantra-data/docs/plans/0010"
        )

    def _port(self) -> PortfolioPort:
        if self._portfolio is None:
            raise PortfolioUnavailable(
                "no PortfolioPort wired into LiveContext; "
                "pass portfolio=RuntimePortfolioPort(client)"
            )
        return self._portfolio

    def cash(self) -> Decimal:
        return self._port().cash()

    def portfolio_baseline(self) -> PortfolioBaseline:
        return self._port().baseline()

    def submit(self, request: OrderRequest) -> OrderEvent:
        request = self._allocator.assign(request)
        cid = request.client_order_id
        if cid is None:  # assign() always sets an id; guard survives python -O
            raise RuntimeError("client order id allocation failed")
        prior = self._recent.prior_event(request)
        if prior is not None:
            self.logger.debug("duplicate client_order_id %s ignored", cid)
            return prior
        self.orders.append(request)
        event = self._gateway.submit(request)
        if event.client_order_id is None:
            event = dataclasses.replace(event, client_order_id=cid)
        self._recent.remember(request, event)
        self.events.append(event)
        # ``Strategy.submit`` already delivers this event to ``on_order_event``; do not queue it.
        self._ingest(event, queue=False)
        return event

    def _ingest(self, event: OrderEvent, *, queue: bool = True) -> bool:
        """Apply an event's incremental fill and queue it for dispatch; False if duplicate."""
        key_id = event.client_order_id or event.order_id
        key = (key_id, event.status, event.filled_quantity)
        if key in self._seen:
            return False
        self._seen.add(key)
        if event.status in _FILLING:
            delta = event.filled_quantity - self._filled.get(key_id, Decimal(0))
            if delta > 0:
                self._filled[key_id] = event.filled_quantity
                signed = delta if event.side is OrderSide.BUY else -delta
                self._positions[event.instrument] = (
                    self._positions.get(event.instrument, Decimal(0)) + signed
                )
        if queue:
            self._pending.append(event)
        return True

    def poll_events(self) -> list[OrderEvent]:
        """Drain late gateway events (when supported), apply them, return the new ones."""
        if isinstance(self._gateway, EventSourceGateway):
            for event in self._gateway.drain_events():
                if self._ingest(event):
                    self.events.append(event)
        return self._take_pending()

    def _take_pending(self) -> list[OrderEvent]:
        pending, self._pending = self._pending, []
        return pending

    def _dispatch(self, strategy: object) -> None:
        events = self.poll_events()
        handler = getattr(strategy, "on_order_event", None)
        if handler is not None:
            for event in events:
                handler(event)

    def cancel(self, order_id: str) -> OrderEvent:
        """Cancel a resting order via the gateway; optional capability (gap 0009)."""
        if not isinstance(self._gateway, CancellableGateway):
            raise CancelUnsupported(
                "resting-order cancel needs gateway cancel; tantra-strategies gap 0009"
            )
        event = self._gateway.cancel(order_id)
        self.events.append(event)
        self._ingest(event)
        return event

    def open_orders(self) -> list[OrderRequest]:
        if not isinstance(self._gateway, OpenOrdersGateway):
            raise CancelUnsupported(
                "open-order view needs gateway open_orders; tantra-strategies gap 0009"
            )
        return self._gateway.open_orders()

    def resync(self) -> None:
        """Adopt the gateway's position snapshot when supported (no-op otherwise)."""
        if isinstance(self._gateway, PositionsGateway):
            self._positions = dict(self._gateway.positions())
            self.logger.info("resync adopted %d gateway positions", len(self._positions))

    def run(self, strategy: object, bars: list[Bar]) -> None:
        """Drive a strategy through a bar sequence via the live feed."""
        strategy._context = self  # type: ignore[attr-defined]
        self.resync()
        strategy.on_start()  # type: ignore[attr-defined]
        for bar in bars:
            self.feed_bar(bar)
            self._dispatch(strategy)
            strategy.on_bar(bar)  # type: ignore[attr-defined]
        self._dispatch(strategy)
        strategy.on_stop()  # type: ignore[attr-defined]

    def run_ticks(self, strategy: object, ticks: list[Tick]) -> None:
        """Drive a strategy through a tick sequence via the live feed."""
        strategy._context = self  # type: ignore[attr-defined]
        self.resync()
        strategy.on_start()  # type: ignore[attr-defined]
        for tick in ticks:
            self.feed_tick(tick)
            self._dispatch(strategy)
            strategy.on_tick(tick)  # type: ignore[attr-defined]
        self._dispatch(strategy)
        strategy.on_stop()  # type: ignore[attr-defined]

"""Execution contexts: protocol + deterministic simulated harness."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any, Protocol, runtime_checkable

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.idempotency import ClientOrderIdAllocator, RecentOrderIds
from tantra_strategies.sdk.levels import LevelMap, OptionsSnapshot
from tantra_strategies.sdk.order import (
    OrderEvent,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)
from tantra_strategies.sdk.portfolio import CashFlowEvent, PortfolioBaseline
from tantra_strategies.sdk.tick import Tick
from tantra_strategies.sdk.universe import (
    ClassificationUnavailable,
    InstrumentClassification,
    ScreenQuery,
    ScreenResult,
    ScreenUnavailable,
    UniverseUnavailable,
)

SimFillCostFn = Callable[[Any, Decimal, Decimal], Any]


class LevelsUnavailable(RuntimeError):
    """Level-map data unavailable. Upstream: tantra-core plan 0003 / tantra-market gap 0005."""


class OptionsUnavailable(RuntimeError):
    """Option-chain snapshot unavailable. Upstream: tantra-data gap 0016."""


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    """Tick and lot granularity for deterministic simulation (gap 0018)."""

    tick_size: Decimal
    lot_size: Decimal = Decimal(1)

    def __post_init__(self) -> None:
        if not isinstance(self.tick_size, Decimal):
            object.__setattr__(self, "tick_size", Decimal(str(self.tick_size)))
        if not isinstance(self.lot_size, Decimal):
            object.__setattr__(self, "lot_size", Decimal(str(self.lot_size)))
        if self.tick_size <= 0:
            raise ValueError("tick_size must be positive")
        if self.lot_size <= 0:
            raise ValueError("lot_size must be positive")

    def round_limit_price(self, price: Decimal, side: OrderSide) -> Decimal:
        rounding = ROUND_FLOOR if side is OrderSide.BUY else ROUND_CEILING
        return (price / self.tick_size).to_integral_value(rounding=rounding) * self.tick_size

    def round_stop_price(self, price: Decimal, side: OrderSide) -> Decimal:
        rounding = ROUND_FLOOR if side is OrderSide.SELL else ROUND_CEILING
        return (price / self.tick_size).to_integral_value(rounding=rounding) * self.tick_size


@runtime_checkable
class StrategyContext(Protocol):
    """The execution environment a strategy runs against (sim or live).

    Level-map, options, universe, classification, and screen surfaces degrade
    honestly: sim contexts are seedable; live contexts raise ``*Unavailable``
    when no feed is wired.

    ``cancel`` / ``open_orders`` are optional capabilities, not part of this
    Protocol: ``SimulatedContext`` has ``cancel``; ``LiveContext`` raises
    ``CancelUnsupported`` unless its gateway supports them (gap 0009).
    """

    def submit(self, request: OrderRequest) -> OrderEvent: ...
    def current_price(self, instrument: str) -> Decimal: ...
    def position(self, instrument: str) -> Decimal: ...
    def level_map(self) -> LevelMap: ...
    def options_snapshot(self, instrument: str, expiry: str | None = None) -> OptionsSnapshot: ...
    def cash(self) -> Decimal: ...
    def portfolio_baseline(self) -> PortfolioBaseline: ...
    def universe(self, name: str, as_of: date | None = None) -> list[str]: ...
    def classification(self, instrument: str) -> InstrumentClassification: ...
    def screen(self, query: str | ScreenQuery) -> ScreenResult: ...


def _eval_cost(
    cost_fn: SimFillCostFn, side: OrderSide, quantity: Decimal, price: Decimal
) -> Decimal:
    raw = cost_fn(side, quantity, price)
    amt = getattr(raw, "amount", raw)
    return amt if isinstance(amt, Decimal) else Decimal(str(amt))


class SimulatedContext:
    """Deterministic offline execution context (logic-test only).

    Logic-test only: bars fill deterministically without live exchange depth or
    latency; production runs execute against ``tantra-exec`` / ``tantra-runtime``.
    Market orders fill immediately at the current bar's close. Plain limit
    orders fill when the close has already crossed the limit, otherwise they
    rest and are re-checked on every subsequent bar's close. When an
    :class:`InstrumentSpec` is seeded, limit and stop prices are rounded to
    ``tick_size``; when ``fill_cost_fn`` is provided (for instance from
    ``tantra.backtest.resolve_fill_costs``), statutory/brokerage costs are
    deducted from cash and accumulated in ``total_fees``.

    ``STOP_MARKET`` orders and any order carrying an ``oco_group`` are filled
    intrabar against the bar range: a sell stop fills at ``min(open, stop)``
    when ``low <= stop``, a buy stop at ``max(open, stop)`` when
    ``high >= stop`` (gap-through fills at the open); an OCO sell limit fills at
    ``max(open, limit)`` when ``high >= limit``, a buy limit at
    ``min(open, limit)`` when ``low <= limit``. When one OCO leg fills, its
    siblings are removed and CANCELLED events are emitted; if several legs
    trigger on one bar the stop leg wins. Ticks are evaluated as a
    degenerate bar at the last price. Positions are exact ``Decimal``
    arithmetic.
    """

    def __init__(
        self,
        logger: logging.Logger | None = None,
        *,
        strategy_id: str = "default",
        fill_cost_fn: SimFillCostFn | None = None,
    ) -> None:
        self._allocator = ClientOrderIdAllocator(strategy_id)
        self._recent = RecentOrderIds()
        self._bars: dict[str, Bar] = {}
        self._prices: dict[str, Decimal] = {}
        self._positions: dict[str, Decimal] = {}
        self._resting: list[tuple[str, OrderRequest]] = []
        self._closed_groups: set[str] = set()
        self._outbox: list[OrderEvent] = []
        self._cash = Decimal(0)
        self._baseline = PortfolioBaseline()
        self._level_map: LevelMap | None = None
        self._options: dict[tuple[str, str | None], OptionsSnapshot] = {}
        self._options_history: dict[str, list[OptionsSnapshot]] = {}
        self._instrument_specs: dict[str, InstrumentSpec] = {}
        self._universes: dict[str, list[tuple[date | None, tuple[str, ...]]]] = {}
        self._classifications: dict[str, InstrumentClassification] = {}
        self._screens: dict[str, ScreenResult] = {}
        self._fill_cost_fn = fill_cost_fn
        self.total_fees = Decimal(0)
        self.events: list[OrderEvent] = []
        self.orders: list[OrderRequest] = []
        self.undelivered_cashflows: list[CashFlowEvent] = []
        self.logger = logger or logging.getLogger("tantra.strategy")

    def feed(self, bar: Bar) -> None:
        """Deliver a new bar; resting orders are evaluated (see class docstring)."""
        self._allocator.observe(bar.instrument, bar.ts)
        self._bars[bar.instrument] = bar
        self._prices[bar.instrument] = bar.close
        self._process_resting(bar.instrument, bar.open, bar.high, bar.low, bar.close)

    def feed_tick(self, tick: Tick) -> None:
        """Deliver a new tick; resting limit orders are evaluated at its price."""
        self._allocator.observe(tick.instrument, tick.ts)
        self._prices[tick.instrument] = tick.last_price
        last = tick.last_price
        self._process_resting(tick.instrument, last, last, last, last)

    def current_price(self, instrument: str) -> Decimal:
        price = self._prices.get(instrument)
        if price is None:
            raise KeyError(f"no price fed for {instrument}")
        return price

    def position(self, instrument: str) -> Decimal:
        return self._positions.get(instrument, Decimal(0))

    def seed_level_map(self, level_map: LevelMap) -> None:
        """Seed the level map the strategy will see via ``level_map()``."""
        self._level_map = level_map

    def seed_options(self, snapshot: OptionsSnapshot) -> None:
        """Seed an options snapshot, keyed by (instrument, expiry)."""
        self._options[(snapshot.instrument, snapshot.expiry)] = snapshot

    def seed_options_history(self, snapshots: Sequence[OptionsSnapshot]) -> None:
        """Seed chronological point-in-time option-chain snapshots for causal backtesting."""
        for snap in snapshots:
            if snap.as_of is None:
                raise ValueError("historical OptionsSnapshot must carry a non-None as_of timestamp")
            entries = self._options_history.setdefault(snap.instrument, [])
            entries.append(snap)
        for entries in self._options_history.values():
            entries.sort(key=lambda s: s.as_of or datetime.min)

    def seed_instrument_spec(self, instrument: str, spec: InstrumentSpec) -> None:
        """Seed tick/lot specification used to quantize order prices."""
        self._instrument_specs[instrument] = spec

    def seed_universe(
        self, name: str, symbols: Sequence[str], *, as_of: date | None = None
    ) -> None:
        """Seed a point-in-time index/basket membership snapshot."""
        entries = self._universes.setdefault(name, [])
        entries = [(d, syms) for d, syms in entries if d != as_of]
        entries.append((as_of, tuple(symbols)))
        entries.sort(key=lambda item: date.min if item[0] is None else item[0])
        self._universes[name] = entries

    def seed_classification(self, classification: InstrumentClassification) -> None:
        """Seed sector/industry/cap-bucket metadata for an instrument."""
        self._classifications[classification.instrument] = classification

    def seed_screen(self, key: str, result: ScreenResult) -> None:
        """Seed a preset or query screen result."""
        self._screens[key] = result

    def seed_cash(self, amount: Decimal) -> None:
        """Set the starting cash balance."""
        self._cash = amount

    def seed_portfolio_baseline(self, baseline: PortfolioBaseline) -> None:
        """Seed the existing-holdings baseline the strategy sees."""
        self._baseline = baseline

    def deposit(self, event: CashFlowEvent) -> None:
        """Credit a cash-flow event to the cash balance."""
        self._cash += event.amount

    def cash(self) -> Decimal:
        """Cash balance. May go negative: fills are never rejected for lack of cash."""
        return self._cash

    def portfolio_baseline(self) -> PortfolioBaseline:
        return self._baseline

    def level_map(self) -> LevelMap:
        if self._level_map is None:
            raise LevelsUnavailable(
                "no level map seeded; indicator feeds tracked by tantra-market/docs/gaps/0005"
            )
        return self._level_map

    def options_snapshot(self, instrument: str, expiry: str | None = None) -> OptionsSnapshot:
        snapshot = self._options.get((instrument, expiry))
        if snapshot is not None:
            return snapshot
        history = self._options_history.get(instrument)
        current_bar = self._bars.get(instrument)
        if history and current_bar is not None:
            eligible = [
                snap
                for snap in history
                if snap.as_of is not None
                and snap.as_of <= current_bar.ts
                and (expiry is None or snap.expiry == expiry)
            ]
            if eligible:
                return eligible[-1]
        raise OptionsUnavailable(
            f"no options snapshot for {instrument} expiry={expiry}; "
            "tracked by tantra-data/docs/gaps/0016"
        )

    def universe(self, name: str, as_of: date | None = None) -> list[str]:
        entries = self._universes.get(name)
        if not entries:
            raise UniverseUnavailable(
                f"no universe seeded for {name!r}; tracked by tantra-data/docs/gaps/0009"
            )
        if as_of is None:
            return list(entries[-1][1])
        eligible = [syms for d, syms in entries if d is None or d <= as_of]
        if not eligible:
            raise UniverseUnavailable(
                f"no universe snapshot for {name!r} as of {as_of.isoformat()}"
            )
        return list(eligible[-1])

    def classification(self, instrument: str) -> InstrumentClassification:
        cls_ = self._classifications.get(instrument)
        if cls_ is None:
            raise ClassificationUnavailable(
                f"no classification seeded for {instrument!r}; "
                "tracked by tantra-data/docs/plans/0002"
            )
        return cls_

    def screen(self, query: str | ScreenQuery) -> ScreenResult:
        key = query if isinstance(query, str) else query.key()
        res = self._screens.get(key)
        if res is None:
            raise ScreenUnavailable(
                f"no screen seeded for {key!r}; tracked by tantra-data/docs/plans/0010"
            )
        return res

    def _quantize_request(self, request: OrderRequest) -> OrderRequest:
        spec = self._instrument_specs.get(request.instrument)
        if spec is None:
            return request
        new_limit = (
            spec.round_limit_price(request.limit_price, request.side)
            if request.limit_price is not None
            else None
        )
        new_stop = (
            spec.round_stop_price(request.stop_price, request.side)
            if request.stop_price is not None
            else None
        )
        if new_limit == request.limit_price and new_stop == request.stop_price:
            return request
        return dataclasses.replace(
            request,
            limit_price=new_limit,
            stop_price=new_stop,
            trigger_price=new_stop,
        )

    def submit(self, request: OrderRequest) -> OrderEvent:
        request = self._allocator.assign(request)
        cid = request.client_order_id
        if cid is None:  # assign() always sets an id; guard survives python -O
            raise RuntimeError("client order id allocation failed")
        prior = self._recent.prior_event(request)
        if prior is not None:
            self.logger.debug("duplicate client_order_id %s ignored", cid)
            return prior
        quantized = self._quantize_request(request)
        event = self._submit_new(quantized, f"SIM-{cid}")
        self._recent.remember(request, event)
        return event

    def _submit_new(self, request: OrderRequest, order_id: str) -> OrderEvent:
        self.orders.append(request)
        price = self.current_price(request.instrument)

        if request.oco_group is not None and request.oco_group in self._closed_groups:
            return self._cancelled(order_id, request)
        if request.order_type is OrderType.MARKET:
            return self._fill(order_id, request, price)
        if request.order_type is OrderType.STOP_MARKET and request.stop_price is not None:
            stop = request.stop_price
            if (request.side is OrderSide.SELL and price <= stop) or (
                request.side is OrderSide.BUY and price >= stop
            ):
                return self._fill_leg(order_id, request, price)
            self._resting.append((order_id, request))
            return self._open_event(order_id, request)
        if request.limit_price is not None:
            crossed = (request.side is OrderSide.BUY and price <= request.limit_price) or (
                request.side is OrderSide.SELL and price >= request.limit_price
            )
            if request.order_type is OrderType.LIMIT and crossed:
                return self._fill_leg(order_id, request, request.limit_price)
            self._resting.append((order_id, request))
        return self._open_event(order_id, request)

    def _fill_leg(self, order_id: str, request: OrderRequest, price: Decimal) -> OrderEvent:
        """Immediate fill on submit; closes the request's OCO group, if any."""
        event = self._fill(order_id, request, price)
        if request.oco_group is not None:
            self._closed_groups.add(request.oco_group)
            self._cancel_group(request.oco_group)
        return event

    def _open_event(self, order_id: str, request: OrderRequest) -> OrderEvent:
        event = OrderEvent(
            order_id=order_id,
            instrument=request.instrument,
            side=request.side,
            status=OrderStatus.OPEN,
            quantity=request.quantity,
            filled_quantity=Decimal(0),
            price=None,
            client_order_id=request.client_order_id,
        )
        self.events.append(event)
        return event

    def run(
        self,
        strategy: object,
        bars: list[Bar],
        cashflows: Sequence[CashFlowEvent] = (),
    ) -> None:
        """Drive a strategy through a bar sequence deterministically.

        Each cash flow is delivered once, in date order, on the first bar whose date is
        on/after the event date (after the outbox drain, before ``on_bar``). Flows dated
        after the last bar are not delivered; they are left in ``undelivered_cashflows``.
        """
        strategy._context = self  # type: ignore[attr-defined]
        pending = sorted(cashflows, key=lambda e: (e.date, e.installment))
        strategy.on_start()  # type: ignore[attr-defined]
        last_universe: tuple[str, ...] | None = None
        uni_name = getattr(strategy, "universe_name", None) or getattr(strategy, "universe", None)
        on_rebalance = getattr(strategy, "on_rebalance", None)
        for bar in bars:
            self.feed(bar)
            for event in self._drain_outbox():
                strategy.on_order_event(event)  # type: ignore[attr-defined]
            if isinstance(uni_name, str) and uni_name and callable(on_rebalance):
                snap: tuple[str, ...] | None
                try:
                    snap = tuple(self.universe(uni_name, as_of=bar.ts.date()))
                except UniverseUnavailable:
                    snap = None
                if snap is not None and snap != last_universe:
                    last_universe = snap
                    on_rebalance(list(snap))
            while pending and pending[0].date <= bar.ts.date():
                flow = pending.pop(0)
                self.deposit(flow)
                strategy.on_cashflow(flow)  # type: ignore[attr-defined]
            strategy.on_bar(bar)  # type: ignore[attr-defined]
        self.undelivered_cashflows = list(pending)
        strategy.on_stop()  # type: ignore[attr-defined]

    # gap 0001 (tantra-strategies/docs/gaps/0001-*): tick dispatch entry point.
    def run_ticks(self, strategy: object, ticks: list[Tick]) -> None:
        """Drive a strategy through a tick sequence deterministically."""
        strategy._context = self  # type: ignore[attr-defined]
        strategy.on_start()  # type: ignore[attr-defined]
        for tick in ticks:
            self.feed_tick(tick)
            for event in self._drain_outbox():
                strategy.on_order_event(event)  # type: ignore[attr-defined]
            strategy.on_tick(tick)  # type: ignore[attr-defined]
        strategy.on_stop()  # type: ignore[attr-defined]

    # -- internals ----------------------------------------------------------
    def _process_resting(
        self, instrument: str, open_: Decimal, high: Decimal, low: Decimal, close: Decimal
    ) -> None:
        """Evaluate resting orders of ``instrument`` against an OHLC range."""
        triggered: list[tuple[str, OrderRequest, Decimal]] = []
        for order_id, request in self._resting:
            if request.instrument != instrument:
                continue
            fill_price = self._trigger_price(request, open_, high, low, close)
            if fill_price is not None:
                triggered.append((order_id, request, fill_price))
        if not triggered:
            return
        winners: list[tuple[str, OrderRequest, Decimal]] = []
        groups_done: set[str] = set()
        for entry in triggered:
            group = entry[1].oco_group
            if group is None:
                winners.append(entry)
            elif group not in groups_done:
                groups_done.add(group)
                legs = [e for e in triggered if e[1].oco_group == group]
                stops = [e for e in legs if e[1].order_type is OrderType.STOP_MARKET]
                winners.append((stops or legs)[0])
        filled_ids = {w[0] for w in winners}
        self._resting = [r for r in self._resting if r[0] not in filled_ids]
        for order_id, request, fill_price in winners:
            self._outbox.append(self._fill(order_id, request, fill_price))
            if request.oco_group is not None:
                self._closed_groups.add(request.oco_group)
                self._cancel_group(request.oco_group)

    @staticmethod
    def _trigger_price(
        request: OrderRequest, open_: Decimal, high: Decimal, low: Decimal, close: Decimal
    ) -> Decimal | None:
        """Fill price if the range triggers ``request``, else ``None``."""
        sell = request.side is OrderSide.SELL
        if request.order_type is OrderType.STOP_MARKET and request.stop_price is not None:
            stop = request.stop_price
            if sell:
                return min(open_, stop) if low <= stop else None
            return max(open_, stop) if high >= stop else None
        limit = request.limit_price
        if limit is None:
            return close
        if request.oco_group is not None:
            if sell:
                return max(open_, limit) if high >= limit else None
            return min(open_, limit) if low <= limit else None
        crossed = close >= limit if sell else close <= limit
        return limit if crossed else None

    def _cancel_group(self, group: str) -> None:
        keep: list[tuple[str, OrderRequest]] = []
        for order_id, request in self._resting:
            if request.oco_group == group:
                self._outbox.append(self._cancelled(order_id, request))
            else:
                keep.append((order_id, request))
        self._resting = keep

    def _cancelled(self, order_id: str, request: OrderRequest) -> OrderEvent:
        event = OrderEvent(
            order_id=order_id,
            instrument=request.instrument,
            side=request.side,
            status=OrderStatus.CANCELLED,
            quantity=request.quantity,
            filled_quantity=Decimal(0),
            price=None,
            client_order_id=request.client_order_id,
        )
        self.events.append(event)
        return event

    def cancel(self, order_id: str) -> OrderEvent | None:
        """Cancel a resting order; ``None`` if it is not resting."""
        for index, (resting_id, request) in enumerate(self._resting):
            if resting_id == order_id:
                del self._resting[index]
                return self._cancelled(order_id, request)
        return None

    def _fill(self, order_id: str, request: OrderRequest, price: Decimal) -> OrderEvent:
        signed = request.quantity if request.side is OrderSide.BUY else -request.quantity
        self._positions[request.instrument] = (
            self._positions.get(request.instrument, Decimal(0)) + signed
        )
        fee = (
            _eval_cost(self._fill_cost_fn, request.side, request.quantity, price)
            if self._fill_cost_fn is not None
            else Decimal(0)
        )
        self.total_fees += fee
        self._cash -= signed * price + fee
        event = OrderEvent(
            order_id=order_id,
            instrument=request.instrument,
            side=request.side,
            status=OrderStatus.COMPLETE,
            quantity=request.quantity,
            filled_quantity=request.quantity,
            price=price,
            client_order_id=request.client_order_id,
        )
        self.events.append(event)
        return event

    def _drain_outbox(self) -> list[OrderEvent]:
        events, self._outbox = self._outbox, []
        return events

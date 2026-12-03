"""Gap 0009: incremental fills, event dispatch, cancel/resync, advisory wheel bridges."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from tantra_strategies.sdk import Bar, OrderEvent, OrderRequest, OrderSide, OrderStatus
from tantra_strategies.sdk.live import CancelUnsupported, LiveContext
from tantra_strategies.sdk.wheel_bridge import (
    AdvisoryBridgeRefused,
    BasketWheelSdkBridge,
    WheelSdkBridge,
)

INST = "NSE:TEST"
D = Decimal


def _ev(status: OrderStatus, filled: str, cid: str = "c1", oid: str = "o1") -> OrderEvent:
    return OrderEvent(
        order_id=oid,
        instrument=INST,
        side=OrderSide.BUY,
        status=status,
        quantity=D(10),
        filled_quantity=D(filled),
        client_order_id=cid,
    )


class _Feed:
    def current_price(self, instrument: str) -> Decimal:
        return D(100)


class _Gateway:
    def __init__(self, submit_events: list[OrderEvent] | None = None) -> None:
        self.submit_events = list(submit_events or [])

    def submit(self, request: OrderRequest) -> OrderEvent:
        return self.submit_events.pop(0)


class _Rich(_Gateway):
    def __init__(self, late: list[OrderEvent] | None = None) -> None:
        super().__init__()
        self.late = list(late or [])
        self.snapshot = {INST: D("7.5")}

    def drain_events(self) -> list[OrderEvent]:
        out, self.late = self.late, []
        return out

    def cancel(self, order_id: str) -> OrderEvent:
        return _ev(OrderStatus.CANCELLED, "0", oid=order_id)

    def positions(self) -> dict[str, Decimal]:
        return dict(self.snapshot)


class _Strat:
    def __init__(self, ctx: LiveContext, order: OrderRequest | None = None) -> None:
        self.ctx = ctx
        self.order = order
        self.received: list[OrderEvent] = []
        self.start_position: Decimal | None = None

    def on_start(self) -> None:
        self.start_position = self.ctx.position(INST)

    def on_bar(self, bar: Bar) -> None:
        if self.order is not None:
            self.ctx.submit(self.order)
            self.order = None

    def on_stop(self) -> None: ...

    def on_order_event(self, event: OrderEvent) -> None:
        self.received.append(event)


def _bars(n: int = 2) -> list[Bar]:
    t0 = datetime(2024, 1, 1, tzinfo=UTC)
    d = D(100)
    return [
        Bar(instrument=INST, ts=t0 + timedelta(days=i), open=d, high=d, low=d, close=d)
        for i in range(n)
    ]


def _req() -> OrderRequest:
    return OrderRequest(instrument=INST, side=OrderSide.BUY, quantity=D(10))


def test_partial_then_complete_moves_position_incrementally() -> None:
    ctx = LiveContext(_Feed(), _Gateway([_ev(OrderStatus.PARTIALLY_FILLED, "3")]))
    ctx.submit(_req())
    assert ctx.position(INST) == D(3)
    assert ctx._ingest(_ev(OrderStatus.PARTIALLY_FILLED, "3")) is False
    assert ctx.position(INST) == D(3)
    ctx._ingest(_ev(OrderStatus.COMPLETE, "10"))
    assert ctx.position(INST) == D(10)
    ctx._ingest(_ev(OrderStatus.REJECTED, "0"))
    assert ctx.position(INST) == D(10)


def test_run_dispatches_late_events_once_and_not_submit_echo() -> None:
    gw = _Rich(late=[_ev(OrderStatus.COMPLETE, "10", cid="late", oid="o2")])
    gw.submit_events = [_ev(OrderStatus.OPEN, "0")]
    ctx = LiveContext(_Feed(), gw)
    strat = _Strat(ctx, _req())
    ctx.run(strat, _bars(3))
    # The strategy's own submit path delivers the submit event (Strategy.submit);
    # the context delivers only late gateway events, each once.
    statuses = [(e.client_order_id, e.status) for e in strat.received]
    assert statuses == [("late", OrderStatus.COMPLETE)]
    assert gw.late == []
    assert ctx.position(INST) == D("17.5")  # resync snapshot 7.5 + late fill 10


def test_cancel_unsupported_and_supported() -> None:
    with pytest.raises(CancelUnsupported):
        LiveContext(_Feed(), _Gateway()).cancel("o1")
    with pytest.raises(CancelUnsupported):
        LiveContext(_Feed(), _Gateway()).open_orders()
    ctx = LiveContext(_Feed(), _Rich())
    event = ctx.cancel("o9")
    assert event.status is OrderStatus.CANCELLED and event.order_id == "o9"
    assert ctx._take_pending() == [event]


def test_resync_adopts_gateway_positions_before_on_start() -> None:
    ctx = LiveContext(_Feed(), _Rich())
    strat = _Strat(ctx)
    ctx.run(strat, _bars(1))
    assert strat.start_position == D("7.5")
    plain = LiveContext(_Feed(), _Gateway())
    plain._positions[INST] = D(2)
    plain.resync()
    assert plain.position(INST) == D(2)


def test_bridges_refuse_without_advisory() -> None:
    with pytest.raises(AdvisoryBridgeRefused):
        WheelSdkBridge(lambda i: None, symbol="NSE:ABC", exchange="NSE", empty_scene_id="e").start()  # type: ignore[arg-type,return-value]
    with pytest.raises(AdvisoryBridgeRefused):
        BasketWheelSdkBridge(lambda: None).start(object())  # type: ignore[arg-type,return-value]

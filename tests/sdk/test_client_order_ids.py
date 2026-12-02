"""Gap 0010: deterministic client order ids and duplicate-submit idempotency."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tantra_strategies.sdk import (
    Bar,
    OrderEvent,
    OrderRequest,
    OrderSide,
    OrderStatus,
    SimulatedContext,
)
from tantra_strategies.sdk.idempotency import (
    ClientOrderIdAllocator,
    DuplicateClientOrderIdMismatch,
    RecentOrderIds,
)
from tantra_strategies.sdk.live import LiveContext
from tantra_strategies.sdk.order import derive_client_order_id

INST = "NSE:TEST"


def _bars(n: int = 4) -> list[Bar]:
    start = datetime(2024, 1, 1, tzinfo=UTC)
    d = Decimal(100)
    return [
        Bar(instrument=INST, ts=start + timedelta(days=i), open=d, high=d, low=d, close=d)
        for i in range(n)
    ]


def _buy(qty: int = 1) -> OrderRequest:
    return OrderRequest(INST, OrderSide.BUY, Decimal(qty))


class _PerBar:
    def __init__(self) -> None:
        self._context: SimulatedContext

    def on_start(self) -> None: ...
    def on_stop(self) -> None: ...
    def on_order_event(self, event: OrderEvent) -> None: ...
    def on_cashflow(self, flow: object) -> None: ...

    def on_bar(self, bar: Bar) -> None:
        self._context.submit(_buy())


@given(
    st.text(),
    st.text(),
    st.datetimes(timezones=st.just(UTC)) | st.none(),
    st.integers(min_value=0, max_value=10**6),
)
def test_derive_deterministic_valid_uuid(
    sid: str, inst: str, ts: datetime | None, seq: int
) -> None:
    a = derive_client_order_id(sid, inst, ts, seq)
    assert a == derive_client_order_id(sid, inst, ts, seq)
    assert str(uuid.UUID(a)) == a
    assert a != derive_client_order_id(sid, inst, ts, seq + 1)


def test_replay_yields_identical_ids() -> None:
    runs = []
    for _ in range(2):
        ctx = SimulatedContext(strategy_id="s1")
        ctx.run(_PerBar(), _bars())
        runs.append(ctx)
    ids = [[e.client_order_id for e in c.events] for c in runs]
    assert ids[0] == ids[1] and len(set(ids[0])) == 4
    assert [e.order_id for e in runs[0].events] == [e.order_id for e in runs[1].events]
    assert all(e.order_id == f"SIM-{e.client_order_id}" for e in runs[0].events)


def test_same_bar_distinct_ids_and_reset_next_bar() -> None:
    bars = _bars(2)
    ctx = SimulatedContext(strategy_id="s1")
    ctx.feed(bars[0])
    a, b = ctx.submit(_buy()), ctx.submit(_buy())
    assert a.client_order_id != b.client_order_id
    ctx.feed(bars[1])
    c = ctx.submit(_buy())
    ctx2 = SimulatedContext(strategy_id="s1")
    ctx2.feed(bars[1])
    assert c.client_order_id == ctx2.submit(_buy()).client_order_id


def test_sim_duplicate_submit_is_noop() -> None:
    ctx = SimulatedContext()
    ctx.feed(_bars(1)[0])
    req = OrderRequest(INST, OrderSide.BUY, Decimal(1), client_order_id=str(uuid.uuid4()))
    first = ctx.submit(req)
    assert ctx.submit(req) == first
    assert ctx.position(INST) == Decimal(1)
    assert len(ctx.orders) == 1 and len(ctx.events) == 1


class _Feed:
    def current_price(self, instrument: str) -> Decimal:
        return Decimal(100)


class _CountingGateway:
    def __init__(self) -> None:
        self.calls = 0

    def submit(self, request: OrderRequest) -> OrderEvent:
        self.calls += 1
        return OrderEvent(
            order_id=f"B-{self.calls}",
            instrument=request.instrument,
            side=request.side,
            status=OrderStatus.COMPLETE,
            quantity=request.quantity,
            filled_quantity=request.quantity,
            price=Decimal(100),
        )


def test_live_duplicate_submit_is_noop() -> None:
    gw = _CountingGateway()
    ctx = LiveContext(_Feed(), gw)
    req = OrderRequest(INST, OrderSide.BUY, Decimal(2), client_order_id=str(uuid.uuid4()))
    first = ctx.submit(req)
    assert first.client_order_id == req.client_order_id
    assert ctx.submit(req) == first
    assert gw.calls == 1
    assert ctx.position(INST) == Decimal(2)
    assert len(ctx.orders) == 1 and len(ctx.events) == 1


def test_recent_order_ids_evicts_oldest() -> None:
    ev = OrderEvent("o", INST, OrderSide.BUY, OrderStatus.OPEN, Decimal(1), Decimal(0))
    recent = RecentOrderIds(capacity=2)
    ids = [str(uuid.uuid4()) for _ in range(3)]
    for cid in ids:
        recent.remember(OrderRequest(INST, OrderSide.BUY, Decimal(1), client_order_id=cid), ev)
    assert recent.get(ids[0]) is None
    assert recent.get(ids[1]) is ev and recent.get(ids[2]) is ev


def test_recent_order_ids_bad_capacity() -> None:
    with pytest.raises(ValueError):
        RecentOrderIds(capacity=0)


def test_invalid_client_order_id_rejected() -> None:
    with pytest.raises(ValueError):
        OrderRequest(INST, OrderSide.BUY, Decimal(1), client_order_id="not-a-uuid")


def test_revisited_timestamp_continues_sequence() -> None:
    t1 = datetime(2024, 1, 1, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=1)
    alloc = ClientOrderIdAllocator("s1")
    seen = []
    for ts in (t1, t2, t1):
        alloc.observe(INST, ts)
        seen.append(alloc.assign(_buy()).client_order_id)
    assert len(set(seen)) == 3


def test_ids_independent_of_cross_instrument_arrival_order() -> None:
    ts = datetime(2024, 1, 1, tzinfo=UTC)

    def ids(order: tuple[str, ...]) -> dict[str, str | None]:
        alloc = ClientOrderIdAllocator("s1")
        out: dict[str, str | None] = {}
        for inst in order:
            alloc.observe(inst, ts)
            out[inst] = alloc.assign(OrderRequest(inst, OrderSide.BUY, Decimal(1))).client_order_id
        return out

    assert ids(("NSE:A", "NSE:B")) == ids(("NSE:B", "NSE:A"))


def test_reused_id_for_different_order_raises() -> None:
    ctx = SimulatedContext(strategy_id="s1")
    ctx.feed(_bars(1)[0])
    cid = str(uuid.uuid4())
    ctx.submit(OrderRequest(INST, OrderSide.BUY, Decimal(1), client_order_id=cid))
    with pytest.raises(DuplicateClientOrderIdMismatch):
        ctx.submit(OrderRequest(INST, OrderSide.SELL, Decimal(1), client_order_id=cid))
    assert len(ctx.orders) == 1

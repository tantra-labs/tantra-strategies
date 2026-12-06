"""SimulatedContext fill model: InstrumentSpec tick rounding & wheel fees (gap 0018)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st
from tantra.backtest import resolve_fill_costs

from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.context import InstrumentSpec, SimulatedContext
from tantra_strategies.sdk.order import OrderRequest, OrderSide, OrderStatus, OrderType


def test_simulated_context_docstring_notes_logic_test_only() -> None:
    doc = (SimulatedContext.__doc__ or "").lower()
    assert "logic-test only" in doc


def test_instrument_spec_rounds_limit_and_stop_to_tick() -> None:
    ctx = SimulatedContext()
    ctx.seed_instrument_spec(
        "NSE:RELIANCE-EQ",
        InstrumentSpec(tick_size=Decimal("0.05"), lot_size=Decimal(1)),
    )
    bar = Bar(
        "NSE:RELIANCE-EQ",
        datetime(2025, 1, 2, tzinfo=UTC),
        Decimal("100.00"),
        Decimal("105.00"),
        Decimal("95.00"),
        Decimal("100.00"),
    )
    ctx.feed(bar)
    buy_lim = ctx.submit(
        OrderRequest(
            "NSE:RELIANCE-EQ",
            OrderSide.BUY,
            Decimal(10),
            OrderType.LIMIT,
            limit_price=Decimal("98.03"),
        )
    )
    assert buy_lim.status is OrderStatus.OPEN
    # Tick rounded down to 98.00 for BUY limit.
    assert ctx.orders[-1].limit_price == Decimal("98.00")

    sell_lim = ctx.submit(
        OrderRequest(
            "NSE:RELIANCE-EQ",
            OrderSide.SELL,
            Decimal(5),
            OrderType.LIMIT,
            limit_price=Decimal("102.02"),
        )
    )
    assert sell_lim.status is OrderStatus.OPEN
    # Tick rounded up to 102.05 for SELL limit.
    assert ctx.orders[-1].limit_price == Decimal("102.05")


def test_simulated_context_applies_wheel_fill_costs() -> None:
    ctx = SimulatedContext(fill_cost_fn=resolve_fill_costs("india.equity.delivery"))
    ctx.seed_cash(Decimal("100000"))
    bar = Bar(
        "NSE:RELIANCE-EQ",
        datetime(2025, 1, 2, tzinfo=UTC),
        Decimal("1000"),
        Decimal("1000"),
        Decimal("1000"),
        Decimal("1000"),
    )
    ctx.feed(bar)
    ev = ctx.submit(OrderRequest("NSE:RELIANCE-EQ", OrderSide.BUY, Decimal(10)))
    assert ev.status is OrderStatus.COMPLETE
    # 10 * 1000 = 10000 notional; delivery fees are strictly > 0.
    assert ctx.total_fees > Decimal(0)
    assert ctx.cash() == Decimal("100000") - Decimal("10000") - ctx.total_fees


@given(raw_cents=st.integers(min_value=10000, max_value=50000))
def test_hypothesis_tick_rounding_multiple(raw_cents: int) -> None:
    spec = InstrumentSpec(tick_size=Decimal("0.05"), lot_size=Decimal(1))
    price = Decimal(raw_cents) / Decimal(100)
    rounded_buy = spec.round_limit_price(price, OrderSide.BUY)
    rounded_sell = spec.round_limit_price(price, OrderSide.SELL)
    assert rounded_buy % spec.tick_size == Decimal(0)
    assert rounded_sell % spec.tick_size == Decimal(0)
    assert rounded_buy <= price <= rounded_sell

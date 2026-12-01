"""Cash-flow events, portfolio baseline, and context cash / cash-flow delivery."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

import pytest
from conftest import make_bars
from hypothesis import given
from hypothesis import strategies as st
from tantra import research

from tantra_strategies import SimulatedContext, Strategy
from tantra_strategies.sdk import (
    CashFlowEvent,
    LiveContext,
    OrderEvent,
    OrderRequest,
    OrderSide,
    OrderStatus,
    PortfolioBaseline,
    PortfolioUnavailable,
    StrategyContext,
    cashflow_events_from_schedule,
)


def _money(value: int) -> dict[str, str]:
    return {"amount": str(value), "currency": "Inr"}


def _schedule(initial: int, periodic: int, installments: int) -> dict[str, Any]:
    return {
        "initial_capital": _money(initial),
        "periodic_amount": _money(periodic),
        "cadence": {"kind": "monthly_ist_day", "day": 5},
        "installments": installments,
        "start_date_ist": "2026-01-05",
    }


def test_cashflow_event_validates_amount() -> None:
    CashFlowEvent(datetime.date(2026, 1, 5), Decimal(1), 1)
    for bad in (Decimal(0), Decimal(-5)):
        with pytest.raises(ValueError):
            CashFlowEvent(datetime.date(2026, 1, 5), bad, 1)


def test_baseline_math() -> None:
    baseline = PortfolioBaseline(
        holdings_value={"A": Decimal(100), "B": Decimal(50), "C": Decimal(25)},
        sectors={"A": "IT", "B": "IT"},
        sector_caps={"IT": Decimal("0.3")},
        default_sector_cap=Decimal("0.5"),
    )
    assert baseline.total_value() == 175
    assert baseline.sector_of("A") == "IT"
    assert baseline.sector_of("C") is None
    assert baseline.sector_values() == {"IT": Decimal(150), "UNCLASSIFIED": Decimal(25)}
    assert baseline.cap_for("IT") == Decimal("0.3")
    assert baseline.cap_for("Energy") == Decimal("0.5")
    assert PortfolioBaseline().cap_for("IT") is None
    assert PortfolioBaseline().total_value() == 0


@given(
    initial=st.integers(0, 100_000),
    periodic=st.integers(1, 50_000),
    installments=st.integers(1, 36),
)
def test_schedule_parity_with_wheel(initial: int, periodic: int, installments: int) -> None:
    schedule = _schedule(initial, periodic, installments)
    events = cashflow_events_from_schedule(schedule)
    assert len(events) == installments
    assert [e.installment for e in events] == list(range(1, installments + 1))
    assert sum((e.amount for e in events), Decimal(0)) == Decimal(
        research.cashflow_total_contributed(schedule)
    )
    assert [e.date for e in events] == research.cashflow_schedule_dates(schedule)
    assert events[0].amount == initial + periodic


def test_simulated_cash_on_fills() -> None:
    ctx = SimulatedContext()
    ctx.seed_cash(Decimal(1000))
    ctx.feed(make_bars([10], "X")[0])
    ctx.submit(OrderRequest(instrument="X", side=OrderSide.BUY, quantity=Decimal(5)))
    assert ctx.cash() == Decimal(950)
    ctx.submit(OrderRequest(instrument="X", side=OrderSide.SELL, quantity=Decimal(2)))
    assert ctx.cash() == Decimal(970)
    ctx.submit(OrderRequest(instrument="X", side=OrderSide.BUY, quantity=Decimal(500)))
    assert ctx.cash() < 0  # negative cash is permitted (gap 0018 covers fills model)
    ctx.deposit(CashFlowEvent(datetime.date(2024, 1, 1), Decimal(100), 1))
    assert ctx.cash() == Decimal(970) - Decimal(5000) + Decimal(100)


def test_seed_baseline() -> None:
    ctx = SimulatedContext()
    baseline = PortfolioBaseline(holdings_value={"A": Decimal(1)})
    ctx.seed_portfolio_baseline(baseline)
    assert ctx.portfolio_baseline() is baseline


class _Recorder(Strategy):
    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self.log: list[tuple[str, object]] = []

    def on_order_event(self, event: OrderEvent) -> None:
        self.log.append(("order", event.status))

    def on_cashflow(self, event: CashFlowEvent) -> None:
        self.log.append(("flow", (event.installment, self.cash())))

    def on_bar(self, bar: Any) -> None:
        self.log.append(("bar", bar.ts.date()))


def test_run_delivers_cashflows_once_in_order() -> None:
    bars = make_bars([10, 10, 10, 10], "X")  # 2024-01-01 .. 01-04
    flows = [
        CashFlowEvent(datetime.date(2024, 1, 3), Decimal(200), 2),
        CashFlowEvent(datetime.date(2024, 1, 2), Decimal(100), 1),
        CashFlowEvent(datetime.date(2024, 1, 20), Decimal(999), 3),  # after last bar
    ]
    strategy = _Recorder()
    ctx = SimulatedContext()
    strategy.run(ctx, bars, cashflows=flows)
    kinds = [entry for entry in strategy.log if entry[0] != "order"]
    assert kinds == [
        ("bar", datetime.date(2024, 1, 1)),
        ("flow", (1, Decimal(100))),
        ("bar", datetime.date(2024, 1, 2)),
        ("flow", (2, Decimal(300))),
        ("bar", datetime.date(2024, 1, 3)),
        ("bar", datetime.date(2024, 1, 4)),
    ]
    assert ctx.cash() == Decimal(300)


def test_cashflow_after_outbox_drain_before_on_bar() -> None:
    class Buyer(_Recorder):
        def on_bar(self, bar: Any) -> None:
            super().on_bar(bar)
            if bar.ts.date() == datetime.date(2024, 1, 1):
                self.sell("X", 1, limit_price=Decimal(12))  # rests

    bars = make_bars([10, 13, 13], "X")
    strategy = Buyer()
    flows = [CashFlowEvent(datetime.date(2024, 1, 2), Decimal(5), 1)]
    SimulatedContext().run(strategy, bars, cashflows=flows)
    seq = [e[0] for e in strategy.log]
    day2 = seq.index("flow")
    assert seq[day2 - 1] == "order"  # resting fill drained first
    assert seq[day2 + 1] == "bar"


def test_protocol_conformance_and_live_unavailable() -> None:
    class Feed:
        def current_price(self, instrument: str) -> Decimal:
            return Decimal(1)

    class Gateway:
        def submit(self, request: OrderRequest) -> OrderEvent:
            return OrderEvent(
                order_id="1",
                instrument=request.instrument,
                side=request.side,
                status=OrderStatus.COMPLETE,
                quantity=request.quantity,
                filled_quantity=request.quantity,
                price=Decimal(1),
            )

    assert isinstance(SimulatedContext(), StrategyContext)
    live = LiveContext(Feed(), Gateway())
    assert isinstance(live, StrategyContext)
    with pytest.raises(PortfolioUnavailable, match="PortfolioPort"):
        live.cash()
    with pytest.raises(PortfolioUnavailable, match="PortfolioPort"):
        live.portfolio_baseline()

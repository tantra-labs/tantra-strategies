"""Universe, Classification, Screen & TradePlan SDK tests (plans 0002 & 0003)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from tantra_strategies.manifest.basket import BasketManifest
from tantra_strategies.manifest.basket_run import run_basket
from tantra_strategies.sdk import (
    Bar,
    ClassificationUnavailable,
    InstrumentClassification,
    LiveContext,
    OrderRequest,
    OrderSide,
    OrderType,
    Parameter,
    ScreenQuery,
    ScreenResult,
    ScreenUnavailable,
    SimulatedContext,
    StopProtection,
    Strategy,
    StrategyContext,
    TradeAction,
    TradeActionKind,
    TrailMode,
    UniverseUnavailable,
)


class _DummyFeed:
    def current_price(self, instrument: str) -> Decimal:
        return Decimal(100)


class _DummyGateway:
    def submit(self, request: OrderRequest) -> object:
        raise NotImplementedError


def test_context_protocols_and_unwired_degradation() -> None:
    sim = SimulatedContext()
    assert isinstance(sim, StrategyContext)
    with pytest.raises(UniverseUnavailable):
        sim.universe("NIFTY500")
    with pytest.raises(ClassificationUnavailable):
        sim.classification("NSE:RELIANCE-EQ")
    with pytest.raises(ScreenUnavailable):
        sim.screen("qvm")

    live = LiveContext(_DummyFeed(), _DummyGateway())  # type: ignore[arg-type]
    with pytest.raises(UniverseUnavailable):
        live.universe("NIFTY500")
    with pytest.raises(ClassificationUnavailable):
        live.classification("NSE:RELIANCE-EQ")
    with pytest.raises(ScreenUnavailable):
        live.screen("qvm")


def test_simulated_context_as_of_universe_classification_screen() -> None:
    sim = SimulatedContext()
    d1 = date(2024, 1, 1)
    d2 = date(2024, 6, 1)
    sim.seed_universe("NIFTY50", ["NSE:AAA-EQ", "NSE:BBB-EQ"], as_of=d1)
    sim.seed_universe("NIFTY50", ["NSE:AAA-EQ", "NSE:CCC-EQ"], as_of=d2)

    assert sim.universe("NIFTY50", as_of=date(2024, 3, 1)) == ["NSE:AAA-EQ", "NSE:BBB-EQ"]
    assert sim.universe("NIFTY50", as_of=date(2024, 7, 1)) == ["NSE:AAA-EQ", "NSE:CCC-EQ"]
    assert sim.universe("NIFTY50") == ["NSE:AAA-EQ", "NSE:CCC-EQ"]

    cls_ = InstrumentClassification(
        instrument="NSE:RELIANCE-EQ",
        sector="Energy",
        industry="Oil & Gas",
        cap_bucket="Large",
        index_memberships=("NIFTY50", "NIFTY500"),
    )
    sim.seed_classification(cls_)
    assert sim.classification("NSE:RELIANCE-EQ") == cls_

    q = ScreenQuery(preset_id="qvm_top", filters={"cap_bucket": "Large"})
    res = ScreenResult(query_id="qvm_top", symbols=("NSE:RELIANCE-EQ",), as_of=d2)
    sim.seed_screen("qvm_top", res)
    assert sim.screen("qvm_top") == res
    assert sim.screen(q) == res


def test_strategy_on_rebalance_and_basket_manifest_universe() -> None:
    seen: list[tuple[str, ...]] = []

    class RotationStrat(Strategy):
        universe_name = Parameter(default="NIFTY50")

        def on_rebalance(self, universe_snapshot: Sequence[str]) -> None:
            seen.append(tuple(universe_snapshot))

    sim = SimulatedContext()
    sim.seed_universe("NIFTY50", ["NSE:AAA-EQ", "NSE:BBB-EQ"], as_of=date(2024, 1, 1))
    strat = RotationStrat()
    bars = [
        Bar(
            "NSE:AAA-EQ",
            datetime(2024, 1, 2, tzinfo=UTC),
            Decimal(100),
            Decimal(100),
            Decimal(100),
            Decimal(100),
        )
    ]
    strat.run(sim, bars)
    assert seen == [("NSE:AAA-EQ", "NSE:BBB-EQ")]

    basket = BasketManifest.from_toml(
        """
basket_name = "test_uni"
version = "1.0.0"
combined_capital = "100000"
[universe]
index = "NIFTY50"
cap_bucket = "Large"
[[member_strategies]]
name = "equal_weight"
version = "1.0.0"
weight = "1.0"
"""
    )
    assert basket.universe is not None
    assert basket.universe.index == "NIFTY50"
    res = run_basket(basket, {"NSE:NIFTY50-INDEX": bars})
    assert res.allocations["equal_weight"] == Decimal("100000.00")


def test_equity_partial_exit_trigger_price_and_activation_after_r() -> None:
    actions: list[TradeAction] = []

    class ManagedStrat(Strategy):
        def on_trade_action(self, action: TradeAction) -> None:
            actions.append(action)

    sim = SimulatedContext()
    sim.seed_cash(Decimal("10000"))
    bar = Bar(
        "NSE:RELIANCE-EQ",
        datetime(2025, 1, 2, tzinfo=UTC),
        Decimal(100),
        Decimal(105),
        Decimal(98),
        Decimal(102),
    )
    sim.feed(bar)
    strat = ManagedStrat()
    strat._context = sim
    strat.buy("NSE:RELIANCE-EQ", 10)
    # equity = cash (10000 - 1020 = 8980) + 10 * 102 = 10000
    assert strat.equity() == Decimal("10000")

    req = OrderRequest(
        "NSE:RELIANCE-EQ",
        OrderSide.BUY,
        Decimal(5),
        OrderType.STOP_LIMIT,
        limit_price=Decimal(105),
        trigger_price=Decimal(104),
    )
    assert req.stop_price == Decimal(104)
    assert req.trigger_price == Decimal(104)

    partial = strat.partial_exit("NSE:RELIANCE-EQ", OrderSide.BUY, Decimal("0.5"))
    assert partial.filled_quantity == Decimal(5)
    assert strat.position("NSE:RELIANCE-EQ") == Decimal(5)

    # activation_after_r enforced when trailing stop is invoked with entry_price & current_price:
    prot = StopProtection(
        sl=Decimal(95),
        trail=TrailMode.ATR,
        trail_distance=Decimal(1),
        activation_after_r=Decimal(2),
    )
    # Entry 100, SL 95 -> 1R = 5. At current 104 (+0.8R < 2R), trail does not activate.
    unchanged = strat.trail_stop(
        OrderSide.BUY,
        prot,
        atr=Decimal(2),
        extreme=Decimal(104),
        entry_price=Decimal(100),
        current_price=Decimal(104),
    )
    assert unchanged.sl == Decimal(95)

    # At current 112 (+2.4R >= 2R), trail activates and updates stop to max(95, 112 - 2) = 110.
    raised = strat.trail_stop(
        OrderSide.BUY,
        prot,
        atr=Decimal(2),
        extreme=Decimal(112),
        entry_price=Decimal(100),
        current_price=Decimal(112),
        instrument="NSE:RELIANCE-EQ",
    )
    assert raised.sl == Decimal(110)
    assert [a.kind for a in actions] == [
        TradeActionKind.PARTIAL_EXIT,
        TradeActionKind.STOP_UPDATED,
    ]
    assert actions[-1].new_stop == Decimal(110)

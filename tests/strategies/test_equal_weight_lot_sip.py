"""EqualWeightLotSip: dynamic lot-sized SIP + whole-share equal-weight rebalance."""

from __future__ import annotations

from decimal import Decimal

import pytest
from conftest import basket_bars

from tantra_strategies import EqualWeightLotSip, OrderSide, Parameter, SimulatedContext

MEMBERS = ["NSE:AAA", "NSE:BBB", "NSE:CCC"]


def test_parameters_are_declarative_and_validated() -> None:
    strategy = EqualWeightLotSip()
    declared = vars(type(strategy))
    expected_params = (
        "instruments",
        "lots",
        "rebalance_period",
        "max_sips",
        "initial_capital",
        "sweep_residual",
    )
    for name in expected_params:
        assert isinstance(declared[name], Parameter)
    assert strategy.lots == 5
    assert strategy.rebalance_period == 21
    assert strategy.max_sips == 0
    assert strategy.initial_capital == 0
    assert strategy.sweep_residual == 1

    with pytest.raises(ValueError, match="below minimum"):
        EqualWeightLotSip(lots=0)
    with pytest.raises(ValueError, match="below minimum"):
        EqualWeightLotSip(rebalance_period=0)


def test_dynamic_lot_sip_recomputed_each_period_whole_shares_only() -> None:
    # Prices double from session 0 to session 3 -> second SIP amount is 2x the first
    closes = [
        [Decimal("100"), Decimal("200"), Decimal("2700")],  # day 0: sum = 3000
        [Decimal("100"), Decimal("200"), Decimal("2700")],  # day 1
        [Decimal("100"), Decimal("200"), Decimal("2700")],  # day 2
        [Decimal("200"), Decimal("400"), Decimal("5400")],  # day 3: sum = 6000 (SIP #2)
    ]
    bars = basket_bars(MEMBERS, closes)
    ctx = SimulatedContext()
    strategy = EqualWeightLotSip(
        instruments=", ".join(MEMBERS),
        lots=2,
        rebalance_period=3,
        sweep_residual=0,
    )
    strategy.run(ctx, bars)

    # Two SIP installments occurred (day 0 and day 3)
    assert len(strategy.contributions) == 2
    assert strategy.contributions[0][1] == Decimal("6000")  # 2 * 3000
    assert strategy.contributions[1][1] == Decimal("12000")  # 2 * 6000

    # Every order is whole shares only (no fractional quantities)
    assert ctx.orders
    for order in ctx.orders:
        assert order.quantity > 0
        assert order.quantity == order.quantity.to_integral_value()

    # Cash pool never goes negative
    assert strategy.pool_cash >= 0


def test_skips_unaffordable_initially_then_buys_when_equity_grows() -> None:
    # CCC costs 5000; on day 0: sum=5300, lots=2 -> sip=10600, per_stock=3533.33 -> CCC=0!
    # By SIP #2 (day 2): equity ~21200 -> per_stock = 7066.67 >= 5000 -> buys CCC!
    closes = [
        [Decimal("100"), Decimal("200"), Decimal("5000")],
        [Decimal("100"), Decimal("200"), Decimal("5000")],
        [Decimal("100"), Decimal("200"), Decimal("5000")],
    ]
    bars = basket_bars(MEMBERS, closes)
    ctx = SimulatedContext()
    strategy = EqualWeightLotSip(
        instruments=", ".join(MEMBERS),
        lots=2,
        rebalance_period=2,
        sweep_residual=0,
    )
    strategy.run(ctx, bars)

    assert len(strategy.lot_plans) == 2
    assert strategy.lot_plans[0].quantities["NSE:CCC"] == Decimal(0)
    assert "NSE:CCC" in strategy.lot_plans[0].unaffordable
    # On SIP #2, total equity / 3 >= 5000 so CCC gets bought!
    assert ctx.position("NSE:CCC") >= Decimal(1)


def test_rebalance_sells_rallying_member_before_buying() -> None:
    # Day 0: 100, 100, 100 -> lots=3 -> sip=900, per_stock=300 -> 3 shares each
    # Day 2: AAA rallies to 500, BBB=100, CCC=100 -> sum=700 -> sip=2100
    # equity = (1500+300+300) + 2100 = 4200 -> target=1400 -> AAA target=2 (sell 1!)
    closes = [
        [Decimal("100"), Decimal("100"), Decimal("100")],
        [Decimal("100"), Decimal("100"), Decimal("100")],
        [Decimal("500"), Decimal("100"), Decimal("100")],
    ]
    bars = basket_bars(MEMBERS, closes)
    ctx = SimulatedContext()
    strategy = EqualWeightLotSip(
        instruments=", ".join(MEMBERS),
        lots=3,
        rebalance_period=2,
        sweep_residual=0,
    )
    strategy.run(ctx, bars)

    sells = [o for o in ctx.orders if o.side is OrderSide.SELL]
    assert any(o.instrument == "NSE:AAA" and o.quantity == Decimal(1) for o in sells)


def test_max_sips_caps_inflows_while_continuing_cashless_rebalance() -> None:
    # Day 0 executes SIP #1; day 1 continues cashless rebalance with 0 new SIP cash
    closes = [
        [Decimal("100"), Decimal("100"), Decimal("100")],  # day 0: SIP #1 = 600 -> 2 each
        [Decimal("400"), Decimal("100"), Decimal("100")],  # day 1: equity=1200 -> sell 1 AAA
    ]
    bars = basket_bars(MEMBERS, closes)
    ctx = SimulatedContext()
    strategy = EqualWeightLotSip(
        instruments=", ".join(MEMBERS),
        lots=2,
        rebalance_period=1,
        max_sips=1,
        sweep_residual=0,
    )
    strategy.run(ctx, bars)

    assert len(strategy.contributions) == 1
    assert len(strategy.rebalance_plans) == 2
    assert strategy.rebalance_plans[1].sip_budget == Decimal(0)
    assert any(o.instrument == "NSE:AAA" and o.side is OrderSide.SELL for o in ctx.orders)


def test_initial_capital_deploys_on_day0_before_first_sip() -> None:
    closes = [
        [Decimal("100"), Decimal("100"), Decimal("100")],
        [Decimal("100"), Decimal("100"), Decimal("100")],
    ]
    bars = basket_bars(MEMBERS, closes)
    ctx = SimulatedContext()
    strategy = EqualWeightLotSip(
        instruments=", ".join(MEMBERS),
        lots=2,
        rebalance_period=1,
        initial_capital=3000,
        sweep_residual=0,
    )
    strategy.run(ctx, bars)

    assert len(strategy.rebalance_plans) == 2
    assert strategy.rebalance_plans[0].sip_budget == Decimal(0)
    assert len(strategy.contributions) == 1
    assert strategy.contributions[0][1] == Decimal("600")

"""DefinedRiskVerticalSpread (UC2): gate-first spread, ETF fallback on refusal."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from conftest import basket_bars

from tantra_strategies import OrderSide, SimulatedContext
from tantra_strategies.strategies import DefinedRiskVerticalSpread

UNDERLYING = "NSE:NIFTY50-INDEX"
LONG = "NFO:NIFTY26JAN24000CE"
SHORT = "NFO:NIFTY26JAN24200CE"
ETF = "NSE:NIFTYBEES-EQ"


def _run(
    long_price: int = 150, short_price: int = 90, etf_price: int = 250, **overrides: object
) -> tuple[DefinedRiskVerticalSpread, SimulatedContext]:
    members = [UNDERLYING, LONG, SHORT, ETF]
    row = [Decimal(24000), Decimal(long_price), Decimal(short_price), Decimal(etf_price)]
    bars = basket_bars(members, [row, row, row])
    if "long_leg" in overrides:
        members = [UNDERLYING, str(overrides["long_leg"]), str(overrides["short_leg"]), ETF]
        bars = basket_bars(members, [row, row, row])
    ctx = SimulatedContext()
    strategy = DefinedRiskVerticalSpread(**overrides)
    ctx.seed_cash(Decimal(str(strategy.capital)))
    strategy.run(ctx, bars)
    return strategy, ctx


def _has_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_has_float(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_float(v) for v in value)
    return False


def test_default_limits_refuse_and_fall_back() -> None:
    strategy, ctx = _run()
    assert strategy.assessment["verdict"]["verdict"] == "refused"
    assert strategy.decision == "fallback"
    assert [o.instrument for o in ctx.orders] == [ETF]
    assert ctx.orders[0].quantity == Decimal(40)  # floor(10000 / 250)
    assert ctx.position(LONG) == 0
    assert ctx.position(SHORT) == 0
    assert not _has_float(strategy.assessment)


def test_loosened_limits_place_spread_protective_leg_first() -> None:
    strategy, ctx = _run(max_single_trade_loss_pct="60")
    assert strategy.assessment["verdict"]["verdict"] != "refused"
    assert strategy.decision == "spread"
    assert [(o.instrument, o.side) for o in ctx.orders] == [
        (LONG, OrderSide.BUY),
        (SHORT, OrderSide.SELL),
    ]
    assert all(o.quantity == Decimal(75) for o in ctx.orders)
    # debit 60 x 75 = 4500 premium; width 200 x 75 = 15000
    assert strategy.max_loss > Decimal(4500)
    assert strategy.max_profit == Decimal(15000) - strategy.max_loss
    assert strategy.breakeven == Decimal(24060)
    assert not _has_float(strategy.assessment)


def test_more_capital_places_spread() -> None:
    strategy, ctx = _run(capital=40_000)
    assert strategy.decision == "spread"
    assert len(ctx.orders) == 2


def test_bear_put_breakeven() -> None:
    strategy, ctx = _run(
        long_leg="NFO:NIFTY26JAN24200PE",
        short_leg="NFO:NIFTY26JAN24000PE",
        long_strike="24200",
        short_strike="24000",
        direction="bear_put",
        max_single_trade_loss_pct="60",
    )
    assert strategy.decision == "spread"
    assert strategy.breakeven == Decimal(24200) - Decimal(60)
    assert ctx.orders[0].side is OrderSide.BUY


def test_non_debit_is_locally_refused() -> None:
    strategy, ctx = _run(long_price=50, short_price=90)
    reasons = strategy.assessment["verdict"]["reasons"]
    assert reasons[0]["code"] == "not_a_debit_spread"
    assert strategy.decision == "fallback"
    assert [o.instrument for o in ctx.orders] == [ETF]
    assert not _has_float(strategy.assessment)


def test_debit_at_or_above_width_is_refused() -> None:
    strategy, _ = _run(long_price=300, short_price=90)  # debit 210 >= width 200
    assert strategy.assessment["verdict"]["reasons"][0]["code"] == "not_a_debit_spread"


def test_rejects_unknown_direction() -> None:
    import pytest

    with pytest.raises(ValueError, match="direction"):
        _run(direction="bull-call")


def test_no_cash_means_no_orders() -> None:
    members = [UNDERLYING, LONG, SHORT, ETF]
    row = [Decimal(24000), Decimal(150), Decimal(90), Decimal(250)]
    ctx = SimulatedContext()
    strategy = DefinedRiskVerticalSpread(max_single_trade_loss_pct="60", capital=40000)
    strategy.run(ctx, basket_bars(members, [row, row]))
    assert strategy.decision == "fallback"
    assert ctx.orders == []

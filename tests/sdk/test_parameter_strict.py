"""Strict Parameter validation, unknown override rejection & float ban (gap 0012)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tantra_strategies.sdk import Bar, OrderRequest, OrderSide, Parameter, Strategy


def test_default_validated_at_class_creation() -> None:
    with pytest.raises(ValueError, match="below minimum"):

        class BadMin(Strategy):
            fast = Parameter(default=1, min=5, max=20, step=1)

    with pytest.raises(ValueError, match="step"):

        class BadStep(Strategy):
            fast = Parameter(default=7, min=5, max=20, step=5)

    with pytest.raises(TypeError, match="float"):

        class BadFloat(Strategy):
            risk = Parameter(default=1.5, kind="decimal")  # type: ignore[arg-type]


def test_parameter_kind_and_choices_validation() -> None:
    class TypedStrat(Strategy):
        period: Parameter[int] = Parameter(default=10, min=2, max=20, step=2, kind="int")
        risk: Parameter[Decimal] = Parameter(
            default=Decimal("0.5"),
            min=Decimal("0.1"),
            max=Decimal("2.0"),
            step=Decimal("0.1"),
            kind="decimal",
        )
        mode: Parameter[str] = Parameter(default="fast", choices=("fast", "slow"), kind="enum")

    s = TypedStrat(period=12, risk=Decimal("1.0"), mode="slow")
    assert s.period == 12
    assert s.risk == Decimal("1.0")
    assert s.mode == "slow"

    with pytest.raises(TypeError, match="int"):
        TypedStrat(period=True)
    with pytest.raises(TypeError, match="float"):
        TypedStrat(risk=0.5)
    with pytest.raises(ValueError, match="choices"):
        TypedStrat(mode="invalid")


def test_unknown_strategy_override_raises() -> None:
    class Simple(Strategy):
        fast = Parameter(default=10, min=2, max=50, step=1)

    with pytest.raises(ValueError, match="unknown strategy parameter"):
        Simple(risk_per_trade_pc=2)


def test_bar_and_order_request_reject_floats_by_default() -> None:
    ts = datetime(2025, 1, 1, tzinfo=UTC)
    with pytest.raises(TypeError, match="float"):
        Bar("NSE:RELIANCE-EQ", ts, 100.5, Decimal(101), Decimal(99), Decimal(100))  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="float"):
        OrderRequest("NSE:RELIANCE-EQ", OrderSide.BUY, 10.5)  # type: ignore[arg-type]

    with pytest.raises(TypeError, match="float"):
        OrderRequest(
            "NSE:RELIANCE-EQ",
            OrderSide.BUY,
            Decimal(10),
            limit_price=100.25,  # type: ignore[arg-type]
        )

    # Explicit strict=False still permits string/legacy coercion if opted in.
    b = Bar("NSE:RELIANCE-EQ", ts, 100.5, 101.0, 99.0, 100.0, strict=False)  # type: ignore[arg-type]
    assert b.open == Decimal("100.5")


@given(val=st.integers(min_value=5, max_value=50))
def test_hypothesis_parameter_step_invariant(val: int) -> None:
    class StepStrat(Strategy):
        fast = Parameter(default=10, min=5, max=50, step=5, kind="int")

    if (val - 5) % 5 == 0:
        assert StepStrat(fast=val).fast == val
    else:
        with pytest.raises(ValueError):
            StepStrat(fast=val)

"""Equal-weight lot-sized SIP sizing: exact Decimal math, whole shares, rebalance pool."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tantra_strategies.sdk.sizing import (
    EqualWeightLotPlan,
    equal_weight_lot_sip_plan,
    rebalance_equal_weight_lot_pool,
)


def test_lot_sip_plan_exact_formula_and_skip_unaffordable() -> None:
    prices = {
        "NSE:AAA": Decimal("100"),
        "NSE:BBB": Decimal("500"),
        "NSE:CCC": Decimal("2400"),  # sum = 3000; 2 lots = 6000; /3 = 2000 -> CCC gets 0
    }
    plan = equal_weight_lot_sip_plan(prices, lots=2)
    assert isinstance(plan, EqualWeightLotPlan)
    assert plan.lot_multiplier == Decimal(2)
    assert plan.basket_unit_cost == Decimal(3000)
    assert plan.sip_budget == Decimal(6000)
    assert plan.per_stock_budget == Decimal(2000)
    assert plan.quantities == {
        "NSE:AAA": Decimal(20),
        "NSE:BBB": Decimal(4),
        "NSE:CCC": Decimal(0),
    }
    assert plan.deployed_amount == Decimal(4000)
    assert plan.residual_cash == Decimal(2000)
    assert plan.unaffordable == ("NSE:CCC",)


def test_lot_sip_plan_respects_explicit_basket_size() -> None:
    # 2 priced stocks out of 30 entries -> divide by 30
    prices = {"NSE:AAA": Decimal("100"), "NSE:BBB": Decimal("200")}
    plan = equal_weight_lot_sip_plan(prices, lots=5, basket_size=30)
    assert plan.basket_unit_cost == Decimal(300)
    assert plan.sip_budget == Decimal(1500)
    assert plan.per_stock_budget == Decimal(50)
    assert plan.quantities == {"NSE:AAA": Decimal(0), "NSE:BBB": Decimal(0)}
    assert plan.unaffordable == ("NSE:AAA", "NSE:BBB")


def test_lot_sip_plan_validation() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        equal_weight_lot_sip_plan({}, lots=5)
    with pytest.raises(ValueError, match="lots"):
        equal_weight_lot_sip_plan({"NSE:AAA": Decimal("100")}, lots=0)
    with pytest.raises(ValueError, match="positive"):
        equal_weight_lot_sip_plan({"NSE:AAA": Decimal("0")}, lots=5)
    with pytest.raises(ValueError, match="basket_size"):
        equal_weight_lot_sip_plan(
            {"NSE:AAA": Decimal("100"), "NSE:BBB": Decimal("200")}, lots=5, basket_size=1
        )


@given(
    prices=st.lists(
        st.decimals(min_value=Decimal("1"), max_value=Decimal("50000"), places=2, allow_nan=False),
        min_size=1,
        max_size=30,
    ),
    lots=st.integers(min_value=1, max_value=10),
)
def test_lot_sip_plan_invariants(prices: list[Decimal], lots: int) -> None:
    price_map = {f"NSE:S{idx:02d}": p for idx, p in enumerate(prices)}
    plan = equal_weight_lot_sip_plan(price_map, lots=lots)
    assert plan.sip_budget == plan.basket_unit_cost * Decimal(lots)
    assert plan.deployed_amount <= plan.sip_budget
    assert plan.deployed_amount + plan.residual_cash == plan.sip_budget
    assert plan.residual_cash >= 0
    for sym, qty in plan.quantities.items():
        assert qty >= 0
        assert qty == qty.to_integral_value()
        assert qty * price_map[sym] <= plan.per_stock_budget


def test_rebalance_lot_pool_sells_excess_buys_shortfall_and_sweeps() -> None:
    prices = {
        "NSE:AAA": Decimal("100"),
        "NSE:BBB": Decimal("200"),
        "NSE:CCC": Decimal("2500"),
    }
    # Existing overweight in AAA (40 shares = 4000), BBB=0, CCC=0; cash_before=0
    # sum=2800; lots=2 -> sip=5600; total_equity = 4000 + 5600 = 9600; target = 3200/stock
    # target_qty: AAA=32 (sell 8 -> +800), BBB=16 (buy 16 -> -3200), CCC=1 (buy 1 -> -2500)
    # cash_after before sweep: 5600 + 800 - 3200 - 2500 = 700
    plan = rebalance_equal_weight_lot_pool(
        prices=prices,
        held_quantities={"NSE:AAA": Decimal(40), "NSE:BBB": Decimal(0), "NSE:CCC": Decimal(0)},
        pool_cash=Decimal(0),
        lots=2,
        sweep_residual=False,
    )
    assert plan.sip_budget == Decimal(5600)
    assert plan.sells == {"NSE:AAA": Decimal(8)}
    assert plan.buys == {"NSE:BBB": Decimal(16), "NSE:CCC": Decimal(1)}
    assert plan.target_quantities == {
        "NSE:AAA": Decimal(32),
        "NSE:BBB": Decimal(16),
        "NSE:CCC": Decimal(1),
    }
    assert plan.cash_after == Decimal(700)

    # With sweep enabled, CCC (2500) is below target (3200) while 700 < 2500,
    # so residual 700 stays in cash cleanly.
    swept = rebalance_equal_weight_lot_pool(
        prices=prices,
        held_quantities={"NSE:AAA": Decimal(40), "NSE:BBB": Decimal(0), "NSE:CCC": Decimal(0)},
        pool_cash=Decimal(0),
        lots=2,
        sweep_residual=True,
    )
    assert swept.cash_after >= 0
    for q in swept.target_quantities.values():
        assert q == q.to_integral_value()


def test_rebalance_lot_pool_sweeps_residual_cash_when_affordable() -> None:
    prices = {
        "NSE:AAA": Decimal("300"),
        "NSE:BBB": Decimal("400"),
        "NSE:CCC": Decimal("500"),
    }
    # sum = 1200, lots = 1 -> sip = 1200, per_stock = 400
    # floor qtys: AAA=1 (300), BBB=1 (400), CCC=0 (0) -> spent = 700, residual = 500
    # With sweep=True, CCC is 400 below target and costs 500 <= 500 -> sweep buys 1 CCC!
    plan = rebalance_equal_weight_lot_pool(
        prices=prices,
        held_quantities={},
        pool_cash=Decimal(0),
        lots=1,
        sweep_residual=True,
    )
    assert plan.buys == {"NSE:AAA": Decimal(1), "NSE:BBB": Decimal(1), "NSE:CCC": Decimal(1)}
    assert plan.cash_after == Decimal(0)


def test_rebalance_lot_pool_cashless_with_zero_lots() -> None:
    # Exact target case: AAA=200 (3 held = 600), target=300 -> sell 2 AAA (+400), buy 3 BBB (-300)
    # BBB hits exact 300 target so sweep leaves 100 cash rather than overweighting BBB.
    plan = rebalance_equal_weight_lot_pool(
        prices={"NSE:AAA": Decimal("200"), "NSE:BBB": Decimal("100")},
        held_quantities={"NSE:AAA": Decimal(3), "NSE:BBB": Decimal(0)},
        pool_cash=Decimal(0),
        lots=0,
        sweep_residual=True,
    )
    assert plan.sip_budget == Decimal(0)
    assert plan.sells == {"NSE:AAA": Decimal(2)}
    assert plan.buys == {"NSE:BBB": Decimal(3)}
    assert plan.cash_after == Decimal(100)

    # Underweight sweep case: AAA=250 (3 held = 750), target=375 -> sell 2 AAA (+500), buy 3 BBB
    # (-300), BBB is 300 < 375 so sweep deploys 1 more BBB -> 4 BBB total, 100 cash left.
    swept = rebalance_equal_weight_lot_pool(
        prices={"NSE:AAA": Decimal("250"), "NSE:BBB": Decimal("100")},
        held_quantities={"NSE:AAA": Decimal(3), "NSE:BBB": Decimal(0)},
        pool_cash=Decimal(0),
        lots=0,
        sweep_residual=True,
    )
    assert swept.sip_budget == Decimal(0)
    assert swept.sells == {"NSE:AAA": Decimal(2)}
    assert swept.buys == {"NSE:BBB": Decimal(4)}
    assert swept.cash_after == Decimal(100)

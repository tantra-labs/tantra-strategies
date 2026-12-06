"""Shared position sizing helpers (exact Decimal, zero floats, zero I/O).

1. ``risk_per_trade_qty`` (gap 0011): lot-rounded risk-per-trade sizing.
2. ``equal_weight_lot_sip_plan`` & ``rebalance_equal_weight_lot_pool``:
   whole-share equal-weight SIP sizing from basket lot multiples
   (``sip_budget = lots * sum(prices)``, ``per_stock = sip_budget / basket_size``,
   ``qty_i = floor(per_stock / price_i)``), with optional residual cash sweep and
   sells-before-buys portfolio rebalancing (including ``lots=0`` cashless rebalances).
3. ``prune_unaffordable_first_sip`` (gap 0021): permanently drop stocks whose Day-1
   price exceeds the equal-weight per-stock target.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

FillCostFn = Callable[[str, Decimal, Decimal], Decimal]


def _floor_lots(quantity: Decimal, lot: Decimal) -> Decimal:
    return (quantity / lot).to_integral_value(rounding=ROUND_DOWN) * lot


def _to_decimal(value: Decimal | int | str) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def risk_per_trade_qty(
    equity: Decimal,
    risk_pct: Decimal,
    one_r: Decimal,
    lot: Decimal,
    entry: Decimal,
    max_fraction: Decimal,
) -> Decimal:
    """Lot-rounded quantity risking ``risk_pct`` percent of ``equity`` per ``one_r`` of stop.

    Returns ``0`` when any of ``one_r``, ``lot`` or ``entry`` is not positive.
    """
    if one_r <= 0 or lot <= 0 or entry <= 0:
        return Decimal(0)
    quantity = _floor_lots(equity * risk_pct / Decimal(100) / one_r, lot)
    cap_notional = equity * max_fraction
    if quantity * entry > cap_notional:
        quantity = _floor_lots((cap_notional / entry).to_integral_value(rounding=ROUND_DOWN), lot)
    return quantity


def prune_unaffordable_first_sip(
    prices: Mapping[str, Decimal],
    *,
    pool_cash: Decimal,
    lots: Decimal | int | str,
) -> tuple[dict[str, Decimal], tuple[str, ...]]:
    """Drop symbols whose Day-1 price exceeds ``(pool_cash + trial_sip) / N``.

    Never drops all symbols: if every symbol exceeds target, keeps all ``prices``.
    """
    cleaned = _validate_prices(prices)
    lots_dec = _to_decimal(lots)
    if not lots_dec.is_finite() or lots_dec < 0:
        raise ValueError(f"lots must be non-negative, got {lots}")
    cash_dec = _to_decimal(pool_cash)
    trial_sip = sum(cleaned.values(), Decimal(0)) * lots_dec
    trial_target = (cash_dec + trial_sip) / Decimal(len(cleaned))
    dropped = tuple(sym for sym in sorted(cleaned) if cleaned[sym] > trial_target)
    if 0 < len(dropped) < len(cleaned):
        kept = {sym: px for sym, px in cleaned.items() if sym not in dropped}
        return kept, dropped
    return cleaned, ()


@dataclass(frozen=True, slots=True)
class EqualWeightLotPlan:
    """One SIP installment sized from basket lot multiples in whole shares."""

    lot_multiplier: Decimal
    basket_unit_cost: Decimal
    sip_budget: Decimal
    per_stock_budget: Decimal
    quantities: dict[str, Decimal]
    deployed_amount: Decimal
    residual_cash: Decimal
    unaffordable: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EqualWeightRebalancePlan:
    """Outcome of injecting a dynamic lot-sized SIP and rebalancing in whole shares."""

    lot_plan: EqualWeightLotPlan
    sip_budget: Decimal
    total_equity_before_trades: Decimal
    per_stock_target: Decimal
    target_quantities: dict[str, Decimal]
    sells: dict[str, Decimal]
    buys: dict[str, Decimal]
    fees: Decimal
    cash_after: Decimal
    unaffordable: tuple[str, ...]


def _validate_prices(prices: Mapping[str, Decimal]) -> dict[str, Decimal]:
    if not prices:
        raise ValueError("prices must be non-empty")
    cleaned: dict[str, Decimal] = {}
    for sym in sorted(prices):
        px = _to_decimal(prices[sym])
        if not px.is_finite() or px <= 0:
            raise ValueError(f"price for {sym} must be positive, got {px}")
        cleaned[sym] = px
    return cleaned


def _lot_plan_from_cleaned(
    cleaned: Mapping[str, Decimal],
    lots_dec: Decimal,
    denom: int,
) -> EqualWeightLotPlan:
    unit_cost = sum(cleaned.values(), Decimal(0))
    sip_budget = unit_cost * lots_dec
    per_stock = sip_budget / Decimal(denom)

    quantities: dict[str, Decimal] = {}
    deployed = Decimal(0)
    unaffordable: list[str] = []
    for sym, px in cleaned.items():
        qty = (per_stock / px).to_integral_value(rounding=ROUND_DOWN)
        quantities[sym] = qty
        if qty == 0:
            unaffordable.append(sym)
        else:
            deployed += qty * px

    return EqualWeightLotPlan(
        lot_multiplier=lots_dec,
        basket_unit_cost=unit_cost,
        sip_budget=sip_budget,
        per_stock_budget=per_stock,
        quantities=quantities,
        deployed_amount=deployed,
        residual_cash=sip_budget - deployed,
        unaffordable=tuple(unaffordable),
    )


def equal_weight_lot_sip_plan(
    prices: Mapping[str, Decimal],
    lots: Decimal | int | str,
    *,
    basket_size: int | None = None,
) -> EqualWeightLotPlan:
    """Compute a whole-share equal-weight SIP installment from ``lots`` basket multiples.

    1. ``basket_unit_cost = sum(prices.values())`` (cost of 1 share of each priced stock).
    2. ``sip_budget = basket_unit_cost * lots``.
    3. ``per_stock_budget = sip_budget / (basket_size or len(prices))``.
    4. ``qty[sym] = floor(per_stock_budget / price[sym])`` (whole shares; 0 if unaffordable).
    """
    cleaned = _validate_prices(prices)
    lots_dec = _to_decimal(lots)
    if not lots_dec.is_finite() or lots_dec <= 0:
        raise ValueError(f"lots must be positive, got {lots}")
    n_priced = len(cleaned)
    denom = basket_size if basket_size is not None else n_priced
    if denom < n_priced:
        raise ValueError(f"basket_size ({denom}) cannot be smaller than priced count ({n_priced})")
    return _lot_plan_from_cleaned(cleaned, lots_dec, denom)


def _order_cost(
    side: str,
    qty: Decimal,
    price: Decimal,
    fee_rate: Decimal,
    fill_cost_fn: FillCostFn | None,
) -> Decimal:
    if qty <= 0:
        return Decimal(0)
    if fill_cost_fn is not None:
        return fill_cost_fn(side, qty, price)
    return qty * price * fee_rate


def _max_affordable_shares(
    desired_add: Decimal,
    price: Decimal,
    available_cash: Decimal,
    fee_rate: Decimal,
    fill_cost_fn: FillCostFn | None,
) -> Decimal:
    if desired_add <= 0 or available_cash <= 0 or price <= 0:
        return Decimal(0)
    if fill_cost_fn is None:
        unit_cost = price * (Decimal(1) + fee_rate)
        affordable = (available_cash / unit_cost).to_integral_value(rounding=ROUND_DOWN)
        return min(desired_add, affordable)
    affordable = (available_cash / price).to_integral_value(rounding=ROUND_DOWN)
    qty = min(desired_add, affordable)
    while qty > 0:
        total = qty * price + fill_cost_fn("buy", qty, price)
        if total <= available_cash:
            return qty
        qty -= Decimal(1)
    return Decimal(0)


def rebalance_equal_weight_lot_pool(
    prices: Mapping[str, Decimal],
    held_quantities: Mapping[str, Decimal],
    pool_cash: Decimal,
    lots: Decimal | int | str,
    *,
    basket_size: int | None = None,
    sweep_residual: bool = True,
    fee_rate: Decimal = Decimal(0),
    fill_cost_fn: FillCostFn | None = None,
) -> EqualWeightRebalancePlan:
    """Inject a dynamic lot-sized SIP and rebalance the full portfolio in whole shares.

    Passing ``lots=0`` runs a cashless equal-weight rebalance over the existing pool
    (used once a finite SIP count such as 10 installments has been completed).
    """
    if fee_rate < 0 or fee_rate >= 1:
        raise ValueError(f"fee_rate must be in [0, 1), got {fee_rate}")
    cleaned_prices = _validate_prices(prices)
    lots_dec = _to_decimal(lots)
    if not lots_dec.is_finite() or lots_dec < 0:
        raise ValueError(f"lots must be non-negative, got {lots}")
    n_priced = len(cleaned_prices)
    denom_int = basket_size if basket_size is not None else n_priced
    if denom_int < n_priced:
        raise ValueError(
            f"basket_size ({denom_int}) cannot be smaller than priced count ({n_priced})"
        )

    lot_plan = _lot_plan_from_cleaned(cleaned_prices, lots_dec, denom_int)
    denom = Decimal(denom_int)

    qty: dict[str, Decimal] = {
        sym: _to_decimal(held_quantities.get(sym, Decimal(0))) for sym in cleaned_prices
    }
    cash = _to_decimal(pool_cash) + lot_plan.sip_budget
    holdings_val = sum((qty[s] * cleaned_prices[s] for s in cleaned_prices), Decimal(0))
    total_equity = cash + holdings_val
    per_stock_target = total_equity / denom if total_equity > 0 else Decimal(0)

    desired: dict[str, Decimal] = {}
    for sym, px in cleaned_prices.items():
        desired[sym] = (
            (per_stock_target / px).to_integral_value(rounding=ROUND_DOWN)
            if per_stock_target > 0
            else Decimal(0)
        )

    sells: dict[str, Decimal] = {}
    buys: dict[str, Decimal] = {}
    total_fees = Decimal(0)

    # Sells first (raise cash)
    for sym in sorted(cleaned_prices):
        if qty[sym] > desired[sym]:
            sell_qty = qty[sym] - desired[sym]
            px = cleaned_prices[sym]
            notional = sell_qty * px
            cost = _order_cost("sell", sell_qty, px, fee_rate, fill_cost_fn)
            qty[sym] -= sell_qty
            cash += notional - cost
            total_fees += cost
            sells[sym] = sell_qty

    # Buys ordered by largest rupee shortfall first
    shortfalls = sorted(
        (s for s in cleaned_prices if desired[s] > qty[s]),
        key=lambda s: (-(desired[s] - qty[s]) * cleaned_prices[s], s),
    )
    for sym in shortfalls:
        px = cleaned_prices[sym]
        add_qty = _max_affordable_shares(desired[sym] - qty[sym], px, cash, fee_rate, fill_cost_fn)
        if add_qty <= 0:
            continue
        notional = add_qty * px
        cost = _order_cost("buy", add_qty, px, fee_rate, fill_cost_fn)
        qty[sym] += add_qty
        cash -= notional + cost
        total_fees += cost
        buys[sym] = buys.get(sym, Decimal(0)) + add_qty

    # Optional residual cash sweep into underweight affordable stocks
    if sweep_residual and cash > 0 and per_stock_target > 0:
        while True:
            underweight = [
                sym
                for sym, px in cleaned_prices.items()
                if qty[sym] * px < per_stock_target
                and px + _order_cost("buy", Decimal(1), px, fee_rate, fill_cost_fn) <= cash
            ]
            if not underweight:
                break
            best = min(
                underweight,
                key=lambda s: (
                    qty[s] * cleaned_prices[s] - per_stock_target,
                    cleaned_prices[s],
                    s,
                ),
            )
            px = cleaned_prices[best]
            cost = _order_cost("buy", Decimal(1), px, fee_rate, fill_cost_fn)
            qty[best] += Decimal(1)
            cash -= px + cost
            total_fees += cost
            buys[best] = buys.get(best, Decimal(0)) + Decimal(1)

    unaffordable = tuple(sym for sym in sorted(cleaned_prices) if qty[sym] == 0)
    return EqualWeightRebalancePlan(
        lot_plan=lot_plan,
        sip_budget=lot_plan.sip_budget,
        total_equity_before_trades=total_equity,
        per_stock_target=per_stock_target,
        target_quantities=qty,
        sells=sells,
        buys=buys,
        fees=total_fees,
        cash_after=cash,
        unaffordable=unaffordable,
    )


__all__ = [
    "EqualWeightLotPlan",
    "EqualWeightRebalancePlan",
    "FillCostFn",
    "equal_weight_lot_sip_plan",
    "prune_unaffordable_first_sip",
    "rebalance_equal_weight_lot_pool",
    "risk_per_trade_qty",
]

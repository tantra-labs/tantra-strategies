"""Shared risk-per-trade position sizing (gap 0011).

One algorithm for every strategy that sizes from a per-trade risk budget:
``floor(equity * risk_pct / 100 / one_r)`` rounded down to a lot multiple, then
capped so that ``quantity * entry <= equity * max_fraction``. With ``lot = 1`` and
a non-binding cap it equals ``tantra.sizing.risk_budget`` (golden vector
``tests/golden/sizing_golden.json``). Exact ``Decimal`` throughout.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal


def _floor_lots(quantity: Decimal, lot: Decimal) -> Decimal:
    return (quantity / lot).to_integral_value(rounding=ROUND_DOWN) * lot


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

"""M7 Risk & Trade Manager: Decimal sizing, partial schedule, trailing, Indian costs & caps."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal


@dataclass(frozen=True, slots=True)
class CostConfig:
    """Indian NSE intraday cost parameters (zero-floats, strictly Decimal)."""

    brokerage_per_order: Decimal = Decimal("20")
    stt_sell_rate: Decimal = Decimal("0.00025")
    txn_sebi_rate: Decimal = Decimal("0.0000345")
    gst_rate: Decimal = Decimal("0.18")
    slippage_bps: Decimal = Decimal("2")
    tick_size: Decimal = Decimal("0.05")
    include_costs: bool = True


@dataclass(frozen=True, slots=True)
class RiskConfig:
    """Account risk, stop scaling, partial exits, and daily halt limits."""

    initial_equity: Decimal = Decimal("1000000")
    risk_per_trade_pct: Decimal = Decimal("0.0075")  # 0.75% equity
    daily_loss_cap_pct: Decimal = Decimal("0.015")  # 1.5% equity
    max_losses_per_day: int = 2
    max_trades_per_day: int = 3
    high_regime_risk_mult: Decimal = Decimal("0.5")
    high_regime_stop_mult: Decimal = Decimal("1.25")


@dataclass(frozen=True, slots=True)
class TradeSizing:
    """Computed quantity and regime-adjusted stop distance."""

    qty: int
    stop_price: Decimal
    stop_distance: Decimal
    risk_amount: Decimal


def compute_order_cost(
    price: Decimal,
    qty: int,
    *,
    is_sell: bool,
    cfg: CostConfig,
) -> Decimal:
    """Compute one-leg execution cost + slippage + 1 tick in INR."""
    if not cfg.include_costs or qty <= 0 or price <= 0:
        return Decimal(0)
    notional = price * Decimal(qty)
    brokerage = cfg.brokerage_per_order
    stt = (
        (notional * cfg.stt_sell_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if is_sell
        else Decimal(0)
    )
    txn = notional * cfg.txn_sebi_rate
    gst = (brokerage + txn) * cfg.gst_rate
    slippage = notional * (cfg.slippage_bps / Decimal(10000)) + (Decimal(qty) * cfg.tick_size)
    return (brokerage + stt + txn + gst + slippage).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def apply_regime_stop(
    side: str,
    entry: Decimal,
    raw_stop: Decimal,
    regime: str,
    cfg: RiskConfig,
) -> Decimal:
    """Widen stop distance x1.25 in HIGH volatility regime while guarding direction."""
    dist = abs(entry - raw_stop)
    if regime == "HIGH":
        dist = dist * cfg.high_regime_stop_mult
    if dist <= 0:
        dist = Decimal("0.05")
    if side == "LONG":
        return max(Decimal("0.05"), entry - dist)
    return entry + dist


def size_trade(
    equity: Decimal,
    side: str,
    entry: Decimal,
    raw_stop: Decimal,
    regime: str,
    cfg: RiskConfig,
) -> TradeSizing:
    """Calculate share quantity = floor(risk_amount / stop_distance), minimum 1 share."""
    stop_price = apply_regime_stop(side, entry, raw_stop, regime, cfg)
    stop_distance = max(abs(entry - stop_price), Decimal("0.05"))
    risk_pct = cfg.risk_per_trade_pct
    if regime == "HIGH":
        risk_pct = risk_pct * cfg.high_regime_risk_mult
    risk_amount = max(Decimal(0), equity * risk_pct)
    raw_qty = (risk_amount / stop_distance).to_integral_value(rounding=ROUND_FLOOR)
    qty = max(1, int(raw_qty))
    return TradeSizing(
        qty=qty,
        stop_price=stop_price,
        stop_distance=stop_distance,
        risk_amount=risk_amount,
    )


def allocate_partial_quantities(total_qty: int) -> tuple[int, int, int]:
    """Allocate 50% / 25% / 25% exit shares across T1, T2, and T3."""
    if total_qty <= 1:
        return 0, 0, total_qty
    if total_qty == 2:
        return 1, 0, 1
    if total_qty == 3:
        return 1, 1, 1
    q1 = max(1, total_qty // 2)
    q2 = max(1, total_qty // 4)
    q3 = max(1, total_qty - q1 - q2)
    if q1 + q2 + q3 > total_qty:
        q1 = total_qty - q2 - q3
    return q1, q2, q3

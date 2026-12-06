"""Trade Plan SDK primitives & pure-Decimal helpers (plan 0003 Phases 1-3).

Phase 4/5 full Rust ``TradeManager`` delegation awaits Wave 4 ``tantra.trade_plan``
in ``tantra-ffi`` (see ``tantra-strategies/docs/plans/0003-trade-plan-sdk.md``).
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum

from tantra_strategies.sdk.order import OrderSide


class TradeActionKind(StrEnum):
    """Lifecycle actions dispatched to ``Strategy.on_trade_action``."""

    ENTRY = "entry"
    STOP_UPDATED = "stop_updated"
    PARTIAL_EXIT = "partial_exit"
    TIME_STOP = "time_stop"
    TARGET_HIT = "target_hit"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class TradeAction:
    """Action event delivered to ``Strategy.on_trade_action``."""

    instrument: str
    kind: TradeActionKind
    side: OrderSide
    new_stop: Decimal | None = None
    old_stop: Decimal | None = None
    quantity: Decimal | None = None
    price: Decimal | None = None
    realized_r: Decimal | None = None
    ts: datetime | None = None
    reason: str = ""


@dataclass(frozen=True, slots=True)
class TradePlanOutcome:
    """Sized entry/stop/target parameters returned by :func:`plan_trade`."""

    instrument: str
    side: OrderSide
    entry: Decimal
    stop: Decimal
    target: Decimal | None
    quantity: Decimal
    risk_amount: Decimal
    risk_reward: Decimal | None


def plan_trade(
    instrument: str,
    side: OrderSide,
    entry: Decimal,
    stop: Decimal,
    *,
    equity: Decimal,
    risk_pct: Decimal = Decimal("1"),
    lot_size: Decimal = Decimal("1"),
    target: Decimal | None = None,
    reward_r: Decimal | None = None,
) -> TradePlanOutcome:
    """Compute a risk-sized trade plan using ``tantra.trade_plan`` when available."""
    try:
        wheel_tp = importlib.import_module("tantra.trade_plan")
    except ModuleNotFoundError:
        wheel_tp = None

    if wheel_tp is not None and hasattr(wheel_tp, "plan_trade"):
        delegated = wheel_tp.plan_trade(
            instrument=instrument,
            side=side.value,
            entry=entry,
            stop=stop,
            equity=equity,
            risk_pct=risk_pct,
            lot_size=lot_size,
            target=target,
            reward_r=reward_r,
        )
        if isinstance(delegated, TradePlanOutcome):
            return delegated

    one_r = abs(entry - stop)
    if one_r <= 0 or lot_size <= 0 or equity <= 0 or risk_pct < 0:
        raise ValueError("entry != stop, lot_size > 0, equity > 0, and risk_pct >= 0 required")
    risk_budget = equity * risk_pct / Decimal("100")
    raw_qty = risk_budget / one_r
    lots = (raw_qty / lot_size).to_integral_value(rounding=ROUND_DOWN)
    qty = lots * lot_size
    computed_target = target
    if computed_target is None and reward_r is not None:
        delta = one_r * reward_r
        computed_target = entry + delta if side is OrderSide.BUY else entry - delta
    rr: Decimal | None = None
    if computed_target is not None:
        reward = abs(computed_target - entry)
        rr = reward / one_r
    return TradePlanOutcome(
        instrument=instrument,
        side=side,
        entry=entry,
        stop=stop,
        target=computed_target,
        quantity=qty,
        risk_amount=qty * one_r,
        risk_reward=rr,
    )

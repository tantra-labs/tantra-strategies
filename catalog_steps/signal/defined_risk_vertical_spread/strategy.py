"""Catalog twin of ``DefinedRiskVerticalSpread``
(``tantra_strategies.strategies.defined_risk_spread``).

Wheel-API catalog surface for root plan 0024 UC2; the SDK strategy runs behind
:class:`tantra_strategies.sdk.BasketWheelSdkBridge` and its fills are replayed on the wheel ledger.
"""

from __future__ import annotations

from typing import Any

from tantra.bar import Bar as WheelBar
from tantra.base import Parameter, Strategy
from tantra.funding import CashFlow

from tantra_strategies.sdk import BasketWheelSdkBridge
from tantra_strategies.strategies.defined_risk_spread import DefinedRiskVerticalSpread


class DefinedRiskVerticalSpreadStep(Strategy):
    """Runnable wheel-API wrapper around :class:`DefinedRiskVerticalSpread`."""

    name = "defined_risk_vertical_spread"

    underlying = Parameter(default="NSE:NIFTY50-INDEX")
    long_leg = Parameter(default="NFO:NIFTY26JAN24000CE")
    short_leg = Parameter(default="NFO:NIFTY26JAN24200CE")
    long_strike = Parameter(default="24000")
    short_strike = Parameter(default="24200")
    direction = Parameter(default="bull_call")
    lot_size = Parameter(default=75, min=1, max=10000, step=1)
    capital = Parameter(default=10_000, min=1, max=10_000_000_000, step=1)
    iv_expected_move_pct = Parameter(default="2.0")
    theta_per_day = Parameter(default="0")
    fallback_instrument = Parameter(default="NSE:NIFTYBEES-EQ")
    max_single_trade_loss_pct = Parameter(default="25")
    max_fee_drag_bps_of_capital = Parameter(default="150")
    max_fee_drag_bps_of_premium = Parameter(default="500")

    def __init__(self, config: object | None = None) -> None:
        if config is not None:
            self._params = dict(getattr(config, "params", {}))
        self._bridge = BasketWheelSdkBridge(self._build_sdk)

    def _build_sdk(self) -> DefinedRiskVerticalSpread:
        return DefinedRiskVerticalSpread(
            underlying=str(self.underlying),
            long_leg=str(self.long_leg),
            short_leg=str(self.short_leg),
            long_strike=str(self.long_strike),
            short_strike=str(self.short_strike),
            direction=str(self.direction),
            lot_size=int(self.lot_size),
            capital=int(self.capital),
            iv_expected_move_pct=str(self.iv_expected_move_pct),
            theta_per_day=str(self.theta_per_day),
            fallback_instrument=str(self.fallback_instrument),
            max_single_trade_loss_pct=str(self.max_single_trade_loss_pct),
            max_fee_drag_bps_of_capital=str(self.max_fee_drag_bps_of_capital),
            max_fee_drag_bps_of_premium=str(self.max_fee_drag_bps_of_premium),
        )

    def on_start(self) -> None:
        self._bridge.start(self)

    def on_bar(self, bar: WheelBar, ctx: Any = None) -> None:
        del ctx
        self._bridge.on_wheel_bar(self, bar)

    def on_cashflow(self, flow: CashFlow) -> None:
        self._bridge.on_wheel_cashflow(self, flow)

    def on_stop(self) -> None:
        self._bridge.stop()

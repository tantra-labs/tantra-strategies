"""Catalog twin of ``MonthlySipSwingCoreSatellite``
(``tantra_strategies.strategies.sip_core_satellite``).

Wheel-API catalog surface for root plan 0024 UC3; the SDK strategy runs behind
:class:`tantra_strategies.sdk.BasketWheelSdkBridge` and its fills are replayed on the wheel ledger.
"""

from __future__ import annotations

from typing import Any

from tantra.bar import Bar as WheelBar
from tantra.base import Parameter, Strategy
from tantra.funding import CashFlow

from tantra_strategies.sdk import BasketWheelSdkBridge
from tantra_strategies.strategies.sip_core_satellite import MonthlySipSwingCoreSatellite


class MonthlySipSwingCoreSatelliteStep(Strategy):
    """Runnable wheel-API wrapper around :class:`MonthlySipSwingCoreSatellite`."""

    name = "monthly_sip_swing_core_satellite"

    core_instruments = Parameter(default="NSE:NIFTYBEES-EQ,NSE:JUNIORBEES-EQ")
    satellite_instruments = Parameter(
        default="NSE:RELIANCE-EQ,NSE:TCS-EQ,NSE:HDFCBANK-EQ,NSE:INFY-EQ"
    )
    sectors = Parameter(
        default="NSE:NIFTYBEES-EQ=Index;NSE:JUNIORBEES-EQ=Index;NSE:RELIANCE-EQ=Energy;NSE:TCS-EQ=IT;NSE:HDFCBANK-EQ=Financials;NSE:INFY-EQ=IT"
    )
    core_fraction = Parameter(default="0.70")
    satellite_top_n = Parameter(default=2, min=1, max=10, step=1)
    adr_period = Parameter(default=20, min=2, max=100, step=1)
    chandelier_period = Parameter(default=22, min=2, max=100, step=1)
    chandelier_mult = Parameter(default="3")
    regime_instrument = Parameter(default="NSE:NIFTY50-INDEX")
    regime_period = Parameter(default=50, min=5, max=200, step=1)
    max_sector_weight = Parameter(default="0.30")

    def __init__(self, config: object | None = None) -> None:
        if config is not None:
            self._params = dict(getattr(config, "params", {}))
        self._bridge = BasketWheelSdkBridge(self._build_sdk)

    def _build_sdk(self) -> MonthlySipSwingCoreSatellite:
        return MonthlySipSwingCoreSatellite(
            core_instruments=str(self.core_instruments),
            satellite_instruments=str(self.satellite_instruments),
            sectors=str(self.sectors),
            core_fraction=str(self.core_fraction),
            satellite_top_n=int(self.satellite_top_n),
            adr_period=int(self.adr_period),
            chandelier_period=int(self.chandelier_period),
            chandelier_mult=str(self.chandelier_mult),
            regime_instrument=str(self.regime_instrument),
            regime_period=int(self.regime_period),
            max_sector_weight=str(self.max_sector_weight),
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

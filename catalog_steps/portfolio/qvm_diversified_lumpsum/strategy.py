"""Catalog twin of :class:`tantra_strategies.strategies.qvm_lumpsum.QvmDiversifiedLumpSum`.

Wheel-API catalog surface for root plan 0024 UC1; the SDK strategy runs behind
:class:`tantra_strategies.sdk.BasketWheelSdkBridge` and its fills are replayed on the wheel ledger.
"""

from __future__ import annotations

from typing import Any

from tantra.bar import Bar as WheelBar
from tantra.base import Parameter, Strategy
from tantra.funding import CashFlow

from tantra_strategies.sdk import BasketWheelSdkBridge
from tantra_strategies.strategies.qvm_lumpsum import QvmDiversifiedLumpSum


class QvmDiversifiedLumpsumStep(Strategy):
    """Runnable wheel-API wrapper around :class:`QvmDiversifiedLumpSum`."""

    name = "qvm_diversified_lumpsum"

    instruments = Parameter(
        default="NSE:INFY-EQ,NSE:TCS-EQ,NSE:HDFCBANK-EQ,NSE:ICICIBANK-EQ,NSE:RELIANCE-EQ,NSE:ITC-EQ,NSE:LT-EQ,NSE:SUNPHARMA-EQ"
    )
    sectors = Parameter(
        default="NSE:INFY-EQ=IT;NSE:TCS-EQ=IT;NSE:HDFCBANK-EQ=Financials;NSE:ICICIBANK-EQ=Financials;NSE:RELIANCE-EQ=Energy;NSE:ITC-EQ=FMCG;NSE:LT-EQ=Industrials;NSE:SUNPHARMA-EQ=Healthcare"
    )
    factor_scores = Parameter(default="")
    capital = Parameter(default=100_000, min=1, max=10_000_000_000, step=1)
    lookback = Parameter(default=60, min=2, max=252, step=1)
    top_n = Parameter(default=5, min=1, max=20, step=1)
    regime_instrument = Parameter(default="NSE:NIFTY50-INDEX")
    regime_period = Parameter(default=50, min=5, max=200, step=1)
    risk_off_fraction = Parameter(default="0.50")
    max_single_weight = Parameter(default="0.20")
    max_sector_weight = Parameter(default="0.30")

    def __init__(self, config: object | None = None) -> None:
        if config is not None:
            self._params = dict(getattr(config, "params", {}))
        self._bridge = BasketWheelSdkBridge(self._build_sdk)

    def _build_sdk(self) -> QvmDiversifiedLumpSum:
        return QvmDiversifiedLumpSum(
            instruments=str(self.instruments),
            sectors=str(self.sectors),
            factor_scores=str(self.factor_scores),
            capital=int(self.capital),
            lookback=int(self.lookback),
            top_n=int(self.top_n),
            regime_instrument=str(self.regime_instrument),
            regime_period=int(self.regime_period),
            risk_off_fraction=str(self.risk_off_fraction),
            max_single_weight=str(self.max_single_weight),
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

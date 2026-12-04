"""Ported StockSharp strategy families (Quoting, Arbitrage, Market Making,
Mean Reversion, Turtle, Risk Parity), execution slicers, and flagship EE+/ORB-15."""

from tantra_strategies.strategies.alpha30 import Alpha30Factor
from tantra_strategies.strategies.arbitrage import CashFuturesArbitrage
from tantra_strategies.strategies.composite_signal import CompositeSignalStrategy
from tantra_strategies.strategies.defined_risk_spread import DefinedRiskVerticalSpread
from tantra_strategies.strategies.elephant_edge import ElephantEdgeStrategy
from tantra_strategies.strategies.equal_weight import EqualWeight, EqualWeightLotSip
from tantra_strategies.strategies.execution import TWAPSlicer, VWAPSlicer
from tantra_strategies.strategies.market_making import MarketMakingStrategy
from tantra_strategies.strategies.mean_reversion import BollingerMeanReversion
from tantra_strategies.strategies.options import CoveredCallWriter
from tantra_strategies.strategies.orb15 import Orb15Strategy
from tantra_strategies.strategies.predictive_ranges import (
    PrTrendPullbackStrategy,
    PrVidyaBreakoutStrategy,
)
from tantra_strategies.strategies.quoting import QuotingStrategy
from tantra_strategies.strategies.qvm_lumpsum import QvmDiversifiedLumpSum
from tantra_strategies.strategies.risk_parity import RiskParity
from tantra_strategies.strategies.sip_core_satellite import MonthlySipSwingCoreSatellite
from tantra_strategies.strategies.sizing import FixedFractional
from tantra_strategies.strategies.turtle import TurtleBreakout

__all__ = [
    "Alpha30Factor",
    "BollingerMeanReversion",
    "CashFuturesArbitrage",
    "CompositeSignalStrategy",
    "CoveredCallWriter",
    "DefinedRiskVerticalSpread",
    "ElephantEdgeStrategy",
    "EqualWeight",
    "EqualWeightLotSip",
    "FixedFractional",
    "MarketMakingStrategy",
    "MonthlySipSwingCoreSatellite",
    "Orb15Strategy",
    "PrTrendPullbackStrategy",
    "PrVidyaBreakoutStrategy",
    "QuotingStrategy",
    "QvmDiversifiedLumpSum",
    "RiskParity",
    "TWAPSlicer",
    "TurtleBreakout",
    "VWAPSlicer",
]

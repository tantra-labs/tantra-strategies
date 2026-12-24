"""EE-Club-v2.0 educational reconstruction package (M1-M8 + Pine v5 + walk-forward harness)."""

from tantra_strategies.ee_club_v2.ee2_alerts import DashboardRow, SignalOutput, make_signal_id
from tantra_strategies.ee_club_v2.ee2_backtest import (
    BacktestReport,
    SensitivityCell,
    SetupMetrics,
    YearlyMetrics,
    bootstrap_expectancy_ci,
    format_report_markdown,
    hash_bars,
    hash_trades,
    run_sensitivity_grid,
    run_walk_forward_backtest,
)
from tantra_strategies.ee_club_v2.ee2_bias import BiasSnapshot, compute_bias
from tantra_strategies.ee_club_v2.ee2_context import (
    CompletedSessionHistory,
    PreviousDayOhlc,
    SessionContextEngine,
    SessionContextSnapshot,
)
from tantra_strategies.ee_club_v2.ee2_midline import (
    VALID_BLUE_LINE_VARIANTS,
    BlueLineEngine,
    MidlineSnapshot,
)
from tantra_strategies.ee_club_v2.ee2_risk import CostConfig, RiskConfig, TradeSizing
from tantra_strategies.ee_club_v2.ee2_signals import (
    CompletedTrade,
    EeClubV2Config,
    EeClubV2Engine,
    SetupCandidate,
)
from tantra_strategies.ee_club_v2.ee2_validate import (
    VALID_VALIDATION_MODES,
    ValidationResult,
    validate_entry_bar,
)
from tantra_strategies.ee_club_v2.ee2_zones import (
    VALID_BAND_WIDTH_MODES,
    ZoneBand,
    ZoneSnapshot,
    compute_zones,
)

__all__ = [
    "VALID_BAND_WIDTH_MODES",
    "VALID_BLUE_LINE_VARIANTS",
    "VALID_VALIDATION_MODES",
    "BacktestReport",
    "BiasSnapshot",
    "BlueLineEngine",
    "CompletedSessionHistory",
    "CompletedTrade",
    "CostConfig",
    "DashboardRow",
    "EeClubV2Config",
    "EeClubV2Engine",
    "MidlineSnapshot",
    "PreviousDayOhlc",
    "RiskConfig",
    "SensitivityCell",
    "SessionContextEngine",
    "SessionContextSnapshot",
    "SetupCandidate",
    "SetupMetrics",
    "SignalOutput",
    "TradeSizing",
    "ValidationResult",
    "YearlyMetrics",
    "ZoneBand",
    "ZoneSnapshot",
    "bootstrap_expectancy_ci",
    "compute_bias",
    "compute_zones",
    "format_report_markdown",
    "hash_bars",
    "hash_trades",
    "make_signal_id",
    "run_sensitivity_grid",
    "run_walk_forward_backtest",
    "validate_entry_bar",
]

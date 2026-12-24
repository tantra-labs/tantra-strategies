"""EE-Club-v2.0 walk-forward backtester, sensitivity grid, bootstrap CI, DSR & reproducibility."""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from tantra_strategies.ee_club_v2.ee2_risk import CostConfig, RiskConfig
from tantra_strategies.ee_club_v2.ee2_signals import (
    CompletedTrade,
    EeClubV2Config,
    EeClubV2Engine,
)
from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.clock import to_ist


@dataclass(frozen=True, slots=True)
class SetupMetrics:
    """Per-setup performance breakdown (S1 | S2 | S3 | S4 | S5)."""

    setup_code: str
    trades: int
    wins: int
    win_rate_pct: Decimal
    expectancy_r: Decimal
    expectancy_r_frictionless: Decimal
    profit_factor: Decimal
    profit_factor_frictionless: Decimal
    max_dd_r: Decimal
    avg_hold_bars: Decimal
    net_pnl: Decimal
    gross_pnl: Decimal


@dataclass(frozen=True, slots=True)
class YearlyMetrics:
    """Per-calendar-year breakdown."""

    year: int
    trades: int
    win_rate_pct: Decimal
    expectancy_r: Decimal
    net_pnl: Decimal


@dataclass(frozen=True, slots=True)
class SensitivityCell:
    """One parameter configuration outcome in the sensitivity sweep."""

    blue_line_variant: str
    percentile: Decimal
    band_alpha: Decimal
    vol_mult: Decimal
    disabled_setup: str | None
    trades: int
    win_rate_pct: Decimal
    expectancy_r: Decimal
    expectancy_r_frictionless: Decimal
    profit_factor: Decimal
    max_dd_r: Decimal
    sharpe_annualized: Decimal
    trade_hash: str


@dataclass(frozen=True, slots=True)
class BacktestReport:
    """Full reproducible Section 13 backtest output."""

    seed: int
    data_hash: str
    trade_hash: str
    train_sessions: int
    test_sessions: int
    window_count: int
    total_bars: int
    trades: tuple[CompletedTrade, ...]
    per_setup: dict[str, SetupMetrics]
    per_year: tuple[YearlyMetrics, ...]
    signal_counts: dict[str, int]
    no_trade_reasons: dict[str, int]
    halt_days: int
    overall_trades: int
    win_rate_pct: Decimal
    expectancy_r: Decimal
    expectancy_r_frictionless: Decimal
    profit_factor: Decimal
    profit_factor_frictionless: Decimal
    max_dd_r: Decimal
    bootstrap_ci_low_r: Decimal
    bootstrap_ci_high_r: Decimal
    sharpe_annualized: Decimal
    deflated_sharpe: Decimal


def hash_bars(bars: tuple[Bar, ...] | list[Bar]) -> str:
    """Compute canonical SHA-256 snapshot hash over OHLCV bar sequence."""
    h = hashlib.sha256()
    for b in bars:
        line = f"{b.instrument}|{b.ts.isoformat()}|{b.open}|{b.high}|{b.low}|{b.close}|{b.volume}\n"
        h.update(line.encode("utf-8"))
    return h.hexdigest()


def hash_trades(trades: tuple[CompletedTrade, ...] | list[CompletedTrade]) -> str:
    """Compute canonical SHA-256 hash over realized trade sequence."""
    h = hashlib.sha256()
    for t in trades:
        line = (
            f"{t.setup_code}|{t.side}|{t.entry_time.isoformat()}|{t.exit_time.isoformat()}|"
            f"{t.entry_price}|{t.exit_price}|{t.qty}|{t.net_pnl}|{t.exit_reason}\n"
        )
        h.update(line.encode("utf-8"))
    return h.hexdigest()


def _compute_setup_metrics(code: str, trades: list[CompletedTrade]) -> SetupMetrics:
    n = len(trades)
    if n == 0:
        return SetupMetrics(
            setup_code=code,
            trades=0,
            wins=0,
            win_rate_pct=Decimal(0),
            expectancy_r=Decimal(0),
            expectancy_r_frictionless=Decimal(0),
            profit_factor=Decimal(0),
            profit_factor_frictionless=Decimal(0),
            max_dd_r=Decimal(0),
            avg_hold_bars=Decimal(0),
            net_pnl=Decimal(0),
            gross_pnl=Decimal(0),
        )

    wins = sum(1 for t in trades if t.net_pnl > 0)
    wr = (Decimal(wins) * Decimal(100) / Decimal(n)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    sum_r = sum((t.r_multiple for t in trades), Decimal(0))
    sum_r_gross = sum((t.r_multiple_gross for t in trades), Decimal(0))
    exp_r = (sum_r / Decimal(n)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    exp_r_gross = (sum_r_gross / Decimal(n)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

    pos_r = sum((t.r_multiple for t in trades if t.r_multiple > 0), Decimal(0))
    neg_r = sum((-t.r_multiple for t in trades if t.r_multiple < 0), Decimal(0))
    pf = (
        (pos_r / neg_r).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if neg_r > 0
        else (Decimal("99.99") if pos_r > 0 else Decimal(0))
    )

    pos_rg = sum((t.r_multiple_gross for t in trades if t.r_multiple_gross > 0), Decimal(0))
    neg_rg = sum((-t.r_multiple_gross for t in trades if t.r_multiple_gross < 0), Decimal(0))
    pfg = (
        (pos_rg / neg_rg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if neg_rg > 0
        else (Decimal("99.99") if pos_rg > 0 else Decimal(0))
    )

    equity_r = Decimal(0)
    peak_r = Decimal(0)
    max_dd = Decimal(0)
    for t in trades:
        equity_r += t.r_multiple
        if equity_r > peak_r:
            peak_r = equity_r
        dd = peak_r - equity_r
        if dd > max_dd:
            max_dd = dd

    avg_hold = (Decimal(sum(t.bars_held for t in trades)) / Decimal(n)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    net_pnl = sum((t.net_pnl for t in trades), Decimal(0))
    gross_pnl = sum((t.gross_pnl for t in trades), Decimal(0))

    return SetupMetrics(
        setup_code=code,
        trades=n,
        wins=wins,
        win_rate_pct=wr,
        expectancy_r=exp_r,
        expectancy_r_frictionless=exp_r_gross,
        profit_factor=pf,
        profit_factor_frictionless=pfg,
        max_dd_r=max_dd.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        avg_hold_bars=avg_hold,
        net_pnl=net_pnl,
        gross_pnl=gross_pnl,
    )


def bootstrap_expectancy_ci(
    r_values: list[Decimal],
    *,
    seed: int = 42,
    n_resamples: int = 1000,
) -> tuple[Decimal, Decimal]:
    """Fixed-seed percentile bootstrap 95% CI on mean trade expectancy (Decimal)."""
    if not r_values:
        return Decimal(0), Decimal(0)
    n = len(r_values)
    if n == 1:
        val = r_values[0].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        return val, val
    rng = random.Random(seed)
    means: list[Decimal] = []
    denom = Decimal(n)
    for _ in range(max(10, n_resamples)):
        sample_sum = Decimal(0)
        for _ in range(n):
            sample_sum += r_values[rng.randrange(n)]
        means.append(sample_sum / denom)
    means.sort()
    lo_idx = int(Decimal("0.025") * Decimal(len(means) - 1))
    hi_idx = int(Decimal("0.975") * Decimal(len(means) - 1))
    return (
        means[lo_idx].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
        means[hi_idx].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
    )


def daily_sharpe_and_dsr(
    trades: list[CompletedTrade],
    session_dates: list[date],
    *,
    num_trials: int = 1,
) -> tuple[Decimal, Decimal]:
    """Annualized daily R-return Sharpe and Bailey-Lopez-de-Prado Deflated Sharpe."""
    if not session_dates or len(trades) < 2:
        return Decimal(0), Decimal(0)

    by_day: dict[date, Decimal] = defaultdict(Decimal)
    for t in trades:
        by_day[to_ist(t.exit_time).date()] += t.r_multiple

    daily_r = [by_day.get(d, Decimal(0)) for d in session_dates]
    n_days = len(daily_r)
    if n_days < 2:
        return Decimal(0), Decimal(0)

    mean_d = sum(daily_r, Decimal(0)) / Decimal(n_days)
    var_d = sum(((x - mean_d) ** 2 for x in daily_r), Decimal(0)) / Decimal(n_days - 1)
    if var_d <= 0:
        return Decimal(0), Decimal(0)
    std_d = var_d.sqrt()
    ann = Decimal(252).sqrt()
    sharpe = (mean_d / std_d) * ann

    # Deflated Sharpe using exact mathematical normal quantile approximation
    if num_trials <= 1:
        return sharpe.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), Decimal("0.50")

    sr = float(sharpe / ann)
    gamma = 0.5772156649
    e_max_z = math.sqrt(max(0.0, 2.0 * math.log(num_trials)))
    term_g = math.sqrt(max(0.0, 2.0 * math.log(max(2, num_trials - 1))))
    sr_benchmark = max(0.0, (1.0 - gamma) * e_max_z + gamma * term_g) / math.sqrt(max(2, n_days))
    se_sr = 1.0 / math.sqrt(max(2, n_days - 1))
    z = (sr - sr_benchmark) / se_sr if se_sr > 0 else 0.0
    dsr_prob = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    return (
        sharpe.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        Decimal(f"{dsr_prob:.4f}"),
    )


def _group_sessions(bars: list[Bar]) -> list[tuple[date, list[Bar]]]:
    groups: dict[date, list[Bar]] = {}
    for b in bars:
        d = to_ist(b.ts).date()
        groups.setdefault(d, []).append(b)
    return sorted(groups.items(), key=lambda kv: kv[0])


def run_walk_forward_backtest(
    bars: list[Bar],
    config: EeClubV2Config | None = None,
    *,
    train_sessions: int = 120,
    test_sessions: int = 20,
    seed: int = 42,
    num_trials_for_dsr: int = 1,
    n_bootstrap: int = 500,
) -> BacktestReport:
    """Execute strict causal walk-forward evaluation across rolling test windows.

    Training sessions strictly seed ``M1/M2`` history prior to each test block;
    signals, trades, costs, and metrics are recorded solely on out-of-sample test bars.
    """
    cfg = config or EeClubV2Config()
    sessions = _group_sessions(bars)
    data_hash = hash_bars(bars)

    signal_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    oos_trades: list[CompletedTrade] = []
    oos_dates: list[date] = []
    halt_days_set: set[date] = set()
    window_count = 0

    if not sessions:
        return BacktestReport(
            seed=seed,
            data_hash=data_hash,
            trade_hash=hash_trades([]),
            train_sessions=train_sessions,
            test_sessions=test_sessions,
            window_count=0,
            total_bars=0,
            trades=(),
            per_setup={},
            per_year=(),
            signal_counts={},
            no_trade_reasons={},
            halt_days=0,
            overall_trades=0,
            win_rate_pct=Decimal(0),
            expectancy_r=Decimal(0),
            expectancy_r_frictionless=Decimal(0),
            profit_factor=Decimal(0),
            profit_factor_frictionless=Decimal(0),
            max_dd_r=Decimal(0),
            bootstrap_ci_low_r=Decimal(0),
            bootstrap_ci_high_r=Decimal(0),
            sharpe_annualized=Decimal(0),
            deflated_sharpe=Decimal(0),
        )

    eff_train = min(train_sessions, max(1, len(sessions) - 1)) if len(sessions) > 1 else 0
    step_test = max(1, test_sessions)
    cursor = eff_train

    while cursor < len(sessions):
        window_count += 1
        train_start = max(0, cursor - eff_train)
        test_end = min(len(sessions), cursor + step_test)

        # Fresh engine seeded causally ONLY on prior training window [train_start..cursor)
        win_cfg = replace(cfg, max_history_sessions=max(1, eff_train))
        engine = EeClubV2Engine(win_cfg)

        for idx in range(train_start, cursor):
            _d, sess_bars = sessions[idx]
            for b in sess_bars:
                engine._ctx_engine.update(b)  # causal M1 history seeding only
            engine._pos = None

        trades_before = len(engine.trades)
        events_before = len(engine.events)

        for idx in range(cursor, test_end):
            d, sess_bars = sessions[idx]
            oos_dates.append(d)
            for b in sess_bars:
                engine.step(b)
            # Unclosed intra-test positions close cleanly at 15:15 square-off

        for ev in engine.events[events_before:]:
            signal_counts[ev.signal] += 1
            if ev.signal == "NO_TRADE":
                for rc in ev.reason_codes:
                    reason_counts[rc] += 1
            elif ev.signal == "HALT":
                halt_days_set.add(to_ist(ev.bar_time).date())

        oos_trades.extend(engine.trades[trades_before:])
        cursor = test_end

    per_setup: dict[str, SetupMetrics] = {}
    for code in ("S1", "S2", "S3", "S4", "S5"):
        code_trades = [t for t in oos_trades if t.setup_code == code]
        per_setup[code] = _compute_setup_metrics(code, code_trades)

    by_year: dict[int, list[CompletedTrade]] = defaultdict(list)
    for t in oos_trades:
        by_year[to_ist(t.entry_time).date().year].append(t)
    yearly_rows: list[YearlyMetrics] = []
    for yr in sorted(by_year):
        ym = _compute_setup_metrics("ALL", by_year[yr])
        yearly_rows.append(
            YearlyMetrics(
                year=yr,
                trades=ym.trades,
                win_rate_pct=ym.win_rate_pct,
                expectancy_r=ym.expectancy_r,
                net_pnl=ym.net_pnl,
            )
        )

    agg = _compute_setup_metrics("ALL", oos_trades)
    ci_lo, ci_hi = bootstrap_expectancy_ci(
        [t.r_multiple for t in oos_trades],
        seed=seed,
        n_resamples=n_bootstrap,
    )
    sharpe, dsr = daily_sharpe_and_dsr(
        oos_trades,
        oos_dates,
        num_trials=num_trials_for_dsr,
    )

    return BacktestReport(
        seed=seed,
        data_hash=data_hash,
        trade_hash=hash_trades(oos_trades),
        train_sessions=eff_train,
        test_sessions=step_test,
        window_count=window_count,
        total_bars=len(bars),
        trades=tuple(oos_trades),
        per_setup=per_setup,
        per_year=tuple(yearly_rows),
        signal_counts=dict(signal_counts),
        no_trade_reasons=dict(reason_counts),
        halt_days=len(halt_days_set),
        overall_trades=agg.trades,
        win_rate_pct=agg.win_rate_pct,
        expectancy_r=agg.expectancy_r,
        expectancy_r_frictionless=agg.expectancy_r_frictionless,
        profit_factor=agg.profit_factor,
        profit_factor_frictionless=agg.profit_factor_frictionless,
        max_dd_r=agg.max_dd_r,
        bootstrap_ci_low_r=ci_lo,
        bootstrap_ci_high_r=ci_hi,
        sharpe_annualized=sharpe,
        deflated_sharpe=dsr,
    )


def run_sensitivity_grid(
    bars: list[Bar],
    base_config: EeClubV2Config | None = None,
    *,
    train_sessions: int = 120,
    test_sessions: int = 20,
    seed: int = 42,
    variants: tuple[str, ...] = ("A", "B", "C", "D", "E"),
    percentiles: tuple[Decimal, ...] = (
        Decimal(60),
        Decimal(70),
        Decimal(80),
        Decimal(90),
    ),
    alphas: tuple[Decimal, ...] = (Decimal("0.02"), Decimal("0.04"), Decimal("0.06")),
    vol_mults: tuple[Decimal, ...] = (Decimal("1.0"), Decimal("1.5"), Decimal("2.0")),
    include_setup_ablation: bool = True,
) -> list[SensitivityCell]:
    """Run full Section 13 grid without cherry-picking plus leave-one-out setup ablation."""
    base = base_config or EeClubV2Config()
    cells: list[SensitivityCell] = []
    total_trials = len(variants) * len(percentiles) * len(alphas) * len(vol_mults) + (
        4 if include_setup_ablation else 0
    )

    for var in variants:
        for pct in percentiles:
            for alpha in alphas:
                for vm in vol_mults:
                    cfg = replace(
                        base,
                        blue_line_variant=var,
                        up_percentile=pct,
                        down_percentile=pct,
                        band_alpha=alpha,
                        vol_mult=vm,
                    )
                    rep = run_walk_forward_backtest(
                        bars,
                        cfg,
                        train_sessions=train_sessions,
                        test_sessions=test_sessions,
                        seed=seed,
                        num_trials_for_dsr=total_trials,
                        n_bootstrap=100,
                    )
                    cells.append(
                        SensitivityCell(
                            blue_line_variant=var,
                            percentile=pct,
                            band_alpha=alpha,
                            vol_mult=vm,
                            disabled_setup=None,
                            trades=rep.overall_trades,
                            win_rate_pct=rep.win_rate_pct,
                            expectancy_r=rep.expectancy_r,
                            expectancy_r_frictionless=rep.expectancy_r_frictionless,
                            profit_factor=rep.profit_factor,
                            max_dd_r=rep.max_dd_r,
                            sharpe_annualized=rep.sharpe_annualized,
                            trade_hash=rep.trade_hash,
                        )
                    )

    if include_setup_ablation:
        for dropped in ("S1", "S2", "S3", "S4"):
            kept = frozenset(s for s in base.enabled_setups if s != dropped)
            cfg = replace(base, enabled_setups=kept)
            rep = run_walk_forward_backtest(
                bars,
                cfg,
                train_sessions=train_sessions,
                test_sessions=test_sessions,
                seed=seed,
                num_trials_for_dsr=total_trials,
                n_bootstrap=100,
            )
            cells.append(
                SensitivityCell(
                    blue_line_variant=base.blue_line_variant,
                    percentile=base.up_percentile,
                    band_alpha=base.band_alpha,
                    vol_mult=base.vol_mult,
                    disabled_setup=dropped,
                    trades=rep.overall_trades,
                    win_rate_pct=rep.win_rate_pct,
                    expectancy_r=rep.expectancy_r,
                    expectancy_r_frictionless=rep.expectancy_r_frictionless,
                    profit_factor=rep.profit_factor,
                    max_dd_r=rep.max_dd_r,
                    sharpe_annualized=rep.sharpe_annualized,
                    trade_hash=rep.trade_hash,
                )
            )

    return cells


def format_report_markdown(
    report: BacktestReport,
    grid: list[SensitivityCell] | None = None,
) -> str:
    """Format full Section 13 & Section 15 Markdown report with benchmark comparison."""
    ci_str = f"[{report.bootstrap_ci_low_r}R, {report.bootstrap_ci_high_r}R]"
    lines = [
        "# EE-Club-v2.0 Walk-Forward Backtest Report",
        "",
        f"- **Seed**: `{report.seed}`",
        f"- **Data Snapshot SHA-256**: `{report.data_hash}`",
        f"- **Trade List SHA-256**: `{report.trade_hash}`",
        (
            f"- **Walk-Forward**: `{report.train_sessions}` train / `{report.test_sessions}` "
            f"test sessions (`{report.window_count}` windows, `{report.total_bars}` bars)"
        ),
        (
            f"- **Overall**: Trades `{report.overall_trades}`, WR `{report.win_rate_pct}%`, "
            f"Net Expectancy `{report.expectancy_r}R` (95% CI `{ci_str}`), "
            f"Frictionless `{report.expectancy_r_frictionless}R`, PF `{report.profit_factor}`, "
            f"Max DD `{report.max_dd_r}R`, Sharpe `{report.sharpe_annualized}`, "
            f"DSR `{report.deflated_sharpe}`"
        ),
        "",
        "## Benchmark Comparison",
        (
            "Published decoder reference benchmark: ~`+0.03R`, ~`36%` WR, ~`-71%` DD. "
            f"Measured here: `{report.expectancy_r}R`, `{report.win_rate_pct}%` WR, "
            f"`{report.max_dd_r}R` Max DD "
            "(status: "
            + (
                "consistent with low-expectancy / noise-limited baseline"
                if report.expectancy_r <= Decimal("0.10")
                else "diverges above reference benchmark — inspect DSR and regime costs"
            )
            + ")."
        ),
        "",
        "## Per-Setup Performance (Net + Frictionless)",
        "| Setup | Trades | WR% | Exp (R) | Frictionless (R) | PF | Max DD (R) | Avg Hold |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for code in ("S1", "S2", "S3", "S4", "S5"):
        m = report.per_setup[code]
        lines.append(
            f"| {m.setup_code} | {m.trades} | {m.win_rate_pct}% | {m.expectancy_r}R | "
            f"{m.expectancy_r_frictionless}R | {m.profit_factor} | "
            f"{m.max_dd_r}R | {m.avg_hold_bars} |"
        )

    lines.extend(
        [
            "",
            "## Signal & Rejection Histogram",
            f"- Counts: `{report.signal_counts}`",
            f"- NO_TRADE reasons: `{report.no_trade_reasons}`",
            f"- HALT days: `{report.halt_days}`",
        ]
    )

    if report.per_year:
        lines.extend(
            [
                "",
                "## Per-Year Breakdown",
                "| Year | Trades | WR% | Expectancy (R) | Net PnL |",
                "| ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for y in report.per_year:
            lines.append(
                f"| {y.year} | {y.trades} | {y.win_rate_pct}% | {y.expectancy_r}R | {y.net_pnl} |"
            )

    if grid:
        lines.extend(
            [
                "",
                "## Sensitivity Grid (All Cells)",
                (
                    "| BL | Pct | Alpha | VolMult | Drop | Trades | WR% | "
                    "Exp (R) | Frictionless (R) | PF | Max DD (R) |"
                ),
                "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for c in grid:
            lines.append(
                f"| {c.blue_line_variant} | {c.percentile} | {c.band_alpha} | "
                f"{c.vol_mult} | {c.disabled_setup or '-'} | {c.trades} | "
                f"{c.win_rate_pct}% | {c.expectancy_r}R | {c.expectancy_r_frictionless}R | "
                f"{c.profit_factor} | {c.max_dd_r}R |"
            )

    return "\n".join(lines) + "\n"


def _default_cost_config() -> CostConfig:
    return CostConfig()


def _default_risk_config() -> RiskConfig:
    return RiskConfig()

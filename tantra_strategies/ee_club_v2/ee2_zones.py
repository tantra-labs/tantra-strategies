"""M2 Zone Engine: Causal per-minute N=120 non-overlapping S1/S2 & R1/R2 bands, strikes, PD OHLC."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from tantra_strategies.ee_club_v2.ee2_context import (
    CompletedSessionHistory,
    PreviousDayOhlc,
    SessionContextSnapshot,
)

VALID_BAND_WIDTH_MODES: frozenset[str] = frozenset({"atr_1m", "pct_envelope", "fixed_points"})


def decimal_percentile(values: list[Decimal], pct: Decimal) -> Decimal:
    """Exact Decimal linear-interpolation percentile on sorted non-empty values."""
    if not values:
        return Decimal(0)
    ordered = sorted(values)
    n = len(ordered)
    if n == 1 or pct <= 0:
        return ordered[0]
    if pct >= 100:
        return ordered[-1]
    pos = (pct / Decimal(100)) * Decimal(n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - Decimal(lo)
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


@dataclass(frozen=True, slots=True)
class ZoneBand:
    """Single clearly demarcated non-overlapping zone ribbon."""

    label: str  # "S1" | "S2" | "R1" | "R2"
    mid: Decimal
    bottom: Decimal
    top: Decimal


@dataclass(frozen=True, slots=True)
class ZoneSnapshot:
    """Non-overlapping R1/R2 (orange) & S1/S2 (green) zones + supporting levels at bar m."""

    ready: bool
    open_anchor: Decimal
    p_up: Decimal
    p_down: Decimal
    p_up_1: Decimal
    p_down_1: Decimal
    upper_mid: Decimal
    lower_mid: Decimal
    half_width: Decimal
    ub: Decimal
    ut: Decimal
    lb: Decimal
    lt: Decimal
    r1: ZoneBand
    r2: ZoneBand
    s1: ZoneBand
    s2: ZoneBand
    strike_levels: tuple[Decimal, ...]
    prev_day: PreviousDayOhlc | None


def compute_strike_levels(
    open_anchor: Decimal,
    step: Decimal = Decimal(50),
    steps_each_side: int = 10,
) -> tuple[Decimal, ...]:
    """Generate round(O, 50) +/- n*50 (covering +/- n*100) sorted ascending."""
    if step <= 0:
        return ()
    base = (open_anchor / step).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * step
    return tuple(base + Decimal(i) * step for i in range(-steps_each_side, steps_each_side + 1))


def compute_zones(
    ctx: SessionContextSnapshot,
    history: tuple[CompletedSessionHistory, ...],
    *,
    up_inner_percentile: Decimal = Decimal(60),
    down_inner_percentile: Decimal = Decimal(60),
    up_percentile: Decimal = Decimal(80),
    down_percentile: Decimal = Decimal(80),
    band_alpha: Decimal = Decimal("0.04"),
    band_width_mode: str = "atr_1m",
    atr_band_mult: Decimal = Decimal("0.35"),
    fixed_band_points: Decimal = Decimal("5"),
    min_history_sessions: int = 1,
    strike_step: Decimal = Decimal(50),
) -> ZoneSnapshot:
    """Build causal non-overlapping S2 < S1 < O < R1 < R2 zones using strictly sessions < d."""
    if band_width_mode not in VALID_BAND_WIDTH_MODES:
        raise ValueError(f"band_width_mode must be one of {sorted(VALID_BAND_WIDTH_MODES)}")
    prior = [s for s in history if s.session_date < ctx.session_date]
    strikes = compute_strike_levels(ctx.open_anchor, step=strike_step)

    o = ctx.open_anchor
    if len(prior) < max(1, min_history_sessions):
        empty_r1 = ZoneBand("R1", o, o, o)
        empty_r2 = ZoneBand("R2", o, o, o)
        empty_s1 = ZoneBand("S1", o, o, o)
        empty_s2 = ZoneBand("S2", o, o, o)
        return ZoneSnapshot(
            ready=False,
            open_anchor=o,
            p_up=Decimal(0),
            p_down=Decimal(0),
            p_up_1=Decimal(0),
            p_down_1=Decimal(0),
            upper_mid=o,
            lower_mid=o,
            half_width=Decimal(0),
            ub=o,
            ut=o,
            lb=o,
            lt=o,
            r1=empty_r1,
            r2=empty_r2,
            s1=empty_s1,
            s2=empty_s2,
            strike_levels=strikes,
            prev_day=ctx.prev_day,
        )

    idx = max(0, ctx.m - 1)
    up_exps: list[Decimal] = []
    down_exps: list[Decimal] = []
    for sess in prior:
        if not sess.cum_highs or not sess.cum_lows:
            continue
        use_idx = min(idx, len(sess.cum_highs) - 1)
        up_val = max(Decimal(0), sess.cum_highs[use_idx] - sess.open_anchor)
        down_val = max(Decimal(0), sess.open_anchor - sess.cum_lows[use_idx])
        up_exps.append(up_val)
        down_exps.append(down_val)

    p_up_1 = decimal_percentile(up_exps, up_inner_percentile)
    p_down_1 = decimal_percentile(down_exps, down_inner_percentile)
    p_up_2 = decimal_percentile(up_exps, up_percentile)
    p_down_2 = decimal_percentile(down_exps, down_percentile)

    regime_mul = Decimal("1.25") if ctx.regime == "LOW" else Decimal(1)
    if band_width_mode == "atr_1m":
        half_width = max(Decimal("0.05"), atr_band_mult * ctx.atr20 * regime_mul)
    elif band_width_mode == "fixed_points":
        half_width = max(Decimal("0.05"), (fixed_band_points / Decimal(2)) * regime_mul)
    else:
        alpha_eff = band_alpha * regime_mul
        half_width = max(Decimal("0.05"), (alpha_eff * (p_up_2 + p_down_2)) / Decimal(2))

    # Keep R1 > O and S1 < O even in very early minutes
    min_exp = min(p_up_1, p_down_1, p_up_2, p_down_2)
    if min_exp > 0:
        half_width = min(half_width, max(Decimal("0.05"), min_exp * Decimal("0.45")))

    # Enforce strict non-overlap: S2 < S1 < O < R1 < R2
    min_gap = max(Decimal("0.05"), half_width * Decimal("0.25"))
    r1_mid = max(o + p_up_1, o + half_width + min_gap)
    r2_mid = max(o + p_up_2, r1_mid + Decimal(2) * half_width + min_gap)
    s1_mid = min(o - p_down_1, o - half_width - min_gap)
    s2_mid = min(o - p_down_2, s1_mid - Decimal(2) * half_width - min_gap)

    r1 = ZoneBand("R1", r1_mid, r1_mid - half_width, r1_mid + half_width)
    r2 = ZoneBand("R2", r2_mid, r2_mid - half_width, r2_mid + half_width)
    s1 = ZoneBand("S1", s1_mid, s1_mid - half_width, s1_mid + half_width)
    s2 = ZoneBand("S2", s2_mid, s2_mid - half_width, s2_mid + half_width)

    return ZoneSnapshot(
        ready=True,
        open_anchor=o,
        p_up=p_up_2,
        p_down=p_down_2,
        p_up_1=p_up_1,
        p_down_1=p_down_1,
        upper_mid=r1.mid,
        lower_mid=s1.mid,
        half_width=half_width,
        ub=r1.bottom,
        ut=r1.top,
        lb=s1.bottom,
        lt=s1.top,
        r1=r1,
        r2=r2,
        s1=s1,
        s2=s2,
        strike_levels=strikes,
        prev_day=ctx.prev_day,
    )

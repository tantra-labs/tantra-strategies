"""M4 Validation Engine: 4 candle structures (doji, pinbar, engulfing, sash), volume & momentum."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from tantra_strategies.sdk.bar import Bar

VALID_VALIDATION_MODES: frozenset[str] = frozenset(
    {"doji", "pinbar", "engulfing", "bull_sash", "wick", "body", "any"}
)


@dataclass(frozen=True, slots=True)
class ValidationResult:
    """Detailed M4 validation result for one direction on a confirmed bar."""

    passed: bool
    v_candle: bool
    v_volume: bool
    v_momentum: bool
    matched_rules: tuple[str, ...]


def is_doji(
    bar: Bar,
    side: str,
    *,
    max_body_ratio: Decimal = Decimal("0.25"),
) -> bool:
    """Rejection / indecision doji at a zone (tiny body + directional wick balance)."""
    rng = bar.high - bar.low
    if rng <= 0:
        return False
    body = abs(bar.close - bar.open)
    if body > max_body_ratio * rng:
        return False
    lower_wick = min(bar.open, bar.close) - bar.low
    upper_wick = bar.high - max(bar.open, bar.close)
    if side == "LONG":
        return lower_wick >= upper_wick
    return upper_wick >= lower_wick


def is_pinbar(
    bar: Bar,
    side: str,
    *,
    min_wick_ratio: Decimal = Decimal("0.5"),
    min_close_frac: Decimal = Decimal("0.6"),
) -> bool:
    """Pin bar / wick rejection: wick_in_dir / range >= 0.5 AND close in favorable 40%."""
    rng = bar.high - bar.low
    if rng <= 0:
        return False
    if side == "LONG":
        lower_wick = min(bar.open, bar.close) - bar.low
        return (lower_wick >= min_wick_ratio * rng) and (
            (bar.close - bar.low) >= min_close_frac * rng
        )
    upper_wick = bar.high - max(bar.open, bar.close)
    return (upper_wick >= min_wick_ratio * rng) and ((bar.high - bar.close) >= min_close_frac * rng)


def is_wick_rejection(
    bar: Bar,
    side: str,
    *,
    min_wick_ratio: Decimal = Decimal("0.5"),
    min_close_frac: Decimal = Decimal("0.6"),
) -> bool:
    """Backward-compatible alias for :func:`is_pinbar`."""
    return is_pinbar(bar, side, min_wick_ratio=min_wick_ratio, min_close_frac=min_close_frac)


def is_engulfing(bar: Bar, prev_bar: Bar | None, side: str) -> bool:
    """Engulfing: directional body > prev body AND close beyond prev extreme."""
    if prev_bar is None:
        return False
    body = abs(bar.close - bar.open)
    prev_body = abs(prev_bar.close - prev_bar.open)
    if body <= prev_body:
        return False
    if side == "LONG":
        return bar.close > bar.open and bar.close > prev_bar.high
    return bar.close < bar.open and bar.close < prev_bar.low


def is_sash(
    bar: Bar,
    side: str,
    *,
    min_body_ratio: Decimal = Decimal("0.6"),
) -> bool:
    """Bull/Bear Sash: strong directional body (body/range >= 0.6) closing firmly."""
    rng = bar.high - bar.low
    if rng <= 0:
        return False
    body = abs(bar.close - bar.open)
    if side == "LONG":
        return bar.close > bar.open and body >= min_body_ratio * rng
    return bar.close < bar.open and body >= min_body_ratio * rng


def is_body_dominant(
    bar: Bar,
    side: str,
    *,
    min_body_ratio: Decimal = Decimal("0.6"),
) -> bool:
    """Backward-compatible alias for :func:`is_sash`."""
    return is_sash(bar, side, min_body_ratio=min_body_ratio)


def validate_entry_bar(
    bar: Bar,
    prev_bar: Bar | None,
    side: str,
    sma_vol20: Decimal,
    *,
    mode: str = "any",
    vol_mult: Decimal = Decimal("1.5"),
    min_wick_ratio: Decimal = Decimal("0.5"),
    min_body_ratio: Decimal = Decimal("0.6"),
    max_doji_body_ratio: Decimal = Decimal("0.25"),
) -> ValidationResult:
    """Evaluate V = V_candle AND V_volume AND V_momentum on a confirmed bar."""
    if mode not in VALID_VALIDATION_MODES:
        raise ValueError(f"validation_mode must be one of {sorted(VALID_VALIDATION_MODES)}")

    matched: list[str] = []
    if is_doji(bar, side, max_body_ratio=max_doji_body_ratio):
        matched.append("doji")
    if is_pinbar(bar, side, min_wick_ratio=min_wick_ratio):
        matched.append("pinbar")
    if is_engulfing(bar, prev_bar, side):
        matched.append("engulfing")
    if is_sash(bar, side, min_body_ratio=min_body_ratio):
        matched.append("bull_sash")

    mode_key = "pinbar" if mode == "wick" else ("bull_sash" if mode == "body" else mode)
    v_candle = len(matched) > 0 if mode_key == "any" else mode_key in matched

    v_volume = sma_vol20 > 0 and Decimal(bar.volume) > (vol_mult * sma_vol20)
    if prev_bar is None:
        v_momentum = False
    elif side == "LONG":
        v_momentum = bar.close > prev_bar.close
    else:
        v_momentum = bar.close < prev_bar.close

    passed = v_candle and v_volume and v_momentum
    return ValidationResult(
        passed=passed,
        v_candle=v_candle,
        v_volume=v_volume,
        v_momentum=v_momentum,
        matched_rules=tuple(matched),
    )

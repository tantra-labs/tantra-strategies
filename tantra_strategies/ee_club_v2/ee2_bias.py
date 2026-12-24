"""M5 Bias Dashboard: 3-state BULL / BEAR / NEUT classification and confidence score."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from tantra_strategies.ee_club_v2.ee2_context import SessionContextSnapshot
from tantra_strategies.ee_club_v2.ee2_midline import MidlineSnapshot
from tantra_strategies.sdk.bar import Bar


@dataclass(frozen=True, slots=True)
class BiasSnapshot:
    """M5 bias classification used as directional filter (never a standalone entry trigger)."""

    bias: str  # "BULL" | "BEAR" | "NEUT"
    score: int
    confidence: int  # 0..100


def compute_bias(
    bar: Bar,
    ctx: SessionContextSnapshot,
    midline: MidlineSnapshot,
) -> BiasSnapshot:
    """Evaluate exact Section 6 bias score and confidence from confirmed bar close."""
    score = 0
    score += 2 if bar.close > midline.bl else -2
    score += 1 if midline.bl_slope > 0 else -1
    score += 1 if bar.close > ctx.open_anchor else -1

    if ctx.prev_day is not None and (bar.close > ctx.prev_day.high or bar.close < ctx.prev_day.low):
        score += 1

    if ctx.m < 180 and ctx.adx14 > Decimal(20):
        score += 1

    if score >= 3:
        bias = "BULL"
    elif score <= -3:
        bias = "BEAR"
    else:
        bias = "NEUT"

    confidence = min(100, abs(score) * 12)
    return BiasSnapshot(bias=bias, score=score, confidence=confidence)

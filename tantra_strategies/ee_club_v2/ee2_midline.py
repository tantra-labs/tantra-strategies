"""M3 Blue Line Engine ('Magical Number'): 5 causal variants (A-E), selectable."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from tantra_strategies.ee_club_v2.ee2_context import SessionContextSnapshot
from tantra_strategies.ee_club_v2.ee2_zones import ZoneSnapshot
from tantra_strategies.sdk.bar import Bar

VALID_BLUE_LINE_VARIANTS: frozenset[str] = frozenset({"A", "B", "C", "D", "E"})


@dataclass(frozen=True, slots=True)
class MidlineSnapshot:
    """Blue Line output across all 5 variants plus derived distance & slope metrics."""

    selected_variant: str
    bl: Decimal
    variants: dict[str, Decimal]
    dist_bl_atr: Decimal
    above_bl: bool
    bl_slope: Decimal


@dataclass
class BlueLineEngine:
    """Causal Blue Line tracker resetting at each IST session open (09:15)."""

    variant: str = "A"
    variant_d_weight: Decimal = Decimal("0.3")
    zone_reference: str = "midpoints"  # "midpoints" | "edges" (Ambiguity A2)

    _cur_date: date | None = field(init=False, default=None)
    _pv_sum: Decimal = field(init=False, default=Decimal(0))
    _v_sum: Decimal = field(init=False, default=Decimal(0))
    _tp_samples: list[tuple[Decimal, Decimal]] = field(init=False, default_factory=list)
    _bl_history: deque[Decimal] = field(init=False)

    def __post_init__(self) -> None:
        if self.variant not in VALID_BLUE_LINE_VARIANTS:
            raise ValueError(f"variant must be one of {sorted(VALID_BLUE_LINE_VARIANTS)}")
        self._bl_history = deque(maxlen=6)

    def _weighted_median(self) -> Decimal:
        if not self._tp_samples:
            return Decimal(0)
        ordered = sorted(self._tp_samples, key=lambda pair: pair[0])
        if self._v_sum <= 0:
            mid = len(ordered) // 2
            return ordered[mid][0]
        half_vol = self._v_sum / Decimal(2)
        cum = Decimal(0)
        for price, vol in ordered:
            cum += vol
            if cum >= half_vol:
                return price
        return ordered[-1][0]

    def update(
        self,
        bar: Bar,
        ctx: SessionContextSnapshot,
        zones: ZoneSnapshot,
    ) -> MidlineSnapshot:
        """Compute all 5 causal BL variants and return selected BL & derived metrics."""
        if self._cur_date != ctx.session_date:
            self._cur_date = ctx.session_date
            self._pv_sum = Decimal(0)
            self._v_sum = Decimal(0)
            self._tp_samples = []
            self._bl_history.clear()

        tp = (bar.high + bar.low + bar.close) / Decimal(3)
        vol = Decimal(max(0, bar.volume))
        self._pv_sum += tp * vol
        self._v_sum += vol
        self._tp_samples.append((tp, vol))

        # Variant A: session VWAP (NaN/zero-volume guarded)
        if self._v_sum > 0:
            var_a = self._pv_sum / self._v_sum
        else:
            var_a = sum((p for p, _ in self._tp_samples), Decimal(0)) / Decimal(
                len(self._tp_samples)
            )

        # Variant B: zone midpoint envelope (supports Ambiguity A2: midpoints vs edges)
        if not zones.ready:
            var_b = ctx.open_anchor
        elif self.zone_reference == "edges":
            var_b = (zones.ub + zones.lt) / Decimal(2)
        else:
            var_b = (zones.upper_mid + zones.lower_mid) / Decimal(2)

        # Variant C: realized session range midpoint (Hm + Lm) / 2
        var_c = (ctx.session_high + ctx.session_low) / Decimal(2)

        # Variant D: weighted blend w * O + (1 - w) * VWAP
        w = self.variant_d_weight
        var_d = w * ctx.open_anchor + (Decimal(1) - w) * var_a

        # Variant E: session volume-weighted median price
        var_e = self._weighted_median()

        variants = {"A": var_a, "B": var_b, "C": var_c, "D": var_d, "E": var_e}
        bl = variants[self.variant]

        if len(self._bl_history) >= 5:
            bl_5_ago = self._bl_history[0]
            bl_slope = bl - bl_5_ago
        else:
            bl_slope = Decimal(0)
        self._bl_history.append(bl)

        dist_bl_atr = (bar.close - bl) / ctx.atr20 if ctx.atr20 > 0 else Decimal(0)
        return MidlineSnapshot(
            selected_variant=self.variant,
            bl=bl,
            variants=variants,
            dist_bl_atr=dist_bl_atr,
            above_bl=(bar.close > bl),
            bl_slope=bl_slope,
        )

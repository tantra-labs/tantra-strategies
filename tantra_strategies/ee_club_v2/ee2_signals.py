"""M6 Signal Engine: Setups S1-S5, filters F1-F9 (+ optional F10), precedence & FSM."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from tantra_strategies.ee_club_v2.ee2_alerts import DashboardRow, SignalOutput, make_signal_id
from tantra_strategies.ee_club_v2.ee2_bias import BiasSnapshot, compute_bias
from tantra_strategies.ee_club_v2.ee2_context import SessionContextEngine, SessionContextSnapshot
from tantra_strategies.ee_club_v2.ee2_midline import BlueLineEngine, MidlineSnapshot
from tantra_strategies.ee_club_v2.ee2_risk import (
    CostConfig,
    RiskConfig,
    allocate_partial_quantities,
    compute_order_cost,
    size_trade,
)
from tantra_strategies.ee_club_v2.ee2_validate import ValidationResult, validate_entry_bar
from tantra_strategies.ee_club_v2.ee2_zones import ZoneSnapshot, compute_zones
from tantra_strategies.sdk.bar import Bar


@dataclass(frozen=True, slots=True)
class EeClubV2Config:
    """Complete selectable configuration across M1..M8 (single parameterized engine)."""

    symbol: str = "NIFTY"
    blue_line_variant: str = "A"  # A | B | C | D | E
    variant_d_weight: Decimal = Decimal("0.3")
    zone_reference: str = "midpoints"  # midpoints | edges
    validation_mode: str = "any"  # doji | pinbar | engulfing | bull_sash | wick | body | any
    zone_stop_mode: str = "zone_edge"  # zone_edge | zone_atr_buffer
    vol_mult: Decimal = Decimal("1.5")
    up_inner_percentile: Decimal = Decimal(60)
    down_inner_percentile: Decimal = Decimal(60)
    up_percentile: Decimal = Decimal(80)
    down_percentile: Decimal = Decimal(80)
    band_width_mode: str = "atr_1m"  # atr_1m | pct_envelope | fixed_points
    atr_band_mult: Decimal = Decimal("0.35")
    fixed_band_points: Decimal = Decimal("5")
    band_alpha: Decimal = Decimal("0.04")
    max_history_sessions: int = 120
    min_history_sessions: int = 1
    strike_step: Decimal = Decimal(50)
    enabled_setups: frozenset[str] = frozenset({"S1", "S2", "S3", "S4"})
    enable_s5: bool = False
    skip_expiry: bool = False
    expiry_dates: frozenset[date] = field(default_factory=frozenset)
    force_expiry: bool = False
    first_candle_zone_bias: bool = False  # F10: Support->Long, Resistance->Short, None->No-Trade
    max_stagnant_bars: int = 30
    stagnation_min_r: Decimal = Decimal("0.3")
    risk: RiskConfig = field(default_factory=RiskConfig)
    costs: CostConfig = field(default_factory=CostConfig)


@dataclass(frozen=True, slots=True)
class SetupCandidate:
    """Structural candidate before M4 validation & F1..F9 gate checks."""

    setup_code: str
    side: str  # "LONG" | "SHORT"
    raw_stop: Decimal
    t1: Decimal
    t2: Decimal
    t3: Decimal
    zone_label: str
    validation: ValidationResult


@dataclass(frozen=True, slots=True)
class CompletedTrade:
    """Closed trade record with realized net/gross PnL, R-multiple, and setup attribution."""

    setup_code: str
    side: str
    entry_time: datetime
    exit_time: datetime
    entry_price: Decimal
    exit_price: Decimal
    qty: int
    initial_stop: Decimal
    one_r: Decimal
    gross_pnl: Decimal
    total_costs: Decimal
    net_pnl: Decimal
    r_multiple: Decimal
    r_multiple_gross: Decimal
    exit_reason: str
    bars_held: int


@dataclass
class _OpenPosition:
    """Active state-machine position (FLAT | PENDING_OPEN | OPEN | OPEN_PARTIAL | OPEN_TRAIL)."""

    state: str  # PENDING_OPEN | OPEN | OPEN_PARTIAL | OPEN_TRAIL
    setup_code: str
    side: str
    signal_time: datetime
    entry_time: datetime | None
    planned_entry: Decimal
    entry_price: Decimal
    raw_stop: Decimal
    stop: Decimal
    initial_stop: Decimal
    one_r: Decimal
    t1: Decimal
    t2: Decimal
    t3: Decimal
    qty: int
    remaining_qty: int
    q_t1: int
    q_t2: int
    bars_held: int = 0
    realized_gross: Decimal = Decimal(0)
    total_costs: Decimal = Decimal(0)
    weighted_exit_sum: Decimal = Decimal(0)


@dataclass
class EeClubV2Engine:
    """State-machine engine executing M1-M8 on each confirmed 1-minute bar."""

    config: EeClubV2Config = field(default_factory=EeClubV2Config)

    _ctx_engine: SessionContextEngine = field(init=False)
    _bl_engine: BlueLineEngine = field(init=False)
    _equity: Decimal = field(init=False)
    _day_start_equity: Decimal = field(init=False)
    _cur_date: date | None = field(init=False, default=None)
    _trades_today: int = field(init=False, default=0)
    _losses_today: int = field(init=False, default=0)
    _halted_today: bool = field(init=False, default=False)
    _halt_emitted_today: bool = field(init=False, default=False)
    _first_candle_bias_today: str | None = field(init=False, default=None)

    _consumed_zones: set[str] = field(init=False, default_factory=set)
    _prev_bl: Decimal | None = field(init=False, default=None)

    _pos: _OpenPosition | None = field(init=False, default=None)
    _trades: list[CompletedTrade] = field(init=False, default_factory=list)
    _events: list[SignalOutput] = field(init=False, default_factory=list)
    _last_dashboard: DashboardRow | None = field(init=False, default=None)
    _halt_days: set[date] = field(init=False, default_factory=set)

    def __post_init__(self) -> None:
        self._ctx_engine = SessionContextEngine(
            max_history_sessions=self.config.max_history_sessions,
            expiry_dates=self.config.expiry_dates,
            force_expiry=self.config.force_expiry,
        )
        self._bl_engine = BlueLineEngine(
            variant=self.config.blue_line_variant,
            variant_d_weight=self.config.variant_d_weight,
            zone_reference=self.config.zone_reference,
        )
        self._equity = self.config.risk.initial_equity
        self._day_start_equity = self.config.risk.initial_equity

    @property
    def trades(self) -> tuple[CompletedTrade, ...]:
        return tuple(self._trades)

    @property
    def events(self) -> tuple[SignalOutput, ...]:
        return tuple(self._events)

    @property
    def halt_days_count(self) -> int:
        return len(self._halt_days)

    @property
    def position_state(self) -> str:
        return "FLAT" if self._pos is None else self._pos.state

    @property
    def current_stop(self) -> Decimal | None:
        return None if self._pos is None else self._pos.stop

    @property
    def last_dashboard(self) -> DashboardRow | None:
        return self._last_dashboard

    def daily_pnl_pct(self) -> Decimal:
        if self._day_start_equity <= 0:
            return Decimal(0)
        return (self._equity - self._day_start_equity) / self._day_start_equity

    def _on_new_session(self, session_date: date) -> None:
        self._cur_date = session_date
        self._day_start_equity = self._equity
        self._trades_today = 0
        self._losses_today = 0
        self._halted_today = False
        self._halt_emitted_today = False
        self._first_candle_bias_today = None
        self._consumed_zones.clear()
        self._prev_bl = None

    def _classify_first_candle_zone(self, anchor: Bar, zones: ZoneSnapshot) -> str:
        """Classify session open bias when anchor overlaps Support (S1/S2) or Resistance (R1/R2)."""
        if not zones.ready:
            return "NONE"
        in_lower = any(
            anchor.low <= b.top and anchor.high >= b.bottom for b in (zones.s1, zones.s2)
        )
        in_upper = any(
            anchor.high >= b.bottom and anchor.low <= b.top for b in (zones.r1, zones.r2)
        )
        if in_lower and not in_upper:
            return "LONG_ONLY"
        if in_upper and not in_lower:
            return "SHORT_ONLY"
        if in_lower and in_upper:
            return "LONG_ONLY" if anchor.close >= anchor.open else "SHORT_ONLY"
        return "NONE"

    def _nearest_strike(self, price: Decimal, strikes: tuple[Decimal, ...], above: bool) -> Decimal:
        if not strikes:
            return price
        if above:
            cands = [s for s in strikes if s > price]
            return min(cands) if cands else max(strikes)
        cands = [s for s in strikes if s < price]
        return max(cands) if cands else min(strikes)

    def _nearest_strike_distance(
        self, price: Decimal, strikes: tuple[Decimal, ...]
    ) -> Decimal | None:
        if not strikes:
            return None
        return min(strikes, key=lambda s: abs(s - price))

    def _detect_side_candidates(
        self,
        side: str,
        bar: Bar,
        ctx: SessionContextSnapshot,
        zones: ZoneSnapshot,
        mid: MidlineSnapshot,
        bias: BiasSnapshot,
        val: ValidationResult,
    ) -> list[SetupCandidate]:
        """Detect structural setup codes S1..S5 for one side (filter F6 checks validation)."""
        active_setups = set(self.config.enabled_setups)
        if self.config.enable_s5:
            active_setups.add("S5")

        out: list[SetupCandidate] = []
        atr = ctx.atr20
        bl = mid.bl
        est_entry = bar.close
        prev = ctx.prev_bar
        prev_bl = self._prev_bl if self._prev_bl is not None else bl

        # S1: Zone Reversion / Inside / Reclaim at non-overlapping S1/S2 (Long) or R1/R2 (Short)
        sl_pad = (
            Decimal("0.15") * atr if self.config.zone_stop_mode == "zone_atr_buffer" else Decimal(0)
        )
        if "S1" in active_setups and zones.ready:
            if side == "LONG" and bias.bias != "BEAR":
                for sup in (zones.s1, zones.s2):
                    if (
                        sup.label not in self._consumed_zones
                        and bar.low <= sup.top
                        and bar.close > sup.bottom
                    ):
                        stop = sup.bottom - sl_pad
                        one_r = max(abs(est_entry - stop), Decimal("0.05"))
                        t1 = bl if bl > est_entry else est_entry + one_r
                        out.append(
                            SetupCandidate(
                                "S1",
                                "LONG",
                                stop,
                                t1,
                                zones.r1.bottom,
                                zones.r1.top,
                                sup.label,
                                val,
                            )
                        )
                        break
            elif side == "SHORT" and bias.bias != "BULL":
                for res in (zones.r1, zones.r2):
                    if (
                        res.label not in self._consumed_zones
                        and bar.high >= res.bottom
                        and bar.close < res.top
                    ):
                        stop = res.top + sl_pad
                        one_r = max(abs(stop - est_entry), Decimal("0.05"))
                        t1 = bl if bl < est_entry else est_entry - one_r
                        out.append(
                            SetupCandidate(
                                "S1",
                                "SHORT",
                                stop,
                                t1,
                                zones.s1.top,
                                zones.s1.bottom,
                                res.label,
                                val,
                            )
                        )
                        break

        # S2: BL Pullback (trend)
        if "S2" in active_setups and zones.ready:
            tol = Decimal("0.15") * atr
            if (
                side == "LONG"
                and bias.bias == "BULL"
                and bar.low <= bl + tol
                and bar.high >= bl - tol
                and bar.close > bl
            ):
                stop = bl - Decimal("0.5") * atr
                t3 = self._nearest_strike(est_entry, zones.strike_levels, above=True)
                out.append(
                    SetupCandidate("S2", "LONG", stop, zones.ub, zones.ut, t3, "BLUE_LINE", val)
                )
            elif (
                side == "SHORT"
                and bias.bias == "BEAR"
                and bar.low <= bl + tol
                and bar.high >= bl - tol
                and bar.close < bl
            ):
                stop = bl + Decimal("0.5") * atr
                t3 = self._nearest_strike(est_entry, zones.strike_levels, above=False)
                out.append(
                    SetupCandidate("S2", "SHORT", stop, zones.lb, zones.lt, t3, "BLUE_LINE", val)
                )

        has_s1_or_s2 = any(c.setup_code in ("S1", "S2") for c in out)

        # S3: Zone Breakout / Breakdown (only when no S1/S2 active on same side)
        if "S3" in active_setups and zones.ready and not has_s1_or_s2 and prev is not None:
            if side == "LONG" and prev.close > zones.ut and bar.close > zones.ut:
                stop = zones.ub
                one_r = max(abs(est_entry - stop), Decimal("0.05"))
                t3 = self._nearest_strike(est_entry, zones.strike_levels, above=True)
                out.append(
                    SetupCandidate(
                        "S3",
                        "LONG",
                        stop,
                        est_entry + one_r,
                        est_entry + Decimal(2) * one_r,
                        t3,
                        "UPPER_ORANGE",
                        val,
                    )
                )
            elif side == "SHORT" and prev.close < zones.lb and bar.close < zones.lb:
                stop = zones.lt
                one_r = max(abs(stop - est_entry), Decimal("0.05"))
                t3 = self._nearest_strike(est_entry, zones.strike_levels, above=False)
                out.append(
                    SetupCandidate(
                        "S3",
                        "SHORT",
                        stop,
                        est_entry - one_r,
                        est_entry - Decimal(2) * one_r,
                        t3,
                        "LOWER_GREEN",
                        val,
                    )
                )

        # S4: BL Reclaim / Lose
        if "S4" in active_setups and prev is not None:
            if (
                side == "LONG"
                and prev.close < prev_bl
                and bar.close > bl
                and mid.dist_bl_atr > Decimal("0.2")
            ):
                stop = bl - Decimal("0.75") * atr
                one_r = max(abs(est_entry - stop), Decimal("0.05"))
                out.append(
                    SetupCandidate(
                        "S4",
                        "LONG",
                        stop,
                        est_entry + Decimal("1.5") * one_r,
                        zones.ub,
                        zones.ut,
                        "BLUE_LINE",
                        val,
                    )
                )
            elif (
                side == "SHORT"
                and prev.close > prev_bl
                and bar.close < bl
                and mid.dist_bl_atr < Decimal("-0.2")
            ):
                stop = bl + Decimal("0.75") * atr
                one_r = max(abs(stop - est_entry), Decimal("0.05"))
                out.append(
                    SetupCandidate(
                        "S4",
                        "SHORT",
                        stop,
                        est_entry - Decimal("1.5") * one_r,
                        zones.lb,
                        zones.lt,
                        "BLUE_LINE",
                        val,
                    )
                )

        # S5: Strike-Zone Rejection (off by default)
        if "S5" in active_setups:
            near_strike = self._nearest_strike_distance(bar.close, zones.strike_levels)
            if near_strike is not None and near_strike > 0:
                prox = abs(bar.close - near_strike) / near_strike
                if prox <= Decimal("0.001") and "wick" in val.matched_rules:
                    if side == "LONG":
                        stop = bar.low - self.config.costs.tick_size
                        out.append(
                            SetupCandidate(
                                "S5", "LONG", stop, bl, zones.ub, zones.ut, "STRIKE", val
                            )
                        )
                    else:
                        stop = bar.high + self.config.costs.tick_size
                        out.append(
                            SetupCandidate(
                                "S5", "SHORT", stop, bl, zones.lt, zones.lb, "STRIKE", val
                            )
                        )

        return out

    def _run_entry_filters(
        self,
        cand: SetupCandidate,
        bar: Bar,
        ctx: SessionContextSnapshot,
    ) -> list[str]:
        """Evaluate F1..F9 (+ optional F10 first-candle zone bias) returning failed filter IDs."""
        failed: list[str] = []
        if ctx.first_5_min_block:
            failed.append("F1")
        if ctx.late_session_block:
            failed.append("F2")
        if self._trades_today >= self.config.risk.max_trades_per_day:
            failed.append("F3")
        if self.daily_pnl_pct() <= -self.config.risk.daily_loss_cap_pct:
            failed.append("F4")
        if self._losses_today >= self.config.risk.max_losses_per_day:
            failed.append("F5")
        if not cand.validation.passed:
            failed.append("F6")
        if ctx.atr20 > 0 and abs(bar.close - bar.open) > Decimal(3) * ctx.atr20:
            failed.append("F7")
        if ctx.regime == "LOW" and cand.setup_code == "S3":
            failed.append("F8")
        if ctx.is_expiry and self.config.skip_expiry:
            failed.append("F9")
        if self.config.first_candle_zone_bias:
            fc_bias = self._first_candle_bias_today
            if (
                fc_bias == "NONE"
                or (fc_bias == "LONG_ONLY" and cand.side != "LONG")
                or (fc_bias == "SHORT_ONLY" and cand.side != "SHORT")
            ):
                failed.append("F10")
        return failed

    def _emit_record(
        self,
        *,
        signal: str,
        setup_code: str,
        bar: Bar,
        bias: BiasSnapshot,
        mid: MidlineSnapshot,
        zone: str,
        reason_codes: tuple[str, ...],
        side: str | None = None,
        entry: Decimal | None = None,
        stop: Decimal | None = None,
        t1: Decimal | None = None,
        t2: Decimal | None = None,
        t3: Decimal | None = None,
    ) -> SignalOutput:
        out = SignalOutput(
            signal=signal,
            setup_code=setup_code,
            confidence=bias.confidence,
            entry=entry,
            stop=stop,
            t1=t1,
            t2=t2,
            t3=t3,
            reason_codes=reason_codes,
            bar_time=bar.ts,
            symbol=self.config.symbol,
            side=side,
            bias=bias.bias,
            blue_line=mid.bl,
            zone=zone,
            signal_id=make_signal_id(self.config.symbol, bar.ts, signal, setup_code),
        )
        self._events.append(out)
        return out

    def _activate_pending_position(self, bar: Bar, regime: str) -> None:
        if self._pos is None or self._pos.state != "PENDING_OPEN":
            return
        pos = self._pos
        fill_price = bar.open
        sizing = size_trade(
            self._equity,
            pos.side,
            fill_price,
            pos.raw_stop,
            regime,
            self.config.risk,
        )
        entry_cost = compute_order_cost(
            fill_price,
            sizing.qty,
            is_sell=(pos.side == "SHORT"),
            cfg=self.config.costs,
        )
        q1, q2, _q3 = allocate_partial_quantities(sizing.qty)
        pos.state = "OPEN"
        pos.entry_time = bar.ts
        pos.entry_price = fill_price
        pos.stop = sizing.stop_price
        pos.initial_stop = sizing.stop_price
        pos.one_r = sizing.stop_distance
        pos.qty = sizing.qty
        pos.remaining_qty = sizing.qty
        pos.q_t1 = q1
        pos.q_t2 = q2
        pos.total_costs += entry_cost
        self._equity -= entry_cost
        self._trades_today += 1

    def _book_exit_leg(
        self,
        pos: _OpenPosition,
        exit_price: Decimal,
        qty_to_close: int,
    ) -> Decimal:
        if qty_to_close <= 0:
            return Decimal(0)
        leg_cost = compute_order_cost(
            exit_price,
            qty_to_close,
            is_sell=(pos.side == "LONG"),
            cfg=self.config.costs,
        )
        gross = (
            (exit_price - pos.entry_price) * Decimal(qty_to_close)
            if pos.side == "LONG"
            else (pos.entry_price - exit_price) * Decimal(qty_to_close)
        )
        pos.realized_gross += gross
        pos.total_costs += leg_cost
        pos.weighted_exit_sum += exit_price * Decimal(qty_to_close)
        pos.remaining_qty -= qty_to_close
        self._equity += gross - leg_cost
        return gross

    def _finalize_trade(self, pos: _OpenPosition, bar: Bar, reason: str) -> SignalOutput:
        if pos.remaining_qty > 0:
            exit_px = bar.close
            if reason == "STOP":
                exit_px = pos.stop
            elif reason == "TARGET_FINAL":
                exit_px = pos.t3
            self._book_exit_leg(pos, exit_px, pos.remaining_qty)

        avg_exit = pos.weighted_exit_sum / Decimal(pos.qty) if pos.qty > 0 else bar.close
        net_pnl = pos.realized_gross - pos.total_costs
        denom = pos.one_r * Decimal(max(1, pos.qty))
        r_mult = net_pnl / denom if denom > 0 else Decimal(0)
        r_gross = pos.realized_gross / denom if denom > 0 else Decimal(0)
        if net_pnl < 0:
            self._losses_today += 1

        self._trades.append(
            CompletedTrade(
                setup_code=pos.setup_code,
                side=pos.side,
                entry_time=pos.entry_time or pos.signal_time,
                exit_time=bar.ts,
                entry_price=pos.entry_price,
                exit_price=avg_exit,
                qty=pos.qty,
                initial_stop=pos.initial_stop,
                one_r=pos.one_r,
                gross_pnl=pos.realized_gross,
                total_costs=pos.total_costs,
                net_pnl=net_pnl,
                r_multiple=r_mult,
                r_multiple_gross=r_gross,
                exit_reason=reason,
                bars_held=pos.bars_held,
            )
        )
        self._pos = None
        if (
            self.daily_pnl_pct() <= -self.config.risk.daily_loss_cap_pct
            or self._losses_today >= self.config.risk.max_losses_per_day
        ):
            self._halted_today = True
            self._halt_days.add(to_ist_date(bar.ts))

        sig_name = "BUY_EXIT" if pos.side == "LONG" else "SELL_EXIT"
        return SignalOutput(
            signal=sig_name,
            setup_code=pos.setup_code,
            confidence=0,
            entry=pos.entry_price,
            stop=pos.stop,
            t1=pos.t1,
            t2=pos.t2,
            t3=pos.t3,
            reason_codes=(reason,),
            bar_time=bar.ts,
            symbol=self.config.symbol,
            side=pos.side,
            bias="NEUT",
            blue_line=avg_exit,
            zone="EXIT",
            signal_id=make_signal_id(self.config.symbol, bar.ts, sig_name, reason),
        )

    def _manage_hard_exits(
        self,
        bar: Bar,
        ctx: SessionContextSnapshot,
        mid: MidlineSnapshot,
        bias: BiasSnapshot,
    ) -> SignalOutput | None:
        """Precedence #2: STOP, SESSION_CLOSE, TIME, and T3 TARGET_FINAL exits."""
        if self._pos is None:
            return None
        pos = self._pos
        pos.bars_held += 1

        # 1. Stop loss (adverse check first on same bar)
        stop_hit = (bar.low <= pos.stop) if pos.side == "LONG" else (bar.high >= pos.stop)
        if stop_hit:
            out = self._finalize_trade(pos, bar, "STOP")
            out = SignalOutput(
                signal=out.signal,
                setup_code=out.setup_code,
                confidence=bias.confidence,
                entry=out.entry,
                stop=out.stop,
                t1=out.t1,
                t2=out.t2,
                t3=out.t3,
                reason_codes=("STOP",),
                bar_time=bar.ts,
                symbol=self.config.symbol,
                side=pos.side,
                bias=bias.bias,
                blue_line=mid.bl,
                zone="STOP",
                signal_id=out.signal_id,
            )
            self._events.append(out)
            return out

        # 2. Session close square-off (15:15)
        if ctx.square_off_due:
            out = self._finalize_trade(pos, bar, "SESSION_CLOSE")
            self._events.append(out)
            return out

        # 3. 30-min stagnation time stop if unrealized < +0.3R
        unrl_r = (
            (bar.close - pos.entry_price) / pos.one_r
            if pos.side == "LONG"
            else (pos.entry_price - bar.close) / pos.one_r
        )
        if pos.bars_held >= self.config.max_stagnant_bars and unrl_r < self.config.stagnation_min_r:
            out = self._finalize_trade(pos, bar, "TIME")
            self._events.append(out)
            return out

        # 4. Final target T3 exit
        if pos.state in ("OPEN_PARTIAL", "OPEN_TRAIL"):
            t3_hit = (bar.high >= pos.t3) if pos.side == "LONG" else (bar.low <= pos.t3)
            if t3_hit:
                out = self._finalize_trade(pos, bar, "TARGET_FINAL")
                self._events.append(out)
                return out

        return None

    def _manage_partial_and_trail(
        self,
        bar: Bar,
        ctx: SessionContextSnapshot,
        mid: MidlineSnapshot,
        bias: BiasSnapshot,
    ) -> SignalOutput | None:
        """Precedence #3 & #4: PARTIAL_EXIT (T1) and TRAIL_UPDATE (T2 / trail)."""
        if self._pos is None:
            return None
        pos = self._pos

        if pos.state == "OPEN":
            t1_hit = (bar.high >= pos.t1) if pos.side == "LONG" else (bar.low <= pos.t1)
            if t1_hit:
                self._book_exit_leg(pos, pos.t1, pos.q_t1)
                pos.state = "OPEN_PARTIAL"
                pos.stop = pos.entry_price  # Move stop to breakeven
                return self._emit_record(
                    signal="PARTIAL_EXIT",
                    setup_code=pos.setup_code,
                    bar=bar,
                    bias=bias,
                    mid=mid,
                    zone="T1",
                    reason_codes=("T1", "STOP_BE"),
                    side=pos.side,
                    entry=pos.entry_price,
                    stop=pos.stop,
                    t1=pos.t1,
                    t2=pos.t2,
                    t3=pos.t3,
                )

        if pos.state == "OPEN_PARTIAL":
            t2_hit = (bar.high >= pos.t2) if pos.side == "LONG" else (bar.low <= pos.t2)
            if t2_hit:
                self._book_exit_leg(pos, pos.t2, pos.q_t2)
                pos.state = "OPEN_TRAIL"
                if pos.side == "LONG":
                    pos.stop = max(pos.stop, min(bar.close - ctx.atr20, mid.bl))
                    if mid.bl > pos.stop and mid.bl < bar.close:
                        pos.stop = mid.bl
                else:
                    pos.stop = min(pos.stop, max(bar.close + ctx.atr20, mid.bl))
                    if mid.bl < pos.stop and mid.bl > bar.close:
                        pos.stop = mid.bl
                return self._emit_record(
                    signal="TRAIL_UPDATE",
                    setup_code=pos.setup_code,
                    bar=bar,
                    bias=bias,
                    mid=mid,
                    zone="T2",
                    reason_codes=("T2", "TRAIL_BL"),
                    side=pos.side,
                    entry=pos.entry_price,
                    stop=pos.stop,
                    t1=pos.t1,
                    t2=pos.t2,
                    t3=pos.t3,
                )

        if pos.state == "OPEN_TRAIL":
            prev_stop = pos.stop
            if pos.side == "LONG":
                trail_cand = max(mid.bl, bar.close - ctx.atr20)
                if trail_cand > pos.stop and trail_cand < bar.close:
                    pos.stop = trail_cand
            else:
                trail_cand = min(mid.bl, bar.close + ctx.atr20)
                if trail_cand < pos.stop and trail_cand > bar.close:
                    pos.stop = trail_cand
            if pos.stop != prev_stop:
                return self._emit_record(
                    signal="TRAIL_UPDATE",
                    setup_code=pos.setup_code,
                    bar=bar,
                    bias=bias,
                    mid=mid,
                    zone="TRAIL",
                    reason_codes=("TRAIL_BL",),
                    side=pos.side,
                    entry=pos.entry_price,
                    stop=pos.stop,
                    t1=pos.t1,
                    t2=pos.t2,
                    t3=pos.t3,
                )

        return None

    def _open_pending(
        self,
        cand: SetupCandidate,
        bar: Bar,
        bias: BiasSnapshot,
        mid: MidlineSnapshot,
        regime: str,
    ) -> SignalOutput:
        sizing = size_trade(
            self._equity,
            cand.side,
            bar.close,
            cand.raw_stop,
            regime,
            self.config.risk,
        )
        q1, q2, _q3 = allocate_partial_quantities(sizing.qty)
        self._pos = _OpenPosition(
            state="PENDING_OPEN",
            setup_code=cand.setup_code,
            side=cand.side,
            signal_time=bar.ts,
            entry_time=None,
            planned_entry=bar.close,
            entry_price=bar.close,
            raw_stop=cand.raw_stop,
            stop=sizing.stop_price,
            initial_stop=sizing.stop_price,
            one_r=sizing.stop_distance,
            t1=cand.t1,
            t2=cand.t2,
            t3=cand.t3,
            qty=sizing.qty,
            remaining_qty=sizing.qty,
            q_t1=q1,
            q_t2=q2,
        )
        if cand.setup_code == "S1" and cand.zone_label in ("S1", "S2", "R1", "R2"):
            self._consumed_zones.add(cand.zone_label)
        sig_name = "BUY_ENTRY" if cand.side == "LONG" else "SELL_ENTRY"
        return self._emit_record(
            signal=sig_name,
            setup_code=cand.setup_code,
            bar=bar,
            bias=bias,
            mid=mid,
            zone=cand.zone_label,
            reason_codes=("OK",),
            side=cand.side,
            entry=bar.close,
            stop=sizing.stop_price,
            t1=cand.t1,
            t2=cand.t2,
            t3=cand.t3,
        )

    def step(self, bar: Bar) -> SignalOutput:
        """Process one confirmed 1-minute bar close and return the single bar SignalOutput."""
        ctx = self._ctx_engine.update(bar)
        if self._cur_date != ctx.session_date:
            self._on_new_session(ctx.session_date)

        # If a pending position waited from the prior bar, fill at current bar's open
        self._activate_pending_position(bar, ctx.regime)

        zones = compute_zones(
            ctx,
            self._ctx_engine.completed_history,
            up_inner_percentile=self.config.up_inner_percentile,
            down_inner_percentile=self.config.down_inner_percentile,
            up_percentile=self.config.up_percentile,
            down_percentile=self.config.down_percentile,
            band_alpha=self.config.band_alpha,
            band_width_mode=self.config.band_width_mode,
            atr_band_mult=self.config.atr_band_mult,
            fixed_band_points=self.config.fixed_band_points,
            min_history_sessions=self.config.min_history_sessions,
            strike_step=self.config.strike_step,
        )
        if ctx.m == 1:
            self._first_candle_bias_today = self._classify_first_candle_zone(bar, zones)

        # Per-zone touch dedup reset once price leaves that zone band
        if zones.ready:
            for sup in (zones.s1, zones.s2):
                if sup.label in self._consumed_zones and bar.low > sup.top:
                    self._consumed_zones.discard(sup.label)
            for res in (zones.r1, zones.r2):
                if res.label in self._consumed_zones and bar.high < res.bottom:
                    self._consumed_zones.discard(res.label)

        mid = self._bl_engine.update(bar, ctx, zones)
        bias = compute_bias(bar, ctx, mid)

        val_long = validate_entry_bar(
            bar,
            ctx.prev_bar,
            "LONG",
            ctx.sma_vol20,
            mode=self.config.validation_mode,
            vol_mult=self.config.vol_mult,
        )
        val_short = validate_entry_bar(
            bar,
            ctx.prev_bar,
            "SHORT",
            ctx.sma_vol20,
            mode=self.config.validation_mode,
            vol_mult=self.config.vol_mult,
        )

        long_cands = self._detect_side_candidates("LONG", bar, ctx, zones, mid, bias, val_long)
        short_cands = self._detect_side_candidates("SHORT", bar, ctx, zones, mid, bias, val_short)

        # 1. HALT condition check
        if (
            self.daily_pnl_pct() <= -self.config.risk.daily_loss_cap_pct
            or self._losses_today >= self.config.risk.max_losses_per_day
            or (self.config.skip_expiry and ctx.is_expiry)
        ):
            self._halted_today = True
            self._halt_days.add(ctx.session_date)

        # Manage active position strictly in Section 7.2 precedence order:
        # 2. *_EXIT (STOP/SESSION_CLOSE/TIME/TARGET_FINAL/REVERSAL) > 3. PARTIAL > 4. TRAIL
        if self._pos is not None:
            pos_side = self._pos.side
            opp_cands = short_cands if pos_side == "LONG" else long_cands
            hard_exit = self._manage_hard_exits(bar, ctx, mid, bias)
            if hard_exit is not None:
                self._prev_bl = mid.bl
                return self._finish_step(hard_exit, ctx, zones, mid, bias, bar)

            # Check opposite signal REVERSAL (Long open + short triggers -> BUY_EXIT then SELL)
            valid_opp = [c for c in opp_cands if not self._run_entry_filters(c, bar, ctx)]
            if valid_opp and not self._halted_today:
                exit_out = self._finalize_trade(self._pos, bar, "REVERSAL")
                self._events.append(exit_out)
                rev_cand = valid_opp[0]
                if not self._halted_today:
                    _ = self._open_pending(rev_cand, bar, bias, mid, ctx.regime)
                self._prev_bl = mid.bl
                return self._finish_step(exit_out, ctx, zones, mid, bias, bar)

            mgmt = self._manage_partial_and_trail(bar, ctx, mid, bias)
            if mgmt is not None:
                self._prev_bl = mid.bl
                return self._finish_step(mgmt, ctx, zones, mid, bias, bar)

            self._prev_bl = mid.bl
            return self._finish_step(
                self._emit_record(
                    signal="NONE",
                    setup_code=self._pos.setup_code,
                    bar=bar,
                    bias=bias,
                    mid=mid,
                    zone="OPEN",
                    reason_codes=(),
                ),
                ctx,
                zones,
                mid,
                bias,
                bar,
            )

        if self._halted_today:
            out = self._emit_record(
                signal="HALT",
                setup_code="",
                bar=bar,
                bias=bias,
                mid=mid,
                zone="HALT",
                reason_codes=("HALT",),
            )
            self._prev_bl = mid.bl
            return self._finish_step(out, ctx, zones, mid, bias, bar)

        # 5. FLAT entry resolution + Conflict check + Filter gate
        if long_cands and short_cands:
            conflict_code = f"{long_cands[0].setup_code}|{short_cands[0].setup_code}"
            out = self._emit_record(
                signal="NO_TRADE",
                setup_code=conflict_code,
                bar=bar,
                bias=bias,
                mid=mid,
                zone="CONFLICT",
                reason_codes=("CONFLICT",),
            )
            self._prev_bl = mid.bl
            return self._finish_step(out, ctx, zones, mid, bias, bar)

        chosen = long_cands[0] if long_cands else (short_cands[0] if short_cands else None)
        if chosen is not None:
            failed = self._run_entry_filters(chosen, bar, ctx)
            if failed:
                out = self._emit_record(
                    signal="NO_TRADE",
                    setup_code=chosen.setup_code,
                    bar=bar,
                    bias=bias,
                    mid=mid,
                    zone=chosen.zone_label,
                    reason_codes=tuple(failed),
                    side=chosen.side,
                )
            else:
                out = self._open_pending(chosen, bar, bias, mid, ctx.regime)
            self._prev_bl = mid.bl
            return self._finish_step(out, ctx, zones, mid, bias, bar)

        # Track pure filter NO_TRADE when inside first 5 min or outside entry window without setup?
        # Spec truth table Row 11: "First 5 minutes -> NO_TRADE:F1".
        if ctx.first_5_min_block:
            out = self._emit_record(
                signal="NO_TRADE",
                setup_code="",
                bar=bar,
                bias=bias,
                mid=mid,
                zone="OPENING",
                reason_codes=("F1",),
            )
        else:
            out = self._emit_record(
                signal="NONE",
                setup_code="",
                bar=bar,
                bias=bias,
                mid=mid,
                zone="NONE",
                reason_codes=(),
            )
        self._prev_bl = mid.bl
        return self._finish_step(out, ctx, zones, mid, bias, bar)

    def _finish_step(
        self,
        out: SignalOutput,
        ctx: SessionContextSnapshot,
        zones: ZoneSnapshot,
        mid: MidlineSnapshot,
        bias: BiasSnapshot,
        bar: Bar,
    ) -> SignalOutput:
        touched = "NONE"
        if zones.ready:
            if bar.low <= zones.lt and bar.high >= zones.lb:
                touched = "LOWER_GREEN"
            elif bar.high >= zones.ub and bar.low <= zones.ut:
                touched = "UPPER_ORANGE"
        self._last_dashboard = DashboardRow(
            bias=bias.bias,
            confidence=bias.confidence,
            blue_line=mid.bl,
            dist_bl_atr=mid.dist_bl_atr,
            upper_zone=(zones.ub, zones.ut),
            lower_zone=(zones.lb, zones.lt),
            zone_touched=touched,
            validation=out.signal in ("BUY_ENTRY", "SELL_ENTRY"),
            active_setup=out.setup_code,
            signal=out.signal,
            trades_today=self._trades_today,
            pnl_pct_today=self.daily_pnl_pct() * Decimal(100),
            next_action=self.position_state,
        )
        return out


def to_ist_date(ts: datetime) -> date:
    from tantra_strategies.sdk.clock import to_ist

    return to_ist(ts).date()

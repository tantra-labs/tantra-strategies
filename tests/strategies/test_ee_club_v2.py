"""Comprehensive tests for EE-Club-v2.0: causality, symmetry, truth table, FSM & backtester."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from tantra_strategies.ee_club_v2 import (
    EeClubV2Config,
    EeClubV2Engine,
    SessionContextEngine,
    compute_zones,
    format_report_markdown,
    run_sensitivity_grid,
    run_walk_forward_backtest,
)
from tantra_strategies.ee_club_v2.ee2_signals import SetupCandidate
from tantra_strategies.ee_club_v2.ee2_validate import ValidationResult
from tantra_strategies.sdk.bar import Bar

IST = timezone(timedelta(hours=5, minutes=30))


def _bar(
    d: date,
    hh: int,
    mm: int,
    o: str,
    h: str,
    lo: str,
    c: str,
    v: int = 1000,
    sym: str = "NSE:RELIANCE-EQ",
) -> Bar:
    return Bar(
        instrument=sym,
        ts=datetime(d.year, d.month, d.day, hh, mm, tzinfo=IST),
        open=Decimal(o),
        high=Decimal(h),
        low=Decimal(lo),
        close=Decimal(c),
        volume=v,
        interval="1m",
    )


def _symmetric_history_session(d: date, base: int = 2500, swing: int = 20) -> list[Bar]:
    """Produce a 20-bar session with exact symmetric up & down excursion from O=base."""
    bars: list[Bar] = []
    bars.append(_bar(d, 9, 15, str(base), str(base + 2), str(base - 2), str(base), 1000))
    for k in range(1, 20):
        mm = 15 + k
        hh = 9 + (mm // 60)
        mm = mm % 60
        if k == 2:
            # Up excursion +swing
            bars.append(
                _bar(d, hh, mm, str(base), str(base + swing), str(base - 1), str(base + 5), 1000)
            )
        elif k == 3:
            # Down excursion -swing
            bars.append(
                _bar(d, hh, mm, str(base), str(base + 1), str(base - swing), str(base - 5), 1000)
            )
        else:
            bars.append(_bar(d, hh, mm, str(base), str(base + 3), str(base - 3), str(base), 1000))
    return bars


def _seed_two_days_and_open_day3(
    d1: date = date(2026, 12, 1),
    d2: date = date(2026, 12, 2),
    d3: date = date(2026, 12, 3),
    *,
    cfg: EeClubV2Config | None = None,
) -> tuple[EeClubV2Engine, date]:
    eng = EeClubV2Engine(cfg or EeClubV2Config(symbol="NSE:RELIANCE-EQ", min_history_sessions=1))
    for d in (d1, d2):
        for b in _symmetric_history_session(d, base=2500, swing=20):
            eng._ctx_engine.update(b)
    # 09:15..09:20: heavy climb then pullback into Lower zone so 09:21 bounces cleanly
    eng.step(_bar(d3, 9, 15, "2500", "2502", "2498", "2500", 500))
    eng.step(_bar(d3, 9, 16, "2500", "2512", "2499", "2510", 1500))
    eng.step(_bar(d3, 9, 17, "2510", "2516", "2508", "2515", 2000))
    eng.step(_bar(d3, 9, 18, "2515", "2520", "2512", "2518", 2500))
    eng.step(_bar(d3, 9, 19, "2518", "2522", "2515", "2520", 3000))
    eng.step(_bar(d3, 9, 20, "2520", "2520", "2474", "2475", 400))
    return eng, d3


def test_zone_symmetry_and_low_regime_widening() -> None:
    d1 = date(2026, 12, 1)
    d2 = date(2026, 12, 2)
    ctx_eng = SessionContextEngine()
    for b in _symmetric_history_session(d1, base=2500, swing=20):
        ctx_eng.update(b)

    # Bar m=5 on d2 has prior history up=+20, down=+20
    snap = None
    for k in range(5):
        snap = ctx_eng.update(_bar(d2, 9, 15 + k, "2500", "2502", "2498", "2500", 1000))
    assert snap is not None
    z_norm = compute_zones(
        snap,
        ctx_eng.completed_history,
        up_percentile=Decimal(80),
        down_percentile=Decimal(80),
        band_width_mode="pct_envelope",
        band_alpha=Decimal("0.04"),
    )
    assert z_norm.ready
    assert z_norm.upper_mid - z_norm.open_anchor == z_norm.open_anchor - z_norm.lower_mid
    assert z_norm.ut - z_norm.open_anchor == z_norm.open_anchor - z_norm.lb
    assert z_norm.ub - z_norm.open_anchor == z_norm.open_anchor - z_norm.lt

    # LOW regime widens zone alpha by 1.25x
    from dataclasses import replace

    snap_low = replace(snap, regime="LOW")
    z_low = compute_zones(
        snap_low,
        ctx_eng.completed_history,
        up_percentile=Decimal(80),
        down_percentile=Decimal(80),
        band_width_mode="pct_envelope",
        band_alpha=Decimal("0.04"),
    )
    assert z_low.half_width == z_norm.half_width * Decimal("1.25")

    # Strictly non-overlapping clearly demarcated S2 < S1 < O < R1 < R2
    assert z_norm.s2.top < z_norm.s1.bottom
    assert z_norm.s1.top < z_norm.open_anchor < z_norm.r1.bottom
    assert z_norm.r1.top < z_norm.r2.bottom

    # Default atr_1m & fixed_points keep orange/green bars tight (only a few points thick)
    z_atr = compute_zones(snap, ctx_eng.completed_history)
    assert z_atr.ut - z_atr.ub <= Decimal(10)
    assert z_atr.s2.top < z_atr.s1.bottom < z_atr.open_anchor < z_atr.r1.bottom
    assert z_atr.r1.top < z_atr.r2.bottom
    z_fixed = compute_zones(
        snap,
        ctx_eng.completed_history,
        band_width_mode="fixed_points",
        fixed_band_points=Decimal("4"),
    )
    assert z_fixed.ut - z_fixed.ub == Decimal("4")
    assert z_fixed.lt - z_fixed.lb == Decimal("4")
    assert z_fixed.s2.top < z_fixed.s1.bottom < z_fixed.r1.top < z_fixed.r2.bottom


def test_causality_no_future_leakage() -> None:
    d1, d2, d3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)
    s1 = _symmetric_history_session(d1, base=2500, swing=20)
    s2 = _symmetric_history_session(d2, base=2500, swing=25)
    s3_a = _symmetric_history_session(d3, base=2500, swing=10)
    s3_b = _symmetric_history_session(d3, base=2500, swing=300)

    e1 = EeClubV2Engine()
    for b in s1 + s2 + s3_a:
        e1.step(b)
    e2 = EeClubV2Engine()
    for b in s1 + s2 + s3_b:
        e2.step(b)

    # All events across d1 & d2 MUST be bit-for-bit identical regardless of d3
    n_prefix = len(s1) + len(s2)
    assert [ev.to_webhook_dict() for ev in e1.events[:n_prefix]] == [
        ev.to_webhook_dict() for ev in e2.events[:n_prefix]
    ]


def test_all_five_blue_line_variants_selectable() -> None:
    d1, d2 = date(2026, 12, 1), date(2026, 12, 2)
    bars = [
        *_symmetric_history_session(d1, base=2500, swing=20),
        _bar(d2, 9, 15, "2500", "2505", "2495", "2500", 500),
        _bar(d2, 9, 16, "2500", "2520", "2500", "2518", 5000),
    ]
    outputs: dict[str, Decimal] = {}
    for variant in ("A", "B", "C", "D", "E"):
        eng = EeClubV2Engine(EeClubV2Config(blue_line_variant=variant))
        last = None
        for b in bars:
            last = eng.step(b)
        assert last is not None
        outputs[variant] = last.blue_line
    assert len(set(outputs.values())) >= 4


def test_truth_table_row_01_s1_long_entry_next_open() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    # Lower zone around 2480 [2475, 2485]: pierce <2475, close 2480 > 2475 & > prev.close (2475)
    ev_entry = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert ev_entry.signal == "BUY_ENTRY"
    assert ev_entry.setup_code == "S1"
    assert ev_entry.side == "LONG"
    # Next bar open becomes actual fill entry price
    eng.step(_bar(d3, 9, 22, "2482", "2484", "2481", "2483", 1000))
    assert eng.position_state == "OPEN"
    assert eng._pos is not None
    assert eng._pos.entry_price == Decimal("2482")


def test_truth_table_row_02_conflict_suppression() -> None:
    # Build two opposing candidates on the same bar -> NO_TRADE:CONFLICT
    eng, d3 = _seed_two_days_and_open_day3()
    orig_detect = eng._detect_side_candidates
    dummy_val = ValidationResult(True, True, True, True, ("body",))

    def _both_sides(side: str, bar: Bar, ctx, zones, mid, bias, val):  # type: ignore[no-untyped-def]
        if side == "LONG":
            return [
                SetupCandidate(
                    "S1",
                    "LONG",
                    Decimal("2470"),
                    Decimal("2500"),
                    Decimal("2515"),
                    Decimal("2525"),
                    "LOWER_GREEN",
                    dummy_val,
                )
            ]
        return [
            SetupCandidate(
                "S3",
                "SHORT",
                Decimal("2485"),
                Decimal("2460"),
                Decimal("2440"),
                Decimal("2400"),
                "LOWER_GREEN",
                dummy_val,
            )
        ]

    eng._detect_side_candidates = _both_sides  # type: ignore[method-assign]
    out = eng.step(_bar(d3, 9, 21, "2480", "2485", "2475", "2480", 3000))
    eng._detect_side_candidates = orig_detect  # type: ignore[method-assign]
    assert out.signal == "NO_TRADE"
    assert out.reason_codes == ("CONFLICT",)
    assert out.setup_code == "S1|S3"
    assert eng.position_state == "FLAT"


def test_truth_table_rows_03_04_05_partial_trail_and_t3_exit() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    ev_entry = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert ev_entry.signal == "BUY_ENTRY"
    assert ev_entry.t1 is not None and ev_entry.t2 is not None and ev_entry.t3 is not None

    # Fill at next bar open without hitting T1 yet
    eng.step(_bar(d3, 9, 22, "2482", "2485", "2481", "2484", 1000))
    assert eng.position_state == "OPEN"

    # Row 03: Price reaches T1 -> PARTIAL_EXIT, stop -> BE (2482)
    out_t1 = eng.step(
        _bar(d3, 9, 23, "2484", str(ev_entry.t1 + Decimal(1)), "2483", str(ev_entry.t1), 1200)
    )
    assert out_t1.signal == "PARTIAL_EXIT"
    assert out_t1.stop == Decimal("2482")
    assert eng.position_state == "OPEN_PARTIAL"

    # Row 04: Price reaches T2 -> TRAIL_UPDATE
    out_t2 = eng.step(
        _bar(
            d3,
            9,
            24,
            str(ev_entry.t1),
            str(ev_entry.t2 + Decimal(1)),
            str(ev_entry.t1),
            str(ev_entry.t2),
            1200,
        )
    )
    assert out_t2.signal == "TRAIL_UPDATE"
    assert eng.position_state == "OPEN_TRAIL"

    # Row 05: Price reaches T3 -> BUY_EXIT:TARGET_FINAL
    out_t3 = eng.step(
        _bar(
            d3,
            9,
            25,
            str(ev_entry.t2),
            str(ev_entry.t3 + Decimal(2)),
            str(ev_entry.t2),
            str(ev_entry.t3),
            1200,
        )
    )
    assert out_t3.signal == "BUY_EXIT"
    assert out_t3.reason_codes == ("TARGET_FINAL",)
    assert eng.position_state == "FLAT"
    assert len(eng.trades) == 1
    assert eng.trades[0].exit_reason == "TARGET_FINAL"


def test_truth_table_row_06_stop_hit() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    ev = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert ev.signal == "BUY_ENTRY" and ev.stop is not None
    # Next bar opens and plunges through stop
    out = eng.step(
        _bar(
            d3,
            9,
            22,
            "2482",
            "2483",
            str(ev.stop - Decimal(5)),
            str(ev.stop - Decimal(4)),
            1000,
        )
    )
    assert out.signal == "BUY_EXIT"
    assert out.reason_codes == ("STOP",)
    assert eng.position_state == "FLAT"


def test_truth_table_row_07_time_stop_after_30_bars() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    ev = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert ev.signal == "BUY_ENTRY"
    # Hold sideways near 2482 (< +0.3R) for 30 bars
    last = None
    for k in range(30):
        mm = 22 + k
        hh = 9 + (mm // 60)
        mm = mm % 60
        last = eng.step(_bar(d3, hh, mm, "2482", "2483", "2481", "2482", 900))
    assert last is not None
    assert last.signal == "BUY_EXIT"
    assert last.reason_codes == ("TIME",)
    assert eng.position_state == "FLAT"


def test_truth_table_row_08_session_close_1515() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    ev = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert ev.signal == "BUY_ENTRY"
    eng.step(_bar(d3, 9, 22, "2482", "2483", "2481", "2482", 900))
    out = eng.step(_bar(d3, 15, 15, "2482", "2484", "2481", "2483", 900))
    assert out.signal == "BUY_EXIT"
    assert out.reason_codes == ("SESSION_CLOSE",)
    assert eng.position_state == "FLAT"


def test_truth_table_row_09_opposite_signal_reversal() -> None:
    cfg = EeClubV2Config(
        symbol="NSE:RELIANCE-EQ",
        min_history_sessions=1,
        blue_line_variant="B",
    )
    eng, d3 = _seed_two_days_and_open_day3(cfg=cfg)
    # Set open LONG state with T3 above Ut (2550) so spiking into Ut (2528) triggers S1 REVERSAL
    from tantra_strategies.ee_club_v2.ee2_signals import _OpenPosition

    eng._pos = _OpenPosition(
        state="OPEN",
        setup_code="S2",
        side="LONG",
        signal_time=datetime(d3.year, d3.month, d3.day, 9, 21, tzinfo=IST),
        entry_time=datetime(d3.year, d3.month, d3.day, 9, 22, tzinfo=IST),
        planned_entry=Decimal("2482"),
        entry_price=Decimal("2482"),
        raw_stop=Decimal("2470"),
        stop=Decimal("2470"),
        initial_stop=Decimal("2470"),
        one_r=Decimal("12"),
        t1=Decimal("2515"),
        t2=Decimal("2525"),
        t3=Decimal("2550"),
        qty=100,
        remaining_qty=100,
        q_t1=50,
        q_t2=25,
    )
    # Prev bar >= 2520 so S1 SHORT passes V_momentum (2518 < 2522) with BL_slope=0 (NEUT)
    eng.step(_bar(d3, 9, 29, "2483", "2523", "2483", "2522", 500))
    # Spike into upper zone Ut (2525), forming short rejection S1
    out = eng.step(_bar(d3, 9, 30, "2522", "2528", "2517", "2518", 8000))
    assert out.signal == "BUY_EXIT"
    assert out.reason_codes == ("REVERSAL",)
    assert eng.events[-1].signal == "SELL_ENTRY"
    assert eng.events[-1].setup_code == "S1"
    assert eng._pos is not None and eng._pos.side == "SHORT"


def test_truth_table_row_10_two_losses_halt() -> None:
    eng, d3 = _seed_two_days_and_open_day3(
        cfg=EeClubV2Config(
            symbol="NSE:RELIANCE-EQ",
            min_history_sessions=1,
            enabled_setups=frozenset({"S1"}),
        )
    )
    # Loss 1
    assert eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000)).signal == "BUY_ENTRY"
    assert eng.step(_bar(d3, 9, 22, "2482", "2483", "2460", "2461", 1000)).signal == "BUY_EXIT"
    # Re-establish positive BL slope above Lt before pulling into 9:28 and bouncing at 9:29
    for k, px in enumerate(["2515", "2518", "2521", "2524", "2526"]):
        eng.step(_bar(d3, 9, 23 + k, px, str(int(px) + 2), str(int(px) - 2), px, 5000))
    eng.step(_bar(d3, 9, 28, "2526", "2526", "2474", "2475", 400))
    assert eng.step(_bar(d3, 9, 29, "2474", "2481", "2472", "2480", 9000)).signal == "BUY_ENTRY"
    assert eng.step(_bar(d3, 9, 30, "2482", "2483", "2460", "2461", 1000)).signal == "BUY_EXIT"

    # Third attempt on the same day MUST HALT
    out_halt = eng.step(_bar(d3, 9, 31, "2474", "2481", "2472", "2480", 9000))
    assert out_halt.signal == "HALT"
    assert eng.position_state == "FLAT"


def test_truth_table_row_11_first_five_minutes_no_trade_f1() -> None:
    d1, d2 = date(2026, 12, 1), date(2026, 12, 2)
    eng = EeClubV2Engine(EeClubV2Config(symbol="NSE:RELIANCE-EQ", min_history_sessions=1))
    for b in _symmetric_history_session(d1, base=2500, swing=20):
        eng._ctx_engine.update(b)
    # Bar m=1..5 -> NO_TRADE:F1
    for mm in range(15, 20):
        out = eng.step(_bar(d2, 9, mm, "2474", "2481", "2472", "2480", 5000))
        assert out.signal == "NO_TRADE"
        assert "F1" in out.reason_codes


def test_truth_table_row_12_validation_failure_no_trade_f6() -> None:
    eng, d3 = _seed_two_days_and_open_day3()
    # Low volume (100 < 1.5*1000) fails M4 validation -> F6
    out = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 100))
    assert out.signal == "NO_TRADE"
    assert out.setup_code == "S1"
    assert "F6" in out.reason_codes


def test_first_candle_in_zone_bias_f10_long_short_no_trade() -> None:
    d1, d2, d3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)
    # Narrow 9:15 bar [2499.9, 2500.1] sits strictly outside Lb..Lt & Ub..Ut -> NONE
    cfg = EeClubV2Config(
        symbol="NSE:RELIANCE-EQ",
        min_history_sessions=1,
        first_candle_zone_bias=True,
    )
    eng = EeClubV2Engine(cfg)
    for d in (d1, d2):
        for b in _symmetric_history_session(d, base=2500, swing=20):
            eng._ctx_engine.update(b)
    eng.step(_bar(d3, 9, 15, "2500", "2500.1", "2499.9", "2500", 500))
    eng.step(_bar(d3, 9, 16, "2500", "2512", "2499", "2510", 1500))
    eng.step(_bar(d3, 9, 17, "2510", "2516", "2508", "2515", 2000))
    eng.step(_bar(d3, 9, 18, "2515", "2520", "2512", "2518", 2500))
    eng.step(_bar(d3, 9, 19, "2518", "2522", "2515", "2520", 3000))
    eng.step(_bar(d3, 9, 20, "2520", "2520", "2474", "2475", 400))
    out = eng.step(_bar(d3, 9, 21, "2474", "2481", "2472", "2480", 4000))
    assert out.signal == "NO_TRADE"
    assert "F10" in out.reason_codes


def test_backtester_reproducible_hash_sensitivity_and_webhook() -> None:
    bars: list[Bar] = []
    # Seed 2 training days with +/- 20 swings at each m, then 4 test days triggering S1 + 15:15 exit
    for i in (1, 2):
        bars.extend(_symmetric_history_session(date(2026, 12, i), base=2500, swing=20))
    for i in (3, 4, 5, 6):
        d = date(2026, 12, i)
        bars.extend(
            [
                _bar(d, 9, 15, "2500", "2502", "2498", "2500", 500),
                _bar(d, 9, 16, "2500", "2512", "2499", "2510", 1500),
                _bar(d, 9, 17, "2510", "2516", "2508", "2515", 2000),
                _bar(d, 9, 18, "2515", "2520", "2512", "2518", 2500),
                _bar(d, 9, 19, "2518", "2522", "2515", "2520", 3000),
                _bar(d, 9, 20, "2520", "2520", "2474", "2475", 400),
                _bar(d, 9, 21, "2474", "2481", "2472", "2480", 5000),
                _bar(d, 9, 22, "2482", "2528", "2480", "2526", 1200),
                _bar(d, 15, 15, "2525", "2526", "2520", "2522", 1200),
            ]
        )

    cfg = EeClubV2Config(symbol="NSE:RELIANCE-EQ", min_history_sessions=1)
    r1 = run_walk_forward_backtest(
        bars, cfg, train_sessions=2, test_sessions=2, seed=42, n_bootstrap=50
    )
    r2 = run_walk_forward_backtest(
        bars, cfg, train_sessions=2, test_sessions=2, seed=42, n_bootstrap=50
    )

    assert r1.data_hash == r2.data_hash
    assert r1.trade_hash == r2.trade_hash
    assert r1.overall_trades == r2.overall_trades >= 1

    grid = run_sensitivity_grid(
        bars,
        cfg,
        train_sessions=2,
        test_sessions=2,
        variants=("A", "B"),
        percentiles=(Decimal(80),),
        alphas=(Decimal("0.25"),),
        vol_mults=(Decimal("1.5"),),
        include_setup_ablation=True,
    )
    assert len(grid) == 6
    md = format_report_markdown(r1, grid)
    assert "Published decoder reference benchmark" in md
    assert "Sensitivity Grid" in md

    # Webhook JSON format & deterministic signal_id
    eng = EeClubV2Engine(cfg)
    last = None
    for b in bars[:25]:
        last = eng.step(b)
    assert last is not None
    payload = last.to_webhook_dict()
    assert payload["strategy"] == "EE-Club-v2.0"
    assert payload["signal_id"] == last.signal_id


def test_green_bottom_zone_stop_and_all_four_candle_patterns() -> None:
    from tantra_strategies.ee_club_v2.ee2_validate import validate_entry_bar

    d = date(2026, 12, 3)
    prev = _bar(d, 9, 20, "2480", "2482", "2474", "2475", 500)
    sma_v = Decimal("1000")

    # 1) Doji at support (tiny body <= 25% rng, lower_wick >= upper_wick, close > prev.close)
    b_doji = _bar(d, 9, 21, "2478", "2479", "2473", "2478.2", 3000)
    r_doji = validate_entry_bar(b_doji, prev, "LONG", sma_v, mode="doji")
    assert r_doji.passed and "doji" in r_doji.matched_rules

    # 2) Pinbar at support
    b_pin = _bar(d, 9, 21, "2478", "2480", "2471", "2479.5", 3000)
    r_pin = validate_entry_bar(b_pin, prev, "LONG", sma_v, mode="pinbar")
    assert r_pin.passed and "pinbar" in r_pin.matched_rules

    # 3) Engulfing green candle
    b_eng = _bar(d, 9, 21, "2473", "2484", "2472", "2483", 3000)
    r_eng = validate_entry_bar(b_eng, prev, "LONG", sma_v, mode="engulfing")
    assert r_eng.passed and "engulfing" in r_eng.matched_rules

    # 4) Bull sash candle inside/breaking zone (strong body >= 60% rng)
    b_sash = _bar(d, 9, 21, "2475", "2483", "2474.5", "2482.5", 3000)
    r_sash = validate_entry_bar(b_sash, prev, "LONG", sma_v, mode="bull_sash")
    assert r_sash.passed and "bull_sash" in r_sash.matched_rules

    # Green-zone bottom acts directly as Long stop-loss under zone_edge mode
    eng, d3 = _seed_two_days_and_open_day3(
        cfg=EeClubV2Config(
            symbol="NSE:RELIANCE-EQ",
            min_history_sessions=1,
            band_width_mode="fixed_points",
            fixed_band_points=Decimal("4"),
            zone_stop_mode="zone_edge",
        )
    )
    # Trigger inside S1 [2478, 2482] using bull sash -> stop MUST equal green-zone bottom 2478
    ev = eng.step(_bar(d3, 9, 21, "2478.2", "2481.8", "2478.1", "2481.5", 4000))
    assert ev.signal == "BUY_ENTRY"
    assert ev.zone == "S1"
    assert ev.stop == Decimal("2478")

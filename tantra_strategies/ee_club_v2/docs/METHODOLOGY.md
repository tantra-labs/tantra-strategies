# EE-Club-v2.0 Methodology & Ambiguity Register

This module is an educational reconstruction built strictly from public descriptions of EE-Club-v2.0 concepts (`Decimal`-only in Python; ATR/PD-range proxies in Pine Script v5). All signals fire strictly on confirmed bar closes (`barstate.isconfirmed` in Pine; completed `Bar` close in Python), with at most one open position at any time and zero averaging down.

## Design Invariants

1. **Zero Lookahead Causality**: M2 `P_up(m)` / `P_down(m)` quantiles for session `d` read solely completed sessions with `session_date < d` inside the trailing `N=120` window. M1 daily regime (`ATR(14, "D") / close("D") * 100`) uses exclusively completed prior daily sessions.
2. **Next-Bar Open Fills**: Setup triggers at bar `t` close queue a pending entry filled at bar `t+1` open (`entry_price = bar[t+1].open`).
3. **Strict Precedence & Conflict Suppression**:
   - `HALT > *_EXIT > PARTIAL_EXIT > TRAIL_UPDATE > BUY_ENTRY / SELL_ENTRY > NO_TRADE > NONE`
   - Simultaneous `LONG` and `SHORT` candidate qualification emits `NO_TRADE:CONFLICT` and suppresses both legs.
4. **No-Duplicate Zone Touch**: `S1` consumes the current band touch once triggered and unlocks only after price leaves the band (`low > Lt` for lower band; `high < Ub` for upper band).
5. **Selectable Unification (Zero Strategy Duplication)**: Variations (Blue Line `A–E`, Validation `engulfing/wick/body/any`, `enable_s5`, `skip_expiry`, `first_candle_zone_bias` filter `F10`) are exposed as config parameters rather than duplicated strategy classes.

## Ambiguity Register (Section 14)

| ID | Unknown | Implementation Decision | Confidence |
| --- | --- | --- | --- |
| A1 | "Magical Number" formula undisclosed | All 5 variants (`A` VWAP, `B` zone mid, `C` range mid, `D` blend `w*O+(1-w)*VWAP`, `E` VW median) implemented & swept | Low |
| A2 | Zone edges vs midpoints for BL Variant B | Defaults to `"midpoints"` `(U+L)/2`; `zone_reference="edges"` supported cleanly | Medium |
| A2b | Orange/Green bar thickness & separation | Narrow `"atr_1m"` default (`0.35 * ATR20_1m` half-width — few points tall) + strict non-overlap gap (`S2 < S1 < O < R1 < R2`, never overlapping); selectable `"fixed_points"` & `"pct_envelope"` (`alpha=0.04`) | High |
| A3 | Symmetric vs asymmetric zones | Defaults to symmetric `pct=80`, exposed separately via `up_percentile` / `down_percentile` | Medium |
| A4 | Recalculation frequency | Bar-by-bar at every confirmed 1-minute bar close | High |
| A5 | Exact validation candle & stop-loss definitions | All 4 patterns (`doji`, `pinbar`, `engulfing`, `bull_sash`) inside / breaking in / breaking out, selectable via `validation_mode`, defaulting to `any` (OR); zone boundary (`S1/S2.bottom` for Long, `R1/R2.top` for Short) acts directly as stop-loss via `zone_stop_mode="zone_edge"` | Med–High |
| A6 | Volume threshold | `volume > 1.5 * SMA(volume, 20)` parameterized via `vol_mult` and swept in grid | Low |
| A7 | 09:16 anchor `O` retained in 2.0? | Retained in Variant `D` (`w=0.3`) and optionally in bias score (`close > O`) + `F10` | Low |
| A8 | VWAP price basis | Typical price `(H + L + C) / 3` | High |
| A9 | Strike-zone role | `round(O, 50) ± n*50` levels plotted as context; `S5` disabled by default (`enable_s5=False`) | Medium |
| A10 | Expiry-day handling | Configurable `expiry_dates` / `force_expiry` + `skip_expiry` (`F9`), tested in both states | Low |
| A11 | Entry fill assumption | Next bar open default after confirmed bar close | Medium |
| A12 | Partial-exit schedule | 50% off at `T1` (+ stop to BE), 25% off at `T2` (+ BL/ATR trail), remaining 25% at `T3` | Low–Med |

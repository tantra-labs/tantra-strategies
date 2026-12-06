# 0003 — Trade Plan SDK (`plan_trade`, trade actions, presets)

**Status**: Phases 1–3 Implemented (2026-12-06); Phases 4–5 deferred to Wave 4 (`tantra.trade_plan` / `TradeManager` in `tantra-ffi`)

## 0. Executive Summary & Objective

Give strategy authors one call to turn a signal or `ChartPattern` into a sized, protected plan and a hook to react to managed stop/target actions:
`Strategy.plan_trade(...) -> TradePlanOutcome`. Canonical presets live in `tantra-core` and are exposed via `tantra.trade_plan` (zero duplicated TOMLs).
Roadmap: [root plan 0008](../../../docs/plans/0008-trade-signal-generator.md).

## 1. Completed (Phases 1–3)

- `StrategyContext.equity()` (`Decimal` mark-to-market equity), `OrderRequest.trigger_price`, `Strategy.partial_exit(...)`, `Strategy.on_trade_action(action)` routed via `_emit_stop_update`.
- `sdk/trade_plan.py`: `TradeAction`, `TradeActionKind`, `TradePlanOutcome`, `plan_trade(...)` with pure-`Decimal` fallback and `tantra.trade_plan` hook.
- `StopProtection` `activation_after_r` enforcement and `TrailMode` compat intact.

## 2. Remaining (Wave 4 — after `tantra-ffi` plan 0004 lands)

- **P4 Canonical Presets**: Consume canonical `{qullamaggie, ee_plus, atr_swing, pattern_breakout}` specs from `tantra.trade_plan` (`tantra-core` SSOT).
- **P5**: `SimulatedContext` delegates directly to the PyO3 Rust `TradeManager` (`on_entry_fill`, `on_bar`, `on_session_close`) so Python backtests match Rust backtest/live byte-for-byte.

# 0022 — Protocol-driven strategy composition (`ZoneExtractor` + `SignalDetector` + `TradePlan`) & `Mammoth-Footprint`

**Status**: open
**Filed**: 2026-12-24 · **Kind**: ddd / missing-feature · **Severity**: medium
**Needs**: `tantra-core` gap `0019`, `tantra-market` gap `0026`

## What's stubbed or hardcoded

- Existing strategies in `tantra_strategies/strategies/` (such as `elephant_edge.py` at 1,400+ lines) bundle zone extraction, indicator/midline state, candle validation, portfolio sizing, and stop/target state machines inside single concrete classes instead of composing small, reusable `Protocol`-typed components (`ZoneExtractor`, `SignalDetector`, `StopPolicy`, `TradePlan`, `PortfolioPort`).
- `Mammoth-Footprint` (`docs/research/mammoth-footprint-strategy.md`) is specified as a design doc and has no composable SDK implementation or runnable `catalog_steps/signal/mammoth_footprint/` entry yet.

## Why

Following `.agents/rules/interface-first-and-modularity.md` and `coding-and-ddd.md`, composing strategies from injected `@runtime_checkable Protocol` collaborators and pure-`Decimal` domain helpers (`sdk/trade_plan.py`, `sdk/sizing.py`, `sdk/portfolio.py`, `sdk/stop_protection.py`, and L2/L4 Rust primitives via `tantra_ffi`) keeps domain components small, unit-testable, and reusable across `SimulatedContext`, `LiveContext`, and `WheelSdkBridge` without `isinstance` checks or concrete leaks.

## How to close it

1. Define lightweight `@runtime_checkable Protocol` ports in `tantra_strategies/sdk/` for `ZoneBuilderPort`, `EquilibriumLinePort`, `CandleClassifierPort`, and `StopPolicyPort` (delegating to `tantra-market` / `tantra_ffi` primitives when available, with pure-`Decimal` parity fallback verified by golden vectors).
2. Wire trade sizing and partial scaling cleanly through existing `sdk/trade_plan.py` (`plan_trade`, `TradeAction`) + `sdk/portfolio.py` (`PortfolioPort`) + `sdk/sizing.py` (`risk_per_trade_qty`) so capital/lot math is never duplicated inside signal detectors.
3. Implement `MammothFootprintStrategy` via composition of those ports (Dynamic `Eq`, separated sweep-resilient zones, 4-pattern `Doji`/`Pinbar`/`Engulfing`/`Slash` entry & exit grammar, post-sweep retracement + conditional Zone-1 breakout, zone-edge / whole-zone SL with `Sweep-Shield`, `60/40` `E1/E2` + `3R/5R/7R` ladder) and register `catalog_steps/signal/mammoth_footprint/` in `registry.json`.

**Verification**: `ruff check . && ruff format --check .`, `mypy --strict`, `pytest -v` (component contract tests, `Mammoth-Footprint` truth tables, and `tests/test_import_graph.py`).

## Related

- Specification: `docs/research/mammoth-footprint-strategy.md`.
- Upstream: `tantra-core` gap `0019`, `tantra-market` gap `0026`; live parity remains tracked in `tantra-strategies` gap `0009`.

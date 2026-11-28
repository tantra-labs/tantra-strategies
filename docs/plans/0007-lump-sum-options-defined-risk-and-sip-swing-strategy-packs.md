# Plan 0007: Runnable Strategy Packs for Lump-Sum QVM Allocation, Defined-Risk Options & Monthly SIP/Swing Rotation

**Status**: Proposed (Planning-Only — No Code Landed)
**Date**: 2026-11-28
**Target Scope**: `tantra_strategies/sdk/`, `tantra_strategies/strategies/`, `manifests/strategies/`
**Master Plan**: [`docs/plans/0024-autonomous-portfolio-aware-verifiable-research-platform.md`](../../../docs/plans/0024-autonomous-portfolio-aware-verifiable-research-platform.md)

## 0. Executive Summary & Objective

Provide runnable, `Decimal`-pure, catalog-registered strategy and basket manifests in `tantra-strategies` that autonomous MCP/ACP agents discover and execute to verify Use Cases 1–3, while delegating sizing and fee helpers to the native `tantra` wheel (`tantra-ffi` plan `0006` + `gap 0011`).

## 1. Context & Gaps Covered

- [`docs/gaps/0019-portfolio-aware-sip-swing-and-small-cap-options-templates.md`](../gaps/0019-portfolio-aware-sip-swing-and-small-cap-options-templates.md)
- Coordinates with [`docs/gaps/0011-sizing-and-helper-duplication.md`](../gaps/0011-sizing-and-helper-duplication.md)

## 2. Component Specifications & Phases

1. **SDK `on_cashflow` & Portfolio Baseline Hook**: Extend `StrategyContext` with `on_cashflow(event: CashFlowEvent)` and read-only `initial_holdings` / `sector_caps` so recurring savings strategies run identically in Python `SimulatedContext` (`tantra.paper` backend) and Rust `tantra-runtime-backtest`.
2. **Three Canonical Catalog Strategy Packs (`manifests/strategies/registry.json`)**:
   - `allocation.qvm_diversified_lumpsum` (**UC1 — ₹1,00,000**): QVM + regime filter + `Hrp`/`GroupBounds` discrete equity/ETF basket avoiding overweight caller sectors.
   - `options.defined_risk_vertical_spread` (**UC2 — ₹10,000**): Capital-capped debit/bull-call/bear-put spread selector enforcing `OptionsSuitabilityGate` before emitting buy-protective-leg-first orders, paired with `allocation.liquid_index_etf_fallback` when `₹10,000` fails lot/fee-drag suitability.
   - `basket.monthly_sip_swing_core_satellite` (**UC3 — ₹10,000/mo × 24m**): Combines a low-cost core diversified ETF/equity sleeve (70% default) with a regime-gated swing rotation sleeve (30% default, e.g., `adr_pct` / `chandelier_exit` leaders) funded by monthly `CashFlowSchedule` inflows.

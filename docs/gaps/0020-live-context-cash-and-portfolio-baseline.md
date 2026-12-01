# 0020 — `LiveContext` cash and portfolio baseline unwired; UC1–UC3 have no catalog-step twins

**Status**: open
**Severity**: medium
**Filed**: 2026-12-01 · **Plan**: [`0007`](../plans/0007-lump-sum-options-defined-risk-and-sip-swing-strategy-packs.md) (root `0024` Phase 3)

## What's stubbed

1. `LiveContext.cash()` and `LiveContext.portfolio_baseline()` raise `PortfolioUnavailable`.
   `SimulatedContext` tracks cash and takes a seeded `PortfolioBaseline`, so the UC1–UC3
   strategies run in simulation only.
2. `QvmDiversifiedLumpSum`, `DefinedRiskVerticalSpread` and `MonthlySipSwingCoreSatellite`
   are registered as `manifests/strategies/*.toml` (SDK surface) but have no
   `catalog_steps/` wheel twins or `registry.json` entries, because the wheel `Strategy`
   has no `on_cashflow` hook or portfolio baseline (`tantra-ffi/docs/gaps/0013`).
3. `QvmDiversifiedLumpSum` ranks by caller-supplied `factor_scores`, falling back to
   momentum, until the QVM screen lands (`tantra-data/docs/plans/0008-screen-dsl-catalog-qvm.md`).

## How to close it

1. Back `LiveContext.cash()` / `portfolio_baseline()` with the `tantra.client` portfolio
   methods (`/api/v2/portfolios`, tantra-ffi plan `0006`) through an injected port, and
   raise `PortfolioUnavailable` only when no port is wired.
2. Once `tantra-ffi/docs/gaps/0013` closes, add the three `catalog_steps/` twins and
   their `registry.json` entries.

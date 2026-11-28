# 0019 — Missing catalog strategy manifests for portfolio-aware ₹1L lump-sum, ₹10k defined-risk options, and ₹10k/mo SIP+swing rotation

**Status**: open
**Plan**: [`0007`](../plans/0007-lump-sum-options-defined-risk-and-sip-swing-strategy-packs.md) (root [`0024`](../../../docs/plans/0024-autonomous-portfolio-aware-verifiable-research-platform.md))

## What's missing

`manifests/strategies/registry.json` currently provides `equal_weight`, `alpha30_factor`, `elephant_edge_v3`, and `orb15`, **but has no runnable, catalog-discoverable manifests for**:
1. Portfolio-aware lump-sum QVM + sector-capped discrete allocation (`UC1`).
2. Small-capital (`₹10,000`) defined-risk vertical option spreads with `OptionsSuitabilityGate` refusal/fallback (`UC2`).
3. Scheduled monthly cash-flow (`on_cashflow`) core-diversifier + swing-satellite rotation (`UC3`).

## Why

Existing catalog steps were built for single-symbol intraday (`EE+`/`ORB15`) or fixed-capital factor runs (`alpha30_factor`) prior to `CashFlowSchedule` and `PortfolioImpactDelta`.

## How to close it

1. Add `on_cashflow` and `initial_holdings`/`sector_caps` context hooks to `tantra_strategies.sdk`, delegating position sizing to `tantra.sizing` (`gap 0011`).
2. Ship and register `qvm_diversified_lumpsum`, `defined_risk_vertical_spread`, and `monthly_sip_swing_core_satellite` in `manifests/strategies/`, verified with `pytest`, `hypothesis`, `basedpyright`, and `tools/validate_catalog.py`.

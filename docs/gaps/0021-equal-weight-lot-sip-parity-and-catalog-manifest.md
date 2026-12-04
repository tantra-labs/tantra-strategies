# Gap 0021: `EqualWeightLotSip` Strategy Parity (`ignore_unaffordable`, Calendar Cadences, Post-SIP Rebalance) and Catalog Step Manifest

- **Severity**: medium
- **Status**: open
- **Area**: `tantra_strategies/strategies/equal_weight.py`, `tantra_strategies/sdk/sizing.py`, `catalog_steps/portfolio/`
- **Related**: `tantra-core` gap `0014`, `tantra-ledger` gap `0027`, `tantra-runtime` gap `0056`, `tantra-ui-web` gap `0093`

## Problem

The reference dynamic lot-SIP simulation in `tantra-examples/tantra_examples/ewr/lot_sip.py` (`10_alpha30_lot_sip_backtest.py`) supports capabilities that have not yet been promoted into `tantra_strategies.strategies.equal_weight.EqualWeightLotSip` or packaged in `catalog_steps/portfolio/`:

1. **`ignore_unaffordable` First-SIP Pruning**: `EqualWeightLotSip` (`strategies/equal_weight.py`) does not expose `ignore_unaffordable = Parameter(default=False)` to permanently drop symbols whose Day-1 share price exceeds `(cash + first_sip) / N`.
2. **Calendar Period Cadences vs Bar-Count Cadence**: `EqualWeightLotSip` uses a fixed bar counter (`rebalance_period = Parameter(default=21)`) rather than calendar-anchored period specs (`1w`, `2w`, `3w`, `1m`, `2m`, `3m`, `Nd`) rolled onto trading sessions.
3. **`no_of_sip`, `sip_duration`, and `rebalance_after_sip`**: Missing installment count / SIP window caps with automatic transition to cashless (`lots = 0`) equal-weight rebalancing after the SIP phase ends.
4. **Missing Runnable Catalog Step**: `catalog_steps/portfolio/` contains `equal_weight`, `monthly_sip_swing_core_satellite`, and `qvm_diversified_lumpsum`, plus `catalog_steps/signal/alpha30_factor`, but no `catalog_steps/portfolio/alpha30_equal_weight_lot_sip/` manifest registered in `registry.json` for runtime/UI discovery.

## Required Changes

1. Lift `prune_unaffordable_first_sip` and calendar-period session scheduling into `tantra_strategies.sdk.sizing` / `sdk.clock` (pure `Decimal`, zero-float).
2. Add `ignore_unaffordable`, `sip_period`, `no_of_sip`, and `rebalance_after_sip` `Parameter` declarations to `EqualWeightLotSip` (validated once gap `0012` lands).
3. Add `catalog_steps/portfolio/alpha30_equal_weight_lot_sip/{step.toml,config.toml,strategy.py}` and register it in `catalog_steps/registry.json` with deterministic parity tests against `10_alpha30_lot_sip_backtest.py`.

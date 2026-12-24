# Gap Index — `tantra-strategies`

Per workspace rule `.agents/rules/gap-tracking.md`:
- **Gaps** (`docs/gaps/XXXX-*.md`): individual missing features, stubs, or
  cross-repo dependencies.
- **Plans** (`docs/plans/XXXX-*.md`): collections of gaps.
- Numbering is per-repo, sequential, never reused.

Dismantled from the former `docs/roadmap/` directory: every completed milestone
now lives in [`docs/design/`](../design/architecture.md) +
[`docs/design/implementation-record.md`](../design/implementation-record.md);
the remaining future work is enumerated below.

## Open Gaps

| # | Title | Plan |
|---|---|---|
| [0022](0022-composable-mammoth-footprint-and-trade-plan-wiring.md) | Protocol-driven strategy composition (`ZoneExtractor` + `SignalDetector` + `TradePlan`) & `Mammoth-Footprint` | root [0027](../../../docs/plans/0027-backlog-burn-down.md) step 42 |
| [0009](0009-live-context-parity.md) | Narrowed (`c81cdba`): partial fills, order events, cancel/open_orders/resync and advisory bridges done; remaining resting stops, real gateway (runtime 0055), host fills, bridge simulator | [0006](../plans/README.md#implemented-plans) |

## Closed Gaps

| # | Title | Closed In |
|---|-------|-----------|
| 0021 | `EqualWeightLotSip` lacks `ignore_unaffordable`, calendar period cadences, `no_of_sip`/`sip_duration_days`/`rebalance_after_sip`, and runnable `alpha30_equal_weight_lot_sip` catalog step — lifted `prune_unaffordable_first_sip` & `periodic_sessions`, added full cadence/cap/pruning parity to `EqualWeightLotSip`, and registered `catalog_steps/portfolio/alpha30_equal_weight_lot_sip` (`tests/strategies/test_equal_weight_lot_sip_parity.py`) | 2026-12-06 |
| 0018 | `SimulatedContext` filled at close without tick rounding, fees or slippage — added `InstrumentSpec` tick rounding, `fill_cost_fn` statutory/brokerage cost deduction, `slippage_bps`, `total_fees`, and explicit logic-test docstring (`tests/sdk/test_simulated_fill_model.py`) | 2026-12-06 |
| 0017 | Dependency pins and wheel version contract — added compatible-release bounds (`tantra~=0.1.0`, `pydantic>=2.0.0,<3`, `tantra-data~=0.1.0`), `constraints.txt`, typed `WheelHost`/`WheelBar`/`WheelInstrument` protocols, and real wheel host contract test (`tests/test_packaging_and_wheel_contract.py`) | 2026-12-06 |
| 0016 | Manifests/catalog not packaged; no `py.typed` — mirrored `registry.json`, `manifests/`, `schema/`, `catalog_steps/` under `tantra_strategies/_data/` via `importlib.resources`, added `py.typed` to both packages, and exposed `tantra-validate-manifests` console script (`tantra_strategies/manifest/validate.py`, `tests/test_packaging_and_wheel_contract.py`) | 2026-12-06 |
| 0015 | Promotion evidence not bound to code, params or data snapshot — added `code_digest`, `params_digest`, `data_snapshot`, `result_digest`, `seed`, `tantra_version`, `tantra_strategies_version`, injected `clock` to `promote()`, and fail-closed `verify_promotion_evidence()` (`tests/manifests/test_promotion_digests.py`) | 2026-12-06 |
| 0014 | Library provenance and licence labelling — added `license_spdx`, `attribution`, `commercial_use` and `Entry.entry_version`, surfaced provenance in `OverlayScene.metadata` and MCP `describe`, shipped `LICENSE`/`NOTICE`/`THIRD_PARTY_NOTICES.md`, derived MCP version from `PACKAGE_VERSION` (`tests/library/test_provenance_and_r1_r3.py`) | 2026-12-06 |
| 0013 | Import cycle between `tantra_strategies.sdk` and `tantra_library` — broke `catalog.py` cycle via direct submodule import and added AST import-graph DAG & cycle-free verification (`tests/test_import_graph.py`) | 2026-12-06 |
| 0012 | `Parameter` untyped/unvalidated; unknown overrides and floats accepted — added `kind`/`choices` validation, unknown override rejection, strict float ban on `Bar`/`OrderRequest`, and `Parameter(default=...)` on `ElephantEdgeStrategy`/`Orb15Strategy` (`tests/sdk/test_parameter_strict.py`) | 2026-12-06 |
| 0010 | `OrderRequest` had no client order id; `SIM-n` counters — deterministic UUIDv5 `client_order_id` from `(strategy_id, instrument, ts, intent_seq)` on `OrderRequest`/`OrderEvent`, per-`(instrument, ts)` sequence, bounded `RecentOrderIds` making a resubmit a no-op in `SimulatedContext`/`LiveContext` (mismatched reuse raises), `SIM-{client_order_id}` sim ids; `algo_id` stays runtime-injected (`tests/sdk/test_client_order_ids.py`) | 2026-12-02 (`93cc923`) |
| 0020 | `LiveContext` cash/portfolio baseline unwired; UC1–UC3 lacked catalog-step twins — `PortfolioPort` / `RuntimePortfolioPort` (`tantra.client.portfolio_summary`), `BasketWheelSdkBridge`, three `catalog_steps` twins + `registry.json` (wheel side tantra-ffi `e609f07`, runner tantra-examples `72f5248`). QVM factor-score fallback stays cited against tantra-data plan 0008 | 2026-12-01 (`4e54987`) |
| 0011 | Duplicated sizing, percentile and IST helpers across strategies — `sdk/sizing.risk_per_trade_qty`, `sdk/clock` (`IST`/`to_ist`), shared `nearest_rank_percentile`; golden + `tantra.sizing.risk_budget` parity vector | 2026-12-01 (`7351573`) |
| 0019 | Missing catalog strategy manifests for portfolio-aware ₹1L lump-sum, ₹10k defined-risk options, and ₹10k/mo SIP+swing rotation — SDK `on_cashflow`/`PortfolioBaseline` + three strategies and manifests (plan 0007); follow-up gap 0020 | 2026-12-01 (`cccff4e`) |
| 0008 | Predictive Range recipe exits filled at bar close — SDK STOP_MARKET + OCO `Strategy.bracket`, `SimulatedContext` intrabar stop/target fills (gap-through at open, stop wins ties) | 2026-11-20 |
| 0007 | `signal.alpha30_factor` step manifest is declarative-only (validated, not runnable) — runnable catalog strategies `equal_weight` + `alpha30_factor` (SDK `Strategy` subclasses + harness-loader `strategy.py`/`config.toml`/`step.toml` in the loader layout, registered in `registry.json`); un-skips tantra-examples `test_07_alpha30_backtest.py` (T17.6) | 2026-11-17 |
| 0001 | `Strategy.on_tick` declared but never dispatched — `Tick` model + `Strategy.run_ticks` / `SimulatedContext.run_ticks` / `LiveContext.run_ticks` dispatch (T8.1) | 2026-11-14 |
| 0002 | No live/feed-backed `StrategyContext` in-repo (only `SimulatedContext`) — `LiveContext` + `MarketDataFeed`/`ExecutionGateway` seams in `sdk/live.py`, sim/live parity tests (T8.2) | 2026-11-14 |
| 0003 | Catalog `step.toml` is declarative-only — in-repo executor `tools/run_step.py` proves every step runs deterministically on `SimulatedContext` (T8.3) | 2026-11-14 |
| 0004 | No `BasketManifest`-driven run loop in-repo — `basket_run.run_basket` resolves members, sizes by `optimize_allocations`, enforces the `RiskBudget` (T8.4) | 2026-11-14 |
| 0005 | Basket `RiskBudget` is a Phase-1 simple cap; no allocation optimizer — `optimize_allocations` cap math + run-loop enforcement; full `tantra-ledger-allocation` optimizer remains cross-repo (T8.5) | 2026-11-14 |
| 0006 | SDK has no stop-loss/trailing-stop primitive and no level-map/options context surface | 2026-11-14 (plan 0001 §7): `sdk/stop_protection.py` + `sdk/levels.py` + `Strategy.stop_loss`/`trail_stop`/`on_stop_update` + `StrategyContext.level_map`/`options_snapshot` with seedable `SimulatedContext` stores; honest `LevelsUnavailable`/`OptionsUnavailable` degradation citing market 0005 / data 0016 |

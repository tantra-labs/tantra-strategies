# Plans Index — `tantra-strategies`

Per workspace rule `.agents/rules/gap-tracking.md`:
- Gaps are individual features (`docs/gaps/XXXX-*.md`).
- Plans are collections of gaps (`docs/plans/XXXX-*.md`).
- When implemented, plan documents are cleaned up from `docs/plans/` and
  recorded in this index.

Dismantled from the former `docs/roadmap/` directory: completed migration
milestones live in [`docs/design/implementation-record.md`](../design/implementation-record.md)
and open gaps in [`docs/gaps/README.md`](../gaps/README.md).

## Active Plans

| # | Title | Target Scope | Status |
|---|---|---|--- |
| [0003](0003-trade-plan-sdk.md) | Trade Plan SDK (`plan_trade`, trade actions, presets) | `tantra-strategies` SDK | Phases 1–3 implemented (`ctx.equity()`, `trigger_price`, `partial_exit()`, `on_trade_action`, `plan_trade`); Phases 4–5 deferred to Wave 4 (`tantra.trade_plan` / `TradeManager` in `tantra-ffi`) |
| [0006](0006-design-review-2026-11.md) | Design review (2026-11): live-context parity, idempotent orders & packaged library contracts | `tantra-strategies` SDK + `tantra_library` | Gaps `0010`–`0018` + R1–R3 implemented; narrowed to gap [`0009`](../gaps/0009-live-context-parity.md) (Wave 4 `tantra-runtime` `0055` / `tantra-ffi`) |

## Implemented Plans

| # | Title | Target Scope | Implemented In |
|---|-------|--------------|----------------|
| 0002 | Universe, Classification & Screen Context for Strategies (`StrategyContext.universe/classification/screen`, `on_rebalance`) | `tantra-strategies` SDK + `manifest/basket.py` | Implemented 2026-12-06: `sdk/universe.py` DTOs & fail-closed errors, `StrategyContext`/`SimulatedContext` `universe`/`classification`/`screen` & `seed_*`, `Strategy.on_rebalance`, `BasketManifest.UniverseSelector` (`tests/sdk/test_context_universe.py`) |
| 0007 | Runnable Strategy Packs for Lump-Sum QVM Allocation, ₹10k Defined-Risk Options & Monthly SIP/Swing Rotation (`on_cashflow`) | `tantra_strategies/sdk/`, `tantra_strategies/strategies/`, `manifests/strategies/` | `cccff4e` (2026-12-01): `QvmDiversifiedLumpSum`, `DefinedRiskVerticalSpread`, `MonthlySipSwingCoreSatellite` + SDK cash-flow/baseline hooks; gap 0019 closed; follow-up gap 0020 closed in `4e54987` (live context port + wheel catalog twins) |
| 0005 (T22.1–T22.5) | Concept & Indicator Library (`tantra_library`), Predictive Range Recipes and Library MCP Server | `tantra_library/`, `tantra_strategies/strategies/predictive_ranges.py`, `tantra-library-mcp` | Implemented 2026-11-20 — commits `cb7efbb`, `24c8aa3`, `86c6b63`, `2487490`, `4eef653`; root plan 0016 (downstream wiring completed in `tantra-runtime` plan 0010, `tantra-agent` plan 0017, `tantra-ui-web` plan 0017; optional Rust port deferred in `tantra-market` plan 0005). Plan file cleaned up from `docs/plans/`. |
| 0004 (T21.2) | Multi-Horizon Strategy SDK Primitives, Generalized `ElephantEdgeStrategy` (`EE+` v3), `Orb15Strategy` & `OverlayScene` Wire Parity | `tantra_strategies/sdk/{scene,primitives}.py`, `tantra_strategies/strategies/{elephant_edge,orb15}.py`, `catalog_steps/signal/elephant_edge_v3/`, `registry.json` | Implemented 2026-11-20 — Phase 2 (`Track T21.2`) of [Root Plan 0015](../../../docs/plans/0015-elephant-edge-outer-buffer-strategy-and-agent-workbench.md): added pure-`Decimal` 6-layer `OverlayScene` / `OverlaySceneEmitter` matching `tantra-ui-charts::scene`, composable `SessionClock`, `ZoneExtractor` (`ElephantZonesExtractor`, `Orb15ZoneExtractor`), `StopExitPolicy` (`OuterBufferStopPolicy`), and `HedgeOverlayPolicy`; generalized `ElephantEdgeStrategy` across `horizon_mode` (`intraday` \| `weekly_expiry` \| `monthly_expiry` \| `commodity_cycle`), `entry_trigger_mode` (`all` \| `rejection_wick` \| `zone_touch_close`), `sl_mode` (`tight_center` \| `outer_edge` \| `outer_atr_buffer` \| `percentile_shield`), `hedge_mode`, and `asset_class`; added second consumer `Orb15Strategy`; registered runnable `elephant_edge_v3` catalog step; verified across Index (`NSE:NIFTY50-INDEX`), F&O equity (`NSE:RELIANCE-EQ`), and MCX commodity (`MCX:GOLD` / `MCX:CRUDEOIL`) fixtures (`pytest -q`, `ruff`, `mypy`, `validate_catalog.py` green; legacy `catalog/` migrated into `manifests/strategies/` on 2026-11-20). |
| 0001 (EE+) | Elephant Edge (EE+) Intraday Strategy — level map, buy/sell signals, SL/TSL, positioning (with Order Blocks & OI/gamma confluence) | `tantra-strategies/strategies/elephant_edge.py` | Closed 2026-11-17 (T12.4, `adcb8d9`): `ElephantEdgeStrategy` with declarative `Parameter`s — session level-map (`_build_level_map` + price-action fallback), 0–4 confluence scoring (OI walls / PDH-PDL / gamma / OB / mid-month gate), signal generation (`SignalKind` Breakout/Reversal/Retest + Plus-Two confirmation + ΔOI trap gate), SL/TSL/R-multiple management (3R partial + breakeven, 5R runner, 6-candle time-stop, ATR/swing trail → `StopUpdate`s), `PositionIntent` positioning (lot rounding, caps, alternate mode), square-off. Tests `tests/strategies/test_elephant_edge_{levels,signals,stops,positioning}.py` (35) + `tests/integration/test_elephant_edge_sim.py`; full suite 218 passed. SDK prerequisite (gap 0006) shipped 2026-11-14. |
| 0001 | Versioned Strategy Manifests & Basket Strategies | `tantra-strategies` | Implemented in commit `207a70c` (`StrategyManifest`, `BasketManifest`, promotion workflow) |

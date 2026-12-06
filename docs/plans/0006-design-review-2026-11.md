# 0006 — Tantra-strategies design review (2026-11): live-context parity, idempotent orders & packaged library contracts

**Status**: Narrowed to Gap 0009 (2026-12-06); Gaps `0010`–`0018` and R1–R3 closed
**Scope**: `tantra-strategies` · **Umbrella**: root `docs/plans/0021-workspace-design-review-2026-11.md`

## Completed

- Gaps `0010` (`client_order_id`), `0011` (`sdk/sizing`, `sdk/clock`), `0012` (typed `Parameter`, float ban), `0013` (import DAG & cycle-free test), `0014` (SPDX provenance, `LICENSE`/`NOTICE`/`THIRD_PARTY_NOTICES.md`, `OverlayScene.metadata`), `0015` (digest-bound `PromotionRecord` + `clock` injection), `0016` (`_data/` packaging, `py.typed`, `tantra-validate-manifests`), `0017` (pins, `constraints.txt`, typed `WheelHost` contract), `0018` (`SimulatedContext` tick/cost/slippage fill model).
- Plan items R1 (MCP protocol validation, cancellation & per-call deadlines), R2 (`ManifestError` + `issubclass(..., Strategy)` check), R3 (memoised `default_registry()`, golden `library_registry.json`, recipe cross-check).

## Remaining (Wave 4)

- [0009](../gaps/0009-live-context-parity.md): Resting stops (`submit_stop`/`replace`), real host gateway (`tantra-runtime` `0055` / `tantra-ffi`), host-driven fills, and retiring private simulator in `WheelSdkBridge`.

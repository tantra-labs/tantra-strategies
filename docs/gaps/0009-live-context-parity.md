# 0009 — Wheel bridge and LiveContext break research/live parity (private simulator, no fill events, no cancel/resync)

**Status**: open (narrowed 2026-12-03)
**Filed**: 2026-11-23 — workspace design review (root plan 0021) · **Kind**: design-flaw · **Severity**: high
**Plan**: [0006](../plans/0006-design-review-2026-11.md)

## Done (`c81cdba`, root gap 0013)

- `LiveContext` handles PARTIAL fills, dispatches late order events (`drain_events` / `poll_events`), and gained `cancel` / `open_orders` / `resync` through optional gateway protocols.
- Wheel bridges refuse to start unless `advisory=True`.

## What's stubbed or hardcoded

- Resting stops (`submit_stop` / `replace`) do not exist at the broker; stop legs still live inside the Python simulator.
- No gateway implements `cancel` / `open_orders` / `positions` / `drain_events` (provider side: `tantra-runtime/docs/gaps/0055-live-order-gateway-for-python-strategies.md`).
- Fills are not host-driven, so `advisory` cannot be dropped.
- `WheelSdkBridge` still builds a private `SimulatedContext` simulator.

## Why

A bracketed strategy (Elephant Edge, ORB-15, Predictive Range) has its stop evaluated in Python against a simulated fill. In paper or live the host fills at a different price and the stop is not resident at the broker; if the process dies the position is unprotected, and the strategy's internal `StopProtection` state diverges from the real position. Partial fills (slicer/TWAP strategies in `tantra_strategies/strategies/execution.py`) are silently lost, and after a reconnect the strategy trades on a stale position. Violates the non-bypassable risk-gate intent of `.agents/rules/security-and-secrets.md` (untrusted strategy output must reach the gate) and research-live parity.

## How to close it

1. Add `submit_stop` / `replace` to the context protocol and `WheelHost` so resting stops go to the exchange or paper engine.
2. Implement a real gateway (cancel / open_orders / positions / drain_events) in `tantra-runtime` / `tantra-ffi` (runtime gap 0055).
3. Deliver fills from the host so `advisory` can be dropped.
4. Delete the private simulator in `WheelSdkBridge`.

**Verification**: parity test in `tests/integration/` running one bar fixture through `SimulatedContext` and through the `tantra-exec-paper` backed host, comparing the order/fill trace as a golden vector; contract tests running one suite against `SimulatedContext` and `LiveContext` with a fake gateway; `ruff check .`, `mypy --strict`, `pytest -q tests/`.

## Related

- Root gap 0013 (single shared risk gate; Python strategy paths must not bypass it).
- Closed gap 0002 (seam only) and closed gap 0008 (SDK stops); root plan 0019 P4.5 (model unification) is related but does not cover this.
- Provider side: `tantra-runtime` `PythonStrategyActor` host contract and `tantra-ffi`.

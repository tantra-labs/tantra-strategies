# tantra-strategies (L6)
Canonical Python strategy catalog (default home for new indicator/strategy work): ported StockSharp strategies (market making, arbitrage, TWAP/VWAP slicers, Turtle, risk parity) on the `tantra.Strategy` SDK.

## Invariants
- Tunables are declarative `Parameter(default=..., min=..., max=..., step=...)`.
- Same class runs on historical Parquet and live feeds (research-live parity); lifecycle hooks `on_start/on_bar/on_tick/on_order_event/on_stop`.
- `decimal.Decimal` for prices, stops, quantities.
- Tests only in `tests/`; red-green-refactor per strategy.

## Required skills & rules
- Skills: `simplify`, `code-review` (reviewer pass after non-trivial implementation).
- Rules (auto-load on matching files): testing-and-verification, coding-and-ddd (Decimal from strings, never floats), interface-first-and-modularity; plus gap-tracking/handoff-hygiene when touching `docs/{gaps,plans}` or `.agents/HANDOFF.md`.

## Verify
`ruff check . && ruff format --check . && mypy --strict && pytest -v`

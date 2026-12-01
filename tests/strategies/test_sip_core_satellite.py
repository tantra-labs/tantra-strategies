"""MonthlySipSwingCoreSatellite (UC3): SIP core + chandelier-guarded satellite sleeve."""

from __future__ import annotations

import datetime
from datetime import UTC, timedelta
from datetime import datetime as dt
from decimal import Decimal
from typing import Any

from tantra_strategies import Bar, OrderSide, SimulatedContext
from tantra_strategies.sdk import PortfolioBaseline, cashflow_events_from_schedule
from tantra_strategies.strategies import MonthlySipSwingCoreSatellite

REGIME = "NSE:NIFTY50-INDEX"
CORE = ["NSE:NIFTYBEES-EQ", "NSE:JUNIORBEES-EQ"]
SATS = ["NSE:RELIANCE-EQ", "NSE:TCS-EQ", "NSE:HDFCBANK-EQ", "NSE:INFY-EQ"]
DAYS = 760
# (base, daily slope, intraday range percent)
SPEC = {
    REGIME: (1000, "0.5", 1),
    "NSE:NIFTYBEES-EQ": (250, "0.1", 1),
    "NSE:JUNIORBEES-EQ": (600, "0.2", 1),
    "NSE:RELIANCE-EQ": (1200, "0.8", 4),
    "NSE:TCS-EQ": (3000, "1.0", 3),
    "NSE:HDFCBANK-EQ": (1500, "0.6", 2),
    "NSE:INFY-EQ": (1400, "0.7", 1),
}


def _schedule() -> dict[str, Any]:
    def money(v: int) -> dict[str, str]:
        return {"amount": str(v), "currency": "Inr"}

    return {
        "initial_capital": money(0),
        "periodic_amount": money(10_000),
        "cadence": {"kind": "monthly_ist_day", "day": 5},
        "installments": 24,
        "start_date_ist": "2026-01-05",
    }


def _bars(crash: str | None = None) -> list[Bar]:
    start = dt(2026, 1, 1, tzinfo=UTC)
    bars: list[Bar] = []
    for day in range(DAYS):
        for name, (base, slope, rng) in SPEC.items():
            close = Decimal(base) + Decimal(slope) * day + Decimal((day * 7) % 5)
            if name == crash and day >= DAYS - 8:
                close = close * Decimal("0.6")
            half = close * Decimal(rng) / Decimal(200)
            bars.append(
                Bar(
                    instrument=name,
                    ts=start + timedelta(days=day),
                    open=close,
                    high=close + half,
                    low=close - half,
                    close=close,
                )
            )
    return bars


class _Probe(MonthlySipSwingCoreSatellite):
    min_cash = Decimal(0)

    def on_bar(self, bar: Bar) -> None:
        super().on_bar(bar)
        self.min_cash = min(self.min_cash, self.cash())

    def on_cashflow(self, event: Any) -> None:
        super().on_cashflow(event)
        self.min_cash = min(self.min_cash, self.cash())


def _run(
    baseline: PortfolioBaseline | None = None, crash: str | None = None, **overrides: object
) -> tuple[_Probe, SimulatedContext]:
    ctx = SimulatedContext()
    if baseline is not None:
        ctx.seed_portfolio_baseline(baseline)
    strategy = _Probe(**overrides)
    strategy.run(ctx, _bars(crash), cashflows=cashflow_events_from_schedule(_schedule()))
    return strategy, ctx


def _spent(ctx: SimulatedContext, names: list[str]) -> Decimal:
    return sum(
        (
            e.filled_quantity * (e.price or Decimal(0))
            for e in ctx.events
            if e.instrument in names and e.side is OrderSide.BUY
        ),
        Decimal(0),
    )


def test_24_installments_and_total_contributed() -> None:
    strategy, _ = _run()
    assert len(strategy.contributions) == 24
    assert sum((a for _, a in strategy.contributions), Decimal(0)) == Decimal(240_000)
    assert strategy.contributions[0][0] == datetime.date(2026, 1, 5)


def test_core_share_and_cash_never_negative() -> None:
    strategy, ctx = _run()
    core_spent = _spent(ctx, CORE)
    assert core_spent >= Decimal("0.60") * Decimal(240_000)
    assert core_spent <= Decimal("0.70") * Decimal(240_000)
    assert strategy.min_cash >= 0
    assert ctx.cash() >= 0
    assert _spent(ctx, SATS) > 0  # bullish regime funds the satellite sleeve


def test_satellite_exits_on_chandelier_break() -> None:
    strategy, ctx = _run(crash="NSE:RELIANCE-EQ")
    rel_sells = [
        o for o in ctx.orders if o.instrument == "NSE:RELIANCE-EQ" and o.side is OrderSide.SELL
    ]
    assert rel_sells, "RELIANCE should be sold when it breaks its chandelier stop"
    assert ctx.position("NSE:RELIANCE-EQ") == 0
    assert strategy.min_cash >= 0


def test_xirr_returns_decimal() -> None:
    strategy, ctx = _run()
    bars = _bars()
    last = {b.instrument: b.close for b in bars}
    terminal = strategy.portfolio_value(last) + ctx.cash()
    assert terminal > Decimal(240_000)
    result = strategy.xirr(datetime.date(2028, 1, 31), terminal)
    assert isinstance(result, Decimal)
    assert result > 0


def test_baseline_it_overweight_blocks_it_satellites() -> None:
    baseline = PortfolioBaseline(
        holdings_value={"NSE:WIPRO-EQ": Decimal(2_000_000)}, sectors={"NSE:WIPRO-EQ": "IT"}
    )
    _, ctx = _run(baseline)
    assert ctx.position("NSE:TCS-EQ") == 0
    assert ctx.position("NSE:INFY-EQ") == 0
    assert _spent(ctx, CORE) > 0

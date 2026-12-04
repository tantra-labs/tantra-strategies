"""Root plan 0024 UC1/UC2/UC3 catalog twins run through the wheel portfolio backtest."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("tantra")
pytest.importorskip("tantra_examples")

from tantra.bar import Bar as WheelBar
from tantra.funding import cashflows_from_schedule
from tantra.instrument import InstrumentId
from tantra_examples.backtest import run_portfolio_backtest
from tantra_examples.synthetic import session_ts

START = dt.date(2026, 1, 5)  # a Monday


def _sessions(n: int) -> list[dt.date]:
    days: list[dt.date] = []
    day = START
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def _bars(instruments: dict[str, int], n: int) -> list[WheelBar]:
    """Deterministic daily bars; value is the base price, slope grows per instrument."""
    out: list[WheelBar] = []
    for i, day in enumerate(_sessions(n)):
        for k, (instrument, base) in enumerate(instruments.items()):
            exchange, symbol = instrument.split(":", 1)
            price = Decimal(base) + Decimal(i) * Decimal(k + 1) / 10
            out.append(
                WheelBar(
                    InstrumentId(symbol, exchange),
                    session_ts(day),
                    price,
                    price,
                    price,
                    price,
                    Decimal(1000),
                )
            )
    return out


def _twin(module_dir: str, cls_name: str, params: dict[str, Any]) -> Any:
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent.parent
    path = root / "catalog_steps" / module_dir / "strategy.py"
    spec = importlib.util.spec_from_file_location(f"_twin_{cls_name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    step = getattr(module, cls_name)(SimpleNamespace(params=params))
    # tests explicitly acknowledge the bridge is advisory (private simulator; gap 0009)
    step._bridge._advisory = True
    return step


def test_uc1_qvm_lumpsum_buys_within_capital() -> None:
    names = ["INFY", "TCS", "HDFCBANK", "ICICIBANK", "RELIANCE", "ITC", "LT", "SUNPHARMA"]
    universe = {f"NSE:{n}-EQ": 100 + 10 * i for i, n in enumerate(names)}
    universe["NSE:NIFTY50-INDEX"] = 1000
    strategy = _twin(
        "portfolio/qvm_diversified_lumpsum",
        "QvmDiversifiedLumpsumStep",
        {"lookback": 5, "regime_period": 5},
    )
    sessions = _sessions(20)
    run = run_portfolio_backtest(
        strategy,
        _bars(universe, 20),
        test_start=sessions[0],
        test_end=sessions[-1],
        capital_minor=100000_00,
    )
    buys = [f for f in run.fills if f.side == "buy"]
    assert buys
    assert sum(f.quantity * f.price for f in buys) <= Decimal(100_000)


def test_uc3_sip_buys_only_after_first_deposit() -> None:
    universe = {
        "NSE:NIFTYBEES-EQ": 250,
        "NSE:JUNIORBEES-EQ": 700,
        "NSE:RELIANCE-EQ": 1200,
        "NSE:TCS-EQ": 3000,
        "NSE:HDFCBANK-EQ": 1500,
        "NSE:INFY-EQ": 1400,
        "NSE:NIFTY50-INDEX": 1000,
    }
    sessions = _sessions(60)
    first_deposit = sessions[10]
    schedule = {
        "initial_capital": {"amount": "0", "currency": "Inr"},
        "periodic_amount": {"amount": "10000", "currency": "Inr"},
        "cadence": {"kind": "monthly_ist_day", "day": first_deposit.day},
        "installments": 2,
        "start_date_ist": first_deposit.isoformat(),
    }
    flows = cashflows_from_schedule(schedule)
    assert flows
    strategy = _twin(
        "portfolio/monthly_sip_swing_core_satellite",
        "MonthlySipSwingCoreSatelliteStep",
        {"regime_period": 5, "adr_period": 5, "chandelier_period": 5},
    )
    run = run_portfolio_backtest(
        strategy,
        _bars(universe, 60),
        test_start=sessions[0],
        test_end=sessions[-1],
        capital_minor=0,
        cashflows=flows,
    )
    assert run.fills
    # Deposits are credited at a session open; mirrored buys fill at the next open.
    assert all(f.date > first_deposit.isoformat() for f in run.fills)
    assert len({f.date for f in run.fills if f.side == "buy"}) >= len(flows)
    assert run.curve[-1]["equity_minor"] > 0
    first = min(i for i, row in enumerate(run.curve) if row["equity_minor"] > 0)
    assert str(run.curve[first]["date"]) >= first_deposit.isoformat()


def test_uc2_default_limits_refuse_and_buy_the_fallback_etf() -> None:
    universe = {
        "NSE:NIFTY50-INDEX": 24000,
        "NFO:NIFTY26JAN24000CE": 300,
        "NFO:NIFTY26JAN24200CE": 200,
        "NSE:NIFTYBEES-EQ": 250,
    }
    strategy = _twin("signal/defined_risk_vertical_spread", "DefinedRiskVerticalSpreadStep", {})
    sessions = _sessions(5)
    run = run_portfolio_backtest(
        strategy,
        _bars(universe, 5),
        test_start=sessions[0],
        test_end=sessions[-1],
        capital_minor=100000_00,
    )
    symbols = {f.symbol for f in run.fills if f.side == "buy"}
    assert any("NIFTYBEES" in sym for sym in symbols)
    assert not any("CE" in sym for sym in symbols)

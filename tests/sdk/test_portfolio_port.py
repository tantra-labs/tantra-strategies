"""PortfolioPort / RuntimePortfolioPort and LiveContext cash + baseline delegation (gap 0020)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from tantra_strategies.sdk import (
    LiveContext,
    OrderEvent,
    OrderRequest,
    PortfolioPort,
    PortfolioUnavailable,
    RuntimePortfolioPort,
)


class FakeClient:
    def portfolio_summary(self) -> dict[str, Any]:
        return {
            "cash": "125000.50",
            "equity": Decimal("300000"),
            "holdings": [
                {
                    "account_id": "a",
                    "instrument": {"exchange": "NSE", "symbol": "INFY"},
                    "quantity": 10,
                    "avg_price": "1400",
                    "market_value": Decimal("15000.25"),
                },
                {
                    "account_id": "b",
                    "instrument": {"exchange": "NSE", "symbol": "INFY"},
                    "quantity": 5,
                    "avg_price": "1400",
                    "market_value": "7000.25",
                },
                {
                    "account_id": "a",
                    "instrument": {"exchange": "NSE", "symbol": "TCS"},
                    "quantity": 1,
                    "avg_price": "3000",
                    "market_value": 3100,
                },
            ],
        }


class FakeFeed:
    def current_price(self, instrument: str) -> Decimal:
        return Decimal(100)


class FakeGateway:
    def submit(self, request: OrderRequest) -> OrderEvent:
        raise AssertionError("not used")


def _port() -> RuntimePortfolioPort:
    return RuntimePortfolioPort(
        FakeClient(),
        sectors={"NSE:INFY": "IT"},
        sector_caps={"IT": Decimal("0.3")},
        default_sector_cap=Decimal("0.5"),
    )


def test_runtime_port_cash_and_baseline_aggregate() -> None:
    port = _port()
    assert isinstance(port, PortfolioPort)
    assert port.cash() == Decimal("125000.50")
    baseline = port.baseline()
    assert baseline.holdings_value == {
        "NSE:INFY": Decimal("22000.50"),
        "NSE:TCS": Decimal(3100),
    }
    assert baseline.sectors == {"NSE:INFY": "IT"}
    assert baseline.cap_for("IT") == Decimal("0.3")
    assert baseline.cap_for("Other") == Decimal("0.5")


def test_live_context_delegates_to_port() -> None:
    ctx = LiveContext(FakeFeed(), FakeGateway(), portfolio=_port())
    assert ctx.cash() == Decimal("125000.50")
    assert ctx.portfolio_baseline().total_value() == Decimal("25100.50")


def test_live_context_without_port_raises() -> None:
    ctx = LiveContext(FakeFeed(), FakeGateway())
    with pytest.raises(PortfolioUnavailable, match="PortfolioPort"):
        ctx.cash()
    with pytest.raises(PortfolioUnavailable, match="PortfolioPort"):
        ctx.portfolio_baseline()


def test_non_inr_portfolio_is_unavailable() -> None:
    client = FakeClient()
    base = client.portfolio_summary()
    client.portfolio_summary = lambda: {**base, "base_currency": "Usd"}  # type: ignore[method-assign]
    with pytest.raises(PortfolioUnavailable, match="INR only"):
        RuntimePortfolioPort(client).cash()

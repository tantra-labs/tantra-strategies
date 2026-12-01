"""Portfolio-level SDK types: cash-flow events and the existing-holdings baseline."""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, runtime_checkable

UNCLASSIFIED = "UNCLASSIFIED"


def parse_assignments(text: str) -> dict[str, str]:
    """Parse ``KEY=VALUE;KEY=VALUE`` strategy parameters (sector maps, factor scores)."""
    out: dict[str, str] = {}
    for part in str(text).split(";"):
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip():
                out[key.strip()] = value.strip()
    return out


def instrument_id(instrument: str) -> dict[str, str]:
    """Split ``EXCHANGE:SYMBOL`` into the wheel InstrumentId JSON shape."""
    exchange, symbol = instrument.split(":", 1)
    return {"exchange": exchange, "symbol": symbol}


def money(amount: Decimal, currency: str = "Inr") -> dict[str, str]:
    """``Money`` in the wheel JSON shape (``currency`` uses the wheel's ``Inr`` spelling)."""
    return {"amount": str(amount), "currency": currency}


class PortfolioUnavailable(RuntimeError):
    """Cash / portfolio-baseline data unavailable on this context.

    Upstream: tantra-strategies/docs/gaps/0020-live-context-cash-and-portfolio-baseline.md
    """


@dataclass(frozen=True)
class CashFlowEvent:
    """A scheduled contribution (lump sum or SIP installment) delivered to a strategy."""

    date: datetime.date
    amount: Decimal
    installment: int
    currency: str = "INR"

    def __post_init__(self) -> None:
        if self.amount <= 0:
            raise ValueError("cash-flow amount must be > 0")


@dataclass(frozen=True)
class PortfolioBaseline:
    """Existing holdings (INR market value) with sector classification and caps."""

    holdings_value: Mapping[str, Decimal] = field(default_factory=dict)
    sectors: Mapping[str, str] = field(default_factory=dict)
    sector_caps: Mapping[str, Decimal] = field(default_factory=dict)
    default_sector_cap: Decimal | None = None

    def total_value(self) -> Decimal:
        return sum(self.holdings_value.values(), Decimal(0))

    def sector_of(self, instrument: str) -> str | None:
        return self.sectors.get(instrument)

    def sector_values(self) -> dict[str, Decimal]:
        out: dict[str, Decimal] = {}
        for instrument, value in self.holdings_value.items():
            sector = self.sectors.get(instrument, UNCLASSIFIED)
            out[sector] = out.get(sector, Decimal(0)) + value
        return out

    def cap_for(self, sector: str) -> Decimal | None:
        cap = self.sector_caps.get(sector)
        return cap if cap is not None else self.default_sector_cap


@runtime_checkable
class PortfolioPort(Protocol):
    """Injected source of the account cash balance and the existing-holdings baseline."""

    def cash(self) -> Decimal: ...

    def baseline(self) -> PortfolioBaseline: ...


class RuntimePortfolioPort:
    """:class:`PortfolioPort` backed by ``tantra.client.Client.portfolio_summary()``.

    Holdings are keyed ``"{exchange}:{symbol}"`` using the runtime symbols verbatim (no
    symbol normalisation); market values for the same instrument across accounts are summed.
    Sector classification and caps are supplied by the caller.
    """

    def __init__(
        self,
        client: Any,
        *,
        sectors: Mapping[str, str] | None = None,
        sector_caps: Mapping[str, Decimal] | None = None,
        default_sector_cap: Decimal | None = None,
    ) -> None:
        self._client = client
        self._sectors = dict(sectors or {})
        self._sector_caps = dict(sector_caps or {})
        self._default_sector_cap = default_sector_cap

    def _summary(self) -> Any:
        summary = self._client.portfolio_summary()
        currency = str(summary.get("base_currency", "INR")).upper()
        if currency != "INR":
            raise PortfolioUnavailable(
                f"portfolio base currency is {currency}; the SDK supports INR only"
            )
        return summary

    def cash(self) -> Decimal:
        return Decimal(str(self._summary()["cash"]))

    def baseline(self) -> PortfolioBaseline:
        summary = self._summary()
        values: dict[str, Decimal] = {}
        for holding in summary.get("holdings", []):
            inst = holding["instrument"]
            key = f"{inst['exchange']}:{inst['symbol']}"
            values[key] = values.get(key, Decimal(0)) + Decimal(str(holding["market_value"]))
        return PortfolioBaseline(
            holdings_value=values,
            sectors=dict(self._sectors),
            sector_caps=dict(self._sector_caps),
            default_sector_cap=self._default_sector_cap,
        )


def cashflow_events_from_schedule(schedule: Mapping[str, Any]) -> list[CashFlowEvent]:
    """Expand a wheel cash-flow schedule into dated events.

    The initial capital lands on the first date together with the first installment.
    """
    from tantra import research

    dates = research.cashflow_schedule_dates(dict(schedule))
    periodic = Decimal(str(schedule["periodic_amount"]["amount"]))
    initial = Decimal(str(schedule["initial_capital"]["amount"]))
    events: list[CashFlowEvent] = []
    for index, day in enumerate(dates, start=1):
        amount = periodic + initial if index == 1 else periodic
        if amount > 0:  # same rule as tantra.funding.cashflows_from_schedule
            events.append(CashFlowEvent(date=day, amount=amount, installment=index))
    return events

"""UC3: monthly SIP into an index core plus a trend-filtered swing satellite sleeve."""

from __future__ import annotations

import datetime
from decimal import Decimal

from tantra import research

from tantra_strategies.sdk import Bar, CashFlowEvent, Parameter, Strategy
from tantra_strategies.sdk.portfolio import UNCLASSIFIED, parse_assignments

_DEFAULT_SECTORS = (
    "NSE:NIFTYBEES-EQ=Index;NSE:JUNIORBEES-EQ=Index;NSE:RELIANCE-EQ=Energy;"
    "NSE:TCS-EQ=IT;NSE:HDFCBANK-EQ=Financials;NSE:INFY-EQ=IT"
)


def _split(text: object) -> list[str]:
    return [p.strip() for p in str(text).split(",") if p.strip()]


class MonthlySipSwingCoreSatellite(Strategy):
    """Each installment: ``core_fraction`` to index ETFs, the rest to a swing sleeve.

    Satellite names must be above their chandelier stop in a bullish regime and are
    ranked by ADR%; held satellites exit whole when the close breaks the stop.
    """

    core_instruments = Parameter(default="NSE:NIFTYBEES-EQ,NSE:JUNIORBEES-EQ")
    satellite_instruments = Parameter(
        default="NSE:RELIANCE-EQ,NSE:TCS-EQ,NSE:HDFCBANK-EQ,NSE:INFY-EQ"
    )
    sectors = Parameter(default=_DEFAULT_SECTORS)
    core_fraction = Parameter(default="0.70", min="0", max="1", step="0.05")
    satellite_top_n = Parameter(default=2, min=1, max=10, step=1)
    adr_period = Parameter(default=20, min=2, max=100, step=1)
    chandelier_period = Parameter(default=22, min=2, max=100, step=1)
    chandelier_mult = Parameter(default="3", min="0.5", max="10", step="0.5")
    regime_instrument = Parameter(default="NSE:NIFTY50-INDEX")
    regime_period = Parameter(default=50, min=5, max=200, step=1)
    max_sector_weight = Parameter(default="0.30", min="0.01", max="1.00", step="0.01")

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self.contributions: list[tuple[datetime.date, Decimal]] = []
        self._satellite_cash = Decimal(0)
        self._core: list[str] = []
        self._satellites: list[str] = []
        self._sector_map: dict[str, str] = {}
        self._last: dict[str, Decimal] = {}

    def on_start(self) -> None:
        self._core = _split(self.core_instruments)
        self._satellites = _split(self.satellite_instruments)
        self._sector_map = parse_assignments(str(self.sectors))
        self._regime_sma = self.indicators.sma(str(self.regime_instrument), int(self.regime_period))
        self._regime_close: Decimal | None = None
        mult = Decimal(str(self.chandelier_mult))
        self._adr = {s: self.indicators.adr_pct(s, int(self.adr_period)) for s in self._satellites}
        self._chandelier = {
            s: self.indicators.chandelier_exit(s, int(self.chandelier_period), mult)
            for s in self._satellites
        }

    def _sector(self, instrument: str) -> str:
        base = self.portfolio_baseline().sector_of(instrument)
        return base or self._sector_map.get(instrument) or UNCLASSIFIED

    def on_bar(self, bar: Bar) -> None:
        self._last[bar.instrument] = bar.close
        if bar.instrument == str(self.regime_instrument):
            self._regime_sma.update(bar.close)
            self._regime_close = bar.close
        if bar.instrument in self._adr:
            self._adr[bar.instrument].update(bar)
            chandelier = self._chandelier[bar.instrument]
            held = self.position(bar.instrument)
            if held > 0 and chandelier.ready and bar.close < chandelier.long_stop:
                self.sell(bar.instrument, held)
                self._satellite_cash += held * bar.close
            chandelier.update(bar)

    def _value(self, instrument: str) -> Decimal:
        price = self._last.get(instrument)
        return self.position(instrument) * price if price is not None else Decimal(0)

    def portfolio_value(self, prices: dict[str, Decimal] | None = None) -> Decimal:
        """Mark-to-market of core + satellite positions (excludes cash)."""
        prices = prices if prices is not None else self._last
        return sum(
            (self.position(i) * prices[i] for i in (*self._core, *self._satellites) if i in prices),
            Decimal(0),
        )

    def on_cashflow(self, event: CashFlowEvent) -> None:
        self.contributions.append((event.date, event.amount))
        core_budget = event.amount * Decimal(str(self.core_fraction))
        self._satellite_cash += event.amount - core_budget
        self._buy_core(core_budget)
        self._buy_satellites()

    def _buy_core(self, budget: Decimal) -> None:
        priced = [c for c in self._core if self._last.get(c, Decimal(0)) > 0]
        budget = min(budget, self.cash())
        if not priced or budget <= 0:
            return
        share = budget / len(priced)
        for name in sorted(priced, key=lambda c: (self._value(c), c)):
            price = self._last[name]
            quantity = min(share, self.cash()) // price
            if quantity >= 1:
                self.buy(name, quantity)

    def _buy_satellites(self) -> None:
        sma = self._regime_sma
        bullish = (
            sma.ready
            and self._regime_close is not None
            and sma.value is not None
            and self._regime_close > sma.value
        )
        if not bullish or self._satellite_cash <= 0:
            return
        candidates = [
            s
            for s in self._satellites
            if s in self._last
            and self._chandelier[s].ready
            and self._adr[s].ready
            and self._last[s] > self._chandelier[s].long_stop
        ]
        candidates.sort(key=lambda s: (-self._adr[s].value, s))
        baseline = self.portfolio_baseline()
        equity = baseline.total_value() + self.portfolio_value() + max(self.cash(), Decimal(0))
        cap = Decimal(str(self.max_sector_weight)) * equity
        sector_value: dict[str, Decimal] = {}
        for instrument, value in baseline.holdings_value.items():
            sector_value[self._sector(instrument)] = (
                sector_value.get(self._sector(instrument), Decimal(0)) + value
            )
        for instrument in (*self._core, *self._satellites):
            sector_value[self._sector(instrument)] = sector_value.get(
                self._sector(instrument), Decimal(0)
            ) + self._value(instrument)
        picks: list[str] = []
        for name in candidates:
            if len(picks) >= int(self.satellite_top_n):
                break
            picks.append(name)
        if not picks:
            return
        share = self._satellite_cash / len(picks)
        for name in picks:
            quantity = min(share, max(self.cash(), Decimal(0))) // self._last[name]
            if quantity < 1:
                continue
            cost = quantity * self._last[name]
            sector = self._sector(name)
            if sector_value.get(sector, Decimal(0)) + cost > cap:
                continue
            self.buy(name, quantity)
            sector_value[sector] = sector_value.get(sector, Decimal(0)) + cost
            self._satellite_cash -= cost

    def xirr(self, terminal_date: datetime.date, terminal_value: Decimal) -> Decimal:
        """Investor-view XIRR of the recorded contributions vs a terminal value."""
        return Decimal(
            str(research.xirr(list(self.contributions), (terminal_date, terminal_value)))
        )

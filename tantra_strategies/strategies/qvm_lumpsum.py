"""UC1: diversified one-shot lump-sum deployment with sector / single-name caps."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from tantra_strategies.sdk import Bar, Parameter, Strategy
from tantra_strategies.sdk.portfolio import (
    UNCLASSIFIED,
    instrument_id,
    money,
    parse_assignments,
)

_DEFAULT_SECTORS = (
    "NSE:INFY-EQ=IT;NSE:TCS-EQ=IT;NSE:HDFCBANK-EQ=Financials;NSE:ICICIBANK-EQ=Financials;"
    "NSE:RELIANCE-EQ=Energy;NSE:ITC-EQ=FMCG;NSE:LT-EQ=Industrials;NSE:SUNPHARMA-EQ=Healthcare"
)


@dataclass(frozen=True)
class AllocationLine:
    instrument: str
    sector: str | None
    quantity: Decimal
    price: Decimal
    value: Decimal


class QvmDiversifiedLumpSum(Strategy):
    """Deploy a lump sum once into the top-ranked names under single / sector caps.

    Regime filter: deployable capital is scaled by ``risk_off_fraction`` when the
    regime instrument closes at or below its SMA.
    """

    instruments = Parameter(
        default=(
            "NSE:INFY-EQ,NSE:TCS-EQ,NSE:HDFCBANK-EQ,NSE:ICICIBANK-EQ,"
            "NSE:RELIANCE-EQ,NSE:ITC-EQ,NSE:LT-EQ,NSE:SUNPHARMA-EQ"
        )
    )
    sectors = Parameter(default=_DEFAULT_SECTORS)
    factor_scores = Parameter(default="")
    capital = Parameter(default=100_000, min=1, max=10_000_000_000, step=1)
    lookback = Parameter(default=60, min=2, max=252, step=1)
    top_n = Parameter(default=5, min=1, max=20, step=1)
    regime_instrument = Parameter(default="NSE:NIFTY50-INDEX")
    regime_period = Parameter(default=50, min=5, max=200, step=1)
    risk_off_fraction = Parameter(default="0.50", min="0", max="1", step="0.05")
    max_single_weight = Parameter(default="0.20", min="0.01", max="1.00", step="0.01")
    max_sector_weight = Parameter(default="0.30", min="0.01", max="1.00", step="0.01")

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self._members: list[str] = []
        self._closes: dict[str, list[Decimal]] = {}
        self._deployed = False
        self.allocation: list[AllocationLine] = []
        self.regime_risk_on = True
        self.deployable = Decimal(0)
        self.total_equity = Decimal(0)
        self._sector_map: dict[str, str] = {}

    def on_start(self) -> None:
        self._members = [m.strip() for m in str(self.instruments).split(",") if m.strip()]
        if not self._members:
            raise ValueError("QvmDiversifiedLumpSum requires a non-empty 'instruments' list")
        self._closes = {m: [] for m in self._members}
        self._sector_map = parse_assignments(str(self.sectors))
        self._regime_sma = self.indicators.sma(str(self.regime_instrument), int(self.regime_period))
        self._regime_close: Decimal | None = None

    def _sector(self, instrument: str) -> str | None:
        base = self.portfolio_baseline().sector_of(instrument)
        return base if base is not None else self._sector_map.get(instrument)

    def on_bar(self, bar: Bar) -> None:
        if bar.instrument == str(self.regime_instrument):
            self._regime_sma.update(bar.close)
            self._regime_close = bar.close
        if bar.instrument in self._closes:
            self._closes[bar.instrument].append(bar.close)
        if self._deployed or not self._regime_sma.ready or self._regime_close is None:
            return
        need = int(self.lookback) + 1
        if any(len(self._closes[m]) < need for m in self._members):
            return
        self._deploy()

    def _scores(self) -> dict[str, Decimal]:
        supplied = parse_assignments(str(self.factor_scores))
        lookback = int(self.lookback)
        scores: dict[str, Decimal] = {}
        for member in self._members:
            if member in supplied:
                # QVM factor scores are supplied by the caller's screen until
                # tantra-data/docs/plans/0008-screen-dsl-catalog-qvm.md lands;
                # momentum ROC is the fallback
                try:
                    scores[member] = Decimal(supplied[member])
                except InvalidOperation as exc:
                    raise ValueError(
                        f"factor_scores entry for {member} is not a decimal: {supplied[member]!r}"
                    ) from exc
            else:
                history = self._closes[member]
                start = history[-(lookback + 1)]
                if start > 0:
                    scores[member] = history[-1] / start
        return scores

    def _deploy(self) -> None:
        # The lump sum is whatever cash is on hand, capped at ``capital``; wait until it lands.
        capital = min(Decimal(str(self.capital)), self.cash())
        if capital <= 0 or self._regime_close is None:
            return
        self._deployed = True
        sma_value = self._regime_sma.value
        self.regime_risk_on = sma_value is not None and self._regime_close > sma_value
        fraction = Decimal(1) if self.regime_risk_on else Decimal(str(self.risk_off_fraction))
        self.deployable = capital * fraction
        baseline = self.portfolio_baseline()
        equity = baseline.total_value() + capital
        self.total_equity = equity
        top_n = int(self.top_n)
        per_name = self.deployable / top_n
        single_cap = Decimal(str(self.max_single_weight)) * equity
        sector_cap_default = Decimal(str(self.max_sector_weight))

        sector_used: dict[str, Decimal] = {}
        for instrument, value in baseline.holdings_value.items():
            key = self._sector(instrument) or UNCLASSIFIED
            sector_used[key] = sector_used.get(key, Decimal(0)) + value

        scores = self._scores()
        ranking = sorted(scores, key=lambda m: (-scores[m], m))
        for member in ranking:
            if len(self.allocation) >= top_n:
                break
            price = self._closes[member][-1]
            if price <= 0:
                continue
            sector = self._sector(member)
            key = sector or UNCLASSIFIED
            cap = sector_cap_default
            explicit = baseline.cap_for(key) if sector is not None else None
            if explicit is not None:
                cap = min(cap, explicit)
            headroom = cap * equity - sector_used.get(key, Decimal(0))
            existing = baseline.holdings_value.get(member, Decimal(0))
            budget = min(per_name, single_cap - existing, headroom)
            if budget <= 0:
                continue
            quantity = budget // price
            if quantity < 1:
                continue
            self.buy(member, quantity)
            value = quantity * price
            sector_used[key] = sector_used.get(key, Decimal(0)) + value
            self.allocation.append(AllocationLine(member, sector, quantity, price, value))

    def concentration_input(self) -> dict[str, Any]:
        """Input for ``tantra.research.evaluate_concentration`` (post-deployment view)."""
        baseline = self.portfolio_baseline()
        instruments = list(baseline.holdings_value)
        instruments += [
            line.instrument for line in self.allocation if line.instrument not in instruments
        ]
        classifications = []
        for instrument in instruments:
            classifications.append(
                {
                    "instrument": instrument_id(instrument),
                    "value": {"sector": self._sector(instrument), "underlying": None},
                }
            )
        return {
            "holdings": [
                {"instrument": instrument_id(i), "value": money(v)}
                for i, v in baseline.holdings_value.items()
            ],
            "proposed": [
                {"instrument": instrument_id(line.instrument), "delta_value": money(line.value)}
                for line in self.allocation
            ],
            "classifications": classifications,
            "total_equity": money(self.total_equity),
        }

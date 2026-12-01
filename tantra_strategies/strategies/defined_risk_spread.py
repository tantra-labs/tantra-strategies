"""UC2: defined-risk vertical debit spread behind the options-suitability gate."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from tantra import research

from tantra_strategies.sdk import Bar, Parameter, Strategy
from tantra_strategies.sdk.portfolio import money

_PCT_QUANTUM = Decimal("0.0001")


_DIRECTIONS = frozenset({"bull_call", "bear_put"})


class DefinedRiskVerticalSpread(Strategy):
    """Buy a vertical debit spread only if the suitability gate does not refuse it.

    The protective long leg is bought first, then the short leg is sold. When the
    gate refuses (or the structure is not a debit spread) the capital is parked in
    ``fallback_instrument`` instead.
    """

    underlying = Parameter(default="NSE:NIFTY50-INDEX")
    long_leg = Parameter(default="NFO:NIFTY26JAN24000CE")
    short_leg = Parameter(default="NFO:NIFTY26JAN24200CE")
    long_strike = Parameter(default="24000", min="1", max="10000000", step="1")
    short_strike = Parameter(default="24200", min="1", max="10000000", step="1")
    direction = Parameter(default="bull_call")
    lot_size = Parameter(default=75, min=1, max=10000, step=1)
    capital = Parameter(default=10_000, min=1, max=10_000_000_000, step=1)
    iv_expected_move_pct = Parameter(default="2.0", min="0.1", max="50", step="0.1")
    theta_per_day = Parameter(default="0", min="0", max="1000000", step="1")
    fallback_instrument = Parameter(default="NSE:NIFTYBEES-EQ")
    max_single_trade_loss_pct = Parameter(default="25", min="1", max="100", step="1")
    max_fee_drag_bps_of_capital = Parameter(default="150", min="1", max="10000", step="1")
    max_fee_drag_bps_of_premium = Parameter(default="500", min="1", max="10000", step="1")

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self._last: dict[str, Decimal] = {}
        self._assessed = False
        self._fallback_done = False
        self.assessment: dict[str, Any] = {}
        self.decision: str | None = None
        self.max_profit = Decimal(0)
        self.max_loss = Decimal(0)
        self.breakeven = Decimal(0)

    def on_start(self) -> None:
        if str(self.direction) not in _DIRECTIONS:
            raise ValueError(
                f"direction must be one of {sorted(_DIRECTIONS)}, got {self.direction!r}"
            )

    def _refuse(self, code: str, detail: str) -> None:
        self.assessment = {
            "verdict": {"verdict": "refused", "reasons": [{"code": code, "detail": detail}]}
        }
        self.decision = "fallback"

    def _available_capital(self) -> Decimal:
        return max(Decimal(0), min(Decimal(str(self.capital)), self.cash()))

    def on_bar(self, bar: Bar) -> None:
        self._last[bar.instrument] = bar.close
        if not self._assessed:
            needed = (str(self.underlying), str(self.long_leg), str(self.short_leg))
            if all(n in self._last for n in needed):
                self._assessed = True
                self._assess()
        if self.decision == "fallback" and not self._fallback_done:
            self._buy_fallback()

    def _buy_fallback(self) -> None:
        price = self._last.get(str(self.fallback_instrument))
        if price is None or price <= 0:
            return
        self._fallback_done = True
        quantity = self._available_capital() // price
        if quantity >= 1:
            self.buy(str(self.fallback_instrument), quantity)

    def _leg_fees(self, instrument: str, side: str, price: Decimal, quantity: Decimal) -> Decimal:
        exchange, symbol = instrument.split(":", 1)
        fees = research.estimate_round_trip_fees(
            {
                "instrument": {"exchange": exchange, "symbol": symbol},
                "instrument_kind": "option",
                "side": side,
                "price": str(price),
                "quantity": str(quantity),
                "product": "carryforward",
            },
            str(price),
        )
        return sum((Decimal(v["amount"]) for v in fees.values()), Decimal(0))

    def _assess(self) -> None:
        long_price = self._last[str(self.long_leg)]
        short_price = self._last[str(self.short_leg)]
        spot = self._last[str(self.underlying)]
        lot = Decimal(int(self.lot_size))
        long_strike = Decimal(str(self.long_strike))
        short_strike = Decimal(str(self.short_strike))
        width = abs(short_strike - long_strike)
        debit = long_price - short_price
        if spot <= 0:
            self._refuse("invalid_underlying_price", f"underlying close {spot} is not positive")
            return
        if debit <= 0 or debit >= width:
            self._refuse("not_a_debit_spread", f"debit {debit} not within (0, {width})")
            return
        premium = debit * lot
        fees = self._leg_fees(str(self.long_leg), "BUY", long_price, lot) + self._leg_fees(
            str(self.short_leg), "SELL", short_price, lot
        )
        self.max_loss = premium + fees
        self.max_profit = width * lot - premium - fees
        bull = str(self.direction) == "bull_call"
        self.breakeven = long_strike + debit if bull else long_strike - debit
        move_pct = (abs(self.breakeven - spot) / spot * 100).quantize(_PCT_QUANTUM)
        capital = self._available_capital()
        out = research.evaluate_options_suitability(
            {
                "available_capital": money(capital),
                "profile": "defined_risk_spread",
                "required_premium_or_margin": money(premium),
                "premium_notional": money(premium),
                "round_trip_fees": money(fees),
                "max_loss": money(self.max_loss),
                "breakeven_move_pct": str(move_pct),
                "iv_expected_move_1sigma_pct": str(Decimal(str(self.iv_expected_move_pct))),
                "theta_per_day": money(Decimal(str(self.theta_per_day))),
            },
            {
                "max_fee_drag_bps_of_capital": str(self.max_fee_drag_bps_of_capital),
                "max_fee_drag_bps_of_premium": str(self.max_fee_drag_bps_of_premium),
                "max_single_trade_loss_pct": str(self.max_single_trade_loss_pct),
                "allow_undefined_risk_shorts": False,
                "breakeven_to_1sigma_warn_ratio": "1.25",
                "breakeven_to_1sigma_refuse_ratio": "2",
            },
        )
        self.assessment = dict(out)
        verdict = out.get("verdict")
        # Fail closed: a gate reply without a verdict is treated as a refusal.
        if not isinstance(verdict, dict) or verdict.get("verdict") in (None, "refused"):
            self.decision = "fallback"
            return
        self.decision = "spread"
        self.buy(str(self.long_leg), lot)  # protective leg first
        self.sell(str(self.short_leg), lot)

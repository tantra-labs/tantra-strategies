"""BasketWheelSdkBridge: multi-instrument reconcile, deposits, and host-seeded cash/baseline."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from tantra_strategies.sdk import (
    BasketWheelSdkBridge,
    CashFlowEvent,
    Strategy,
)


@dataclass(frozen=True)
class FakeIid:
    symbol: str
    exchange: str = "NSE"


@dataclass
class FakeBar:
    instrument_id: FakeIid
    ts: dt.datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int = 100


class _Ctx:
    def __init__(self, cash: Decimal = Decimal(0), baseline: Any = None) -> None:
        self.busy_set: set[str] = set()
        self._cash = cash
        self._baseline = baseline

    def busy(self, iid: Any) -> bool:
        return bool(iid.symbol in self.busy_set)

    def cash(self) -> Any:
        return SimpleNamespace(amount=self._cash, currency="INR")

    def portfolio_baseline(self) -> Any:
        return self._baseline


@dataclass
class FakeHost:
    ctx: _Ctx = field(default_factory=_Ctx)
    pos: dict[str, Decimal] = field(default_factory=dict)

    def buy(self, iid: Any, qty: Decimal) -> None:
        self.pos[iid.symbol] = self.pos.get(iid.symbol, Decimal(0)) + qty

    def sell(self, iid: Any, qty: Decimal) -> None:
        self.pos[iid.symbol] = self.pos.get(iid.symbol, Decimal(0)) - qty

    def position(self, iid: Any) -> Decimal:
        return self.pos.get(iid.symbol, Decimal(0))


class Basket(Strategy):
    """On each cash-flow, buys 2 of every instrument seen so far."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[str] = []
        self.flows: list[CashFlowEvent] = []
        self.start_cash: Decimal | None = None
        self.start_baseline_total: Decimal | None = None

    def on_start(self) -> None:
        self.start_cash = self.cash()
        self.start_baseline_total = self.portfolio_baseline().total_value()

    def on_bar(self, bar: Any) -> None:
        if bar.instrument not in self.seen:
            self.seen.append(bar.instrument)

    def on_cashflow(self, event: CashFlowEvent) -> None:
        self.flows.append(event)
        for instrument in self.seen:
            self.buy(instrument, 2)


def _bar(i: int, symbol: str) -> FakeBar:
    ts = dt.datetime(2026, 5, 4, tzinfo=dt.UTC) + dt.timedelta(days=i)
    return FakeBar(FakeIid(symbol), ts, Decimal(100), Decimal(101), Decimal(99), Decimal(100))


def _flow() -> Any:
    return SimpleNamespace(
        date=dt.date(2026, 5, 6),
        amount=SimpleNamespace(amount=Decimal(10_000), currency="INR"),
        installment=1,
    )


def _primed() -> tuple[BasketWheelSdkBridge, FakeHost]:
    bridge, host = BasketWheelSdkBridge(Basket, advisory=True), FakeHost(ctx=_Ctx())
    bridge.on_wheel_bar(host, _bar(0, "AAA"))
    bridge.on_wheel_bar(host, _bar(0, "BBB"))
    return bridge, host


def test_deposit_reaches_sdk_and_positions_mirror_across_instruments() -> None:
    bridge, host = _primed()
    bridge.on_wheel_cashflow(host, _flow())
    strategy = bridge.sdk_strategy
    assert isinstance(strategy, Basket)
    assert [f.amount for f in strategy.flows] == [Decimal(10_000)]
    assert host.pos == {"AAA": Decimal(2), "BBB": Decimal(2)}


def test_busy_instrument_is_skipped_then_retried() -> None:
    bridge, host = _primed()
    host.ctx.busy_set = {"AAA"}
    bridge.on_wheel_cashflow(host, _flow())
    assert host.pos == {"BBB": Decimal(2)}
    host.ctx.busy_set = set()
    bridge.on_wheel_bar(host, _bar(1, "BBB"))
    assert host.pos == {"AAA": Decimal(2), "BBB": Decimal(2)}


def test_cash_and_baseline_are_seeded_from_host_ctx() -> None:
    baseline = SimpleNamespace(
        holdings_value={FakeIid("AAA"): SimpleNamespace(amount=Decimal(500), currency="INR")},
        sectors={FakeIid("AAA"): "IT"},
        sector_caps={"IT": Decimal("0.3")},
        default_sector_cap=None,
    )
    host = FakeHost(ctx=_Ctx(cash=Decimal(7_000), baseline=baseline))
    bridge = BasketWheelSdkBridge(Basket, advisory=True)
    bridge.on_wheel_bar(host, _bar(0, "AAA"))
    strategy = bridge.sdk_strategy
    assert isinstance(strategy, Basket)
    assert strategy.start_cash == Decimal(7_000)
    assert strategy.start_baseline_total == Decimal(500)
    bridge.stop()


def test_cashflow_before_any_bar_is_not_double_credited() -> None:
    # The runner credits the host ledger before on_cashflow, so the host already holds it.
    host = FakeHost(ctx=_Ctx(cash=Decimal(10_000)))
    bridge = BasketWheelSdkBridge(Basket, advisory=True)
    bridge.on_wheel_cashflow(host, _flow())
    strategy = bridge.sdk_strategy
    assert strategy is not None
    assert strategy.cash() == Decimal(10_000)


def test_sell_is_clamped_to_host_holding() -> None:
    bridge, host = _primed()
    iid = FakeIid("AAA")
    bridge._iids["NSE:AAA"] = iid
    host.pos["AAA"] = Decimal(1)  # host holds less than the SDK wants to sell
    bridge._sim._positions["NSE:AAA"] = Decimal(-5)
    bridge.reconcile_all(host)
    assert host.pos["AAA"] == Decimal(0)


def test_non_inr_host_cash_is_refused() -> None:
    host = FakeHost(ctx=_Ctx())
    host.ctx.cash = lambda: SimpleNamespace(amount=Decimal(1), currency="USD")  # type: ignore[method-assign]
    with pytest.raises(ValueError, match="INR only"):
        BasketWheelSdkBridge(Basket, advisory=True).start(host)

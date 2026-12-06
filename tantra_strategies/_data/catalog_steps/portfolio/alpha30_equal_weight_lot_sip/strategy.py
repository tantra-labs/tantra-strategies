"""Dynamic lot-sized equal-weight SIP step for the ``tantra-examples`` harness loader.

Runnable catalog twin of :class:`tantra_strategies.strategies.equal_weight.EqualWeightLotSip`
over the ``nifty200_alpha_30`` universe (gap 0021).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any

from tantra.bar import Bar as WheelBar
from tantra.base import Parameter, Strategy
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import resolve_universe

from tantra_strategies.sdk.clock import _shift_months, parse_period_spec
from tantra_strategies.sdk.sizing import (
    prune_unaffordable_first_sip,
    rebalance_equal_weight_lot_pool,
)


def _ns_to_date(ts_ns: int) -> dt.date:
    return dt.datetime.fromtimestamp(ts_ns / 1_000_000_000, tz=dt.UTC).date()


def _target_for_step(start: dt.date, step: int, count: int, unit: str) -> dt.date:
    if unit == "d":
        return start + dt.timedelta(days=step * count)
    if unit == "w":
        return start + dt.timedelta(days=step * count * 7)
    if unit == "m":
        return _shift_months(start, step * count)
    return _shift_months(start, step * count * 12)


class Alpha30EqualWeightLotSipStep(Strategy):
    """Dynamic lot-sized equal-weight SIP over ``nifty200_alpha_30`` (wheel surface)."""

    name = "alpha30_equal_weight_lot_sip"

    universe = Parameter(default="nifty200_alpha_30")
    lots = Parameter(default=2, min=1, max=100, step=1)
    sip_period = Parameter(default="1m")
    rebalance_period = Parameter(default=21, min=1, max=252, step=1)
    no_of_sip = Parameter(default=-1, min=-1, max=10_000, step=1)
    sip_duration_days = Parameter(default=-1, min=-1, max=100_000, step=1)
    initial_capital = Parameter(default=0, min=0, max=10_000_000_000, step=1)
    sweep_residual = Parameter(default=1, min=0, max=1, step=1)
    rebalance_after_sip = Parameter(default=1, min=0, max=1, step=1)
    ignore_unaffordable = Parameter(default=1, min=0, max=1, step=1)

    def __init__(self, config: object | None = None) -> None:
        if config is not None:
            self._params = dict(getattr(config, "params", {}))
        self._members: dict[str, InstrumentId] = {}
        self._closes: dict[str, Decimal] = {}
        self._session_seen: set[str] = set()
        self._session_idx = -1
        self._last_rebalance_idx: int | None = None
        self._pending_rebalance = False
        self._last_day: dt.date | None = None
        self._start_date: dt.date | None = None
        self._period_spec: tuple[int, str] | None = None
        self._sched_step = 0
        self._next_target: dt.date | None = None
        self._first_alloc_done = False
        self._sips_executed = 0
        self._rebalances = 0
        self._pool_cash = Decimal(0)

    def on_start(self) -> None:
        resolved = sorted(
            resolve_universe(str(self.universe), exchange="NSE"),
            key=lambda iid: (iid.symbol, iid.exchange),
        )
        self._members = {f"{iid.exchange}:{iid.symbol}": iid for iid in resolved}
        self._pool_cash = Decimal(str(self.initial_capital))
        spec = str(self.sip_period).strip()
        self._period_spec = parse_period_spec(spec) if spec else None

    def _enough_priced(self) -> bool:
        return len(self._closes) >= len(self._members)

    def _is_scheduled_session(self, today: dt.date) -> bool:
        if self._period_spec is None:
            return self._last_rebalance_idx is None or (
                self._session_idx - self._last_rebalance_idx
            ) >= int(self.rebalance_period)

        count, unit = self._period_spec
        if self._start_date is None:
            self._start_date = today
            self._sched_step = 0
            self._next_target = today
        assert self._next_target is not None
        if today < self._next_target:
            return False
        while self._next_target <= today:
            self._sched_step += 1
            self._next_target = _target_for_step(self._start_date, self._sched_step, count, unit)
        return True

    def on_bar(self, bar: WheelBar, ctx: Any = None) -> None:
        del ctx
        today = _ns_to_date(int(bar.ts))
        new_day = today != self._last_day
        if new_day:
            if self._pending_rebalance and self._last_day is not None and self._enough_priced():
                self._rebalance(self._last_day, self._session_idx)
            self._last_day = today
            self._session_idx += 1
            self._session_seen.clear()
            if self._start_date is None:
                self._start_date = today
            if self._is_scheduled_session(today):
                self._pending_rebalance = True

        iid: InstrumentId = bar.instrument_id
        key = f"{iid.exchange}:{iid.symbol}"
        if key in self._members:
            self._closes[key] = Decimal(str(bar.close))
            self._session_seen.add(key)

        if (
            self._pending_rebalance
            and self._enough_priced()
            and len(self._session_seen) >= len(self._members)
        ):
            self._rebalance(today, self._session_idx)

    def _rebalance(self, session_date: dt.date, session_idx: int) -> None:
        self._pending_rebalance = False
        self._last_rebalance_idx = session_idx
        priced = {k: self._closes[k] for k in self._members if k in self._closes}
        if not priced:
            return

        is_day0 = self._rebalances == 0
        init_cap = Decimal(str(self.initial_capital))
        day_allows_sip = (not is_day0) if init_cap > 0 else True
        raw_cap = int(self.no_of_sip)
        sip_cap = raw_cap if raw_cap >= 0 else None
        count_ok = (sip_cap is None) or (self._sips_executed < sip_cap)
        dur_days = int(self.sip_duration_days)
        duration_ok = (
            True
            if dur_days < 0 or self._start_date is None
            else session_date <= self._start_date + dt.timedelta(days=dur_days)
        )
        inject_sip = day_allows_sip and count_ok and duration_ok

        if (
            not inject_sip
            and not (is_day0 and init_cap > 0)
            and not bool(int(self.rebalance_after_sip))
        ):
            return

        active_lots = Decimal(str(self.lots)) if inject_sip else Decimal(0)
        if not self._first_alloc_done:
            self._first_alloc_done = True
            if bool(int(self.ignore_unaffordable)):
                kept, dropped = prune_unaffordable_first_sip(
                    priced, pool_cash=self._pool_cash, lots=active_lots
                )
                if dropped:
                    for sym in dropped:
                        self._members.pop(sym, None)
                        self._closes.pop(sym, None)
                        self._session_seen.discard(sym)
                    priced = kept

        held = {
            k: Decimal(str(self.position(iid))) for k, iid in self._members.items() if k in priced
        }
        plan = rebalance_equal_weight_lot_pool(
            prices=priced,
            held_quantities=held,
            pool_cash=self._pool_cash,
            lots=active_lots,
            basket_size=len(self._members),
            sweep_residual=bool(int(self.sweep_residual)),
        )
        if active_lots > 0:
            self._sips_executed += 1
        self._rebalances += 1

        for sym, qty in sorted(plan.sells.items()):
            iid = self._members[sym]
            if not self.ctx.busy(iid):
                self.sell(iid, qty)
        for sym, qty in sorted(plan.buys.items()):
            iid = self._members[sym]
            if not self.ctx.busy(iid):
                self.buy(iid, qty)

        self._pool_cash = plan.cash_after

    def on_stop(self) -> None:
        """Clean stop: intents submitted in ``on_stop`` are never executed."""

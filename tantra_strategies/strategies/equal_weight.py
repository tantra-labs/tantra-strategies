"""Equal-weight portfolio rebalancers across a basket of instruments."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from tantra_strategies.sdk import Bar, Parameter, Strategy
from tantra_strategies.sdk.clock import _shift_months, parse_period_spec
from tantra_strategies.sdk.sizing import (
    EqualWeightLotPlan,
    EqualWeightRebalancePlan,
    prune_unaffordable_first_sip,
    rebalance_equal_weight_lot_pool,
)


def _parse_instruments(spec: object, owner: str) -> list[str]:
    members = [name.strip() for name in str(spec).split(",") if name.strip()]
    if not members:
        raise ValueError(f"{owner} requires a non-empty 'instruments' basket")
    return members


def _target_for_step(start: dt.date, step: int, count: int, unit: str) -> dt.date:
    if unit == "d":
        return start + dt.timedelta(days=step * count)
    if unit == "w":
        return start + dt.timedelta(days=step * count * 7)
    if unit == "m":
        return _shift_months(start, step * count)
    return _shift_months(start, step * count * 12)


class EqualWeight(Strategy):
    """Hold every basket member at an equal capital share, rebalanced periodically.

    The basket is the comma-separated ``instruments`` parameter (the manifest
    universe). On the first bar on which every member has priced, and then every
    ``rebalance_period`` driving bars, each member's target quantity is
    ``floor(capital / n_members / close)``; the strategy buys or sells the
    difference to its current position with exact ``Decimal`` arithmetic
    (zero floats). ``on_stop`` is a clean no-op: there is nothing left to
    release in the simulated or live run.
    """

    instruments = Parameter(default="NSE:NIFTY50-INDEX")
    rebalance_period = Parameter(default=5, min=1, max=252, step=1)
    capital = Parameter(default=1_000_000, min=1, max=10_000_000_000, step=1)

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self._members: list[str] = []
        self._closes: dict[str, Decimal] = {}
        self._driving_bars = 0
        self._last_day: dt.datetime | None = None
        self._established = False

    def on_start(self) -> None:
        self._members = _parse_instruments(self.instruments, "EqualWeight")

    def _enough_priced(self) -> bool:
        """True once at least all-but-one member has priced (missing-data tolerant)."""
        return len(self._closes) >= max(1, len(self._members) - 1)

    def on_bar(self, bar: Bar) -> None:
        self._closes[bar.instrument] = bar.close
        new_day = bar.ts != self._last_day
        if new_day:
            self._last_day = bar.ts
            self._driving_bars += 1
        if self._enough_priced() and (
            not self._established or (new_day and self._driving_bars % self.rebalance_period == 0)
        ):
            self._established = True
            self._rebalance()

    def _rebalance(self) -> None:
        per_name = Decimal(self.capital) / len(self._members)
        for instrument in sorted(self._members):
            close = self._closes.get(instrument)
            if close is None or close <= 0:
                continue
            target = per_name // close
            current = self.position(instrument)
            delta = target - current
            if delta > 0:
                self.buy(instrument, delta)
            elif delta < 0:
                self.sell(instrument, -delta)

    def on_stop(self) -> None:
        """Clean stop: nothing left to release in the simulated or live run."""


class EqualWeightLotSip(Strategy):
    """Dynamic lot-sized SIP + whole-share equal-weight portfolio rebalance.

    On the initial session once the basket has priced, and then either every
    ``rebalance_period`` driving sessions (when ``sip_period == ""``) or on
    calendar-anchored sessions matching ``periodic_sessions`` (when
    ``sip_period`` is e.g. ``"1w"``, ``"2w"``, ``"1m"``, ``"3m"``):

    1. Optionally prune Day-0 unaffordable names when ``ignore_unaffordable=1``
       (``price > (cash + first_sip) / N``).
    2. Compute dynamic SIP installment ``lots * sum(prices)`` and inject it into
       the cash pool (after Day 0 when ``initial_capital > 0``, capped by
       ``no_of_sip`` / ``max_sips`` and ``sip_duration_days``).
    3. Compute ``total_equity / len(members)`` and rebalance all holdings in whole
       shares (sells before buys, optionally sweeping residual cash). When SIPs
       are capped and ``rebalance_after_sip=1``, continue cashless rebalances
       (``lots=0``) on subsequent scheduled sessions.
    """

    instruments = Parameter(default="NSE:NIFTY50-INDEX")
    lots = Parameter(default=5, min=1, max=100, step=1)
    rebalance_period = Parameter(default=21, min=1, max=252, step=1)
    max_sips = Parameter(default=0, min=0, max=10_000, step=1)
    initial_capital = Parameter(default=0, min=0, max=10_000_000_000, step=1)
    sweep_residual = Parameter(default=1, min=0, max=1, step=1)
    sip_period = Parameter(default="")
    no_of_sip = Parameter(default=-1, min=-1, max=10_000, step=1)
    sip_duration_days = Parameter(default=-1, min=-1, max=100_000, step=1)
    rebalance_after_sip = Parameter(default=1, min=0, max=1, step=1)
    ignore_unaffordable = Parameter(default=0, min=0, max=1, step=1)

    def __init__(self, **overrides: object) -> None:
        super().__init__(**overrides)
        self._members: list[str] = []
        self._closes: dict[str, Decimal] = {}
        self._session_seen: set[str] = set()
        self._session_idx = -1
        self._last_rebalance_idx: int | None = None
        self._pending_rebalance = False
        self._last_day: dt.datetime | None = None
        self._start_date: dt.date | None = None
        self._period_spec: tuple[int, str] | None = None
        self._sched_step = 0
        self._next_target: dt.date | None = None
        self._first_alloc_done = False
        self._ignored_symbols: tuple[str, ...] = ()
        self._pool_cash = Decimal(0)
        self.contributions: list[tuple[dt.date, Decimal]] = []
        self.lot_plans: list[EqualWeightLotPlan] = []
        self.rebalance_plans: list[EqualWeightRebalancePlan] = []

    @property
    def pool_cash(self) -> Decimal:
        """Tracked uninvested cash pool after SIP inflows and whole-share fills."""
        return self._pool_cash

    @property
    def sips_executed(self) -> int:
        """Number of dynamic SIP installments injected so far."""
        return len(self.contributions)

    @property
    def ignored_symbols(self) -> tuple[str, ...]:
        """Symbols permanently excluded at Day 0 because ``price > target``."""
        return self._ignored_symbols

    def on_start(self) -> None:
        self._members = _parse_instruments(self.instruments, "EqualWeightLotSip")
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
        if self._next_target is None:
            self._start_date = today
            self._sched_step = 0
            self._next_target = today
        assert self._start_date is not None
        if today < self._next_target:
            return False
        while self._next_target <= today:
            self._sched_step += 1
            self._next_target = _target_for_step(self._start_date, self._sched_step, count, unit)
        return True

    def on_bar(self, bar: Bar) -> None:
        new_day = bar.ts != self._last_day
        if new_day:
            if self._pending_rebalance and self._last_day is not None and self._enough_priced():
                self._rebalance(self._last_day.date(), self._session_idx)
            self._last_day = bar.ts
            self._session_idx += 1
            self._session_seen.clear()
            if self._start_date is None:
                self._start_date = bar.ts.date()
            if self._is_scheduled_session(bar.ts.date()):
                self._pending_rebalance = True

        if bar.instrument in self._members:
            self._closes[bar.instrument] = bar.close
            self._session_seen.add(bar.instrument)

        if (
            self._pending_rebalance
            and self._enough_priced()
            and len(self._session_seen) >= len(self._members)
        ):
            self._rebalance(bar.ts.date(), self._session_idx)

    def _effective_sip_cap(self) -> int | None:
        raw_no_of_sip = int(self.no_of_sip)
        if raw_no_of_sip >= 0:
            return raw_no_of_sip
        raw_max_sips = int(self.max_sips)
        return raw_max_sips if raw_max_sips > 0 else None

    def _rebalance(self, session_date: dt.date, session_idx: int) -> None:
        self._pending_rebalance = False
        self._last_rebalance_idx = session_idx
        priced = {m: self._closes[m] for m in self._members if m in self._closes}
        if not priced:
            return

        is_day0 = len(self.rebalance_plans) == 0
        init_cap = Decimal(str(self.initial_capital))
        day_allows_sip = (not is_day0) if init_cap > 0 else True

        sip_cap = self._effective_sip_cap()
        count_ok = (sip_cap is None) or (self.sips_executed < sip_cap)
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
                    priced,
                    pool_cash=self._pool_cash,
                    lots=active_lots,
                )
                if dropped:
                    self._ignored_symbols = dropped
                    self._members = [m for m in self._members if m not in dropped]
                    for sym in dropped:
                        priced.pop(sym, None)
                        self._closes.pop(sym, None)
                        self._session_seen.discard(sym)
                    priced = kept

        held = {m: self.position(m) for m in priced}
        plan = rebalance_equal_weight_lot_pool(
            prices=priced,
            held_quantities=held,
            pool_cash=self._pool_cash,
            lots=active_lots,
            basket_size=len(self._members),
            sweep_residual=bool(int(self.sweep_residual)),
        )
        if active_lots > 0:
            self.contributions.append((session_date, plan.sip_budget))
            self.lot_plans.append(plan.lot_plan)
        self.rebalance_plans.append(plan)

        # Execute sells before buys so sale proceeds fund buys.
        for sym, qty in sorted(plan.sells.items()):
            self.sell(sym, qty)
        for sym, qty in sorted(plan.buys.items()):
            self.buy(sym, qty)

        self._pool_cash = plan.cash_after

    def on_stop(self) -> None:
        """Flush a pending rebalance on the final partial session if any."""
        if self._pending_rebalance and self._last_day is not None and self._enough_priced():
            self._rebalance(self._last_day.date(), self._session_idx)

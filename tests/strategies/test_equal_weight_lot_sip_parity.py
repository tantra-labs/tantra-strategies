"""EqualWeightLotSip parity with tantra_examples & alpha30_equal_weight_lot_sip (gap 0021)."""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal
from pathlib import Path

from tantra_strategies import EqualWeightLotSip, SimulatedContext
from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.clock import parse_period_spec, periodic_sessions
from tantra_strategies.sdk.sizing import prune_unaffordable_first_sip

ROOT = Path(__file__).resolve().parent.parent.parent
EXAMPLES_ROOT = ROOT.parent / "tantra-examples"


def test_clock_periodic_sessions_cadences() -> None:
    assert parse_period_spec("2w") == (2, "w")
    assert parse_period_spec("1m") == (1, "m")
    assert parse_period_spec("3m") == (3, "m")
    assert parse_period_spec("10d") == (10, "d")

    cal = [
        dt.date(2025, 1, 1) + dt.timedelta(days=i)
        for i in range(95)
        if (dt.date(2025, 1, 1) + dt.timedelta(days=i)).weekday() < 5
    ]
    monthly = periodic_sessions(cal, dt.date(2025, 1, 1), dt.date(2025, 3, 31), "1m")
    assert monthly[0] == cal[0]
    assert monthly[1] >= dt.date(2025, 2, 1)
    assert monthly[2] >= dt.date(2025, 3, 1)

    biweekly = periodic_sessions(cal, dt.date(2025, 1, 1), dt.date(2025, 1, 31), "2w")
    assert len(biweekly) == 3


def test_prune_unaffordable_first_sip_drops_overpriced_names() -> None:
    prices = {
        "NSE:CHEAP": Decimal("100"),
        "NSE:MID": Decimal("200"),
        "NSE:EXPENSIVE": Decimal("50000"),
    }
    kept, dropped = prune_unaffordable_first_sip(prices, pool_cash=Decimal("0"), lots=Decimal("1"))
    # sum=50300, target_per_stock=16766.67 < 50000 -> EXPENSIVE dropped.
    assert dropped == ("NSE:EXPENSIVE",)
    assert set(kept) == {"NSE:CHEAP", "NSE:MID"}


def test_equal_weight_lot_sip_parity_with_examples_simulator() -> None:
    if str(EXAMPLES_ROOT) not in sys.path:
        sys.path.insert(0, str(EXAMPLES_ROOT))
    from tantra_examples.ewr.lot_sip import simulate_lot_sip

    symbols = ["NSE:AAA-EQ", "NSE:BBB-EQ", "NSE:EXP-EQ"]
    # Monthly sessions across Jan, Feb, Mar 2025 with EXP-EQ unaffordable at day 0.
    dates = [
        dt.date(2025, 1, 2),
        dt.date(2025, 1, 15),
        dt.date(2025, 2, 3),
        dt.date(2025, 2, 18),
        dt.date(2025, 3, 3),
        dt.date(2025, 3, 20),
    ]
    closes_by_date: dict[dt.date, dict[str, Decimal]] = {
        dt.date(2025, 1, 2): {
            "NSE:AAA-EQ": Decimal("100"),
            "NSE:BBB-EQ": Decimal("200"),
            "NSE:EXP-EQ": Decimal("25000"),
        },
        dt.date(2025, 1, 15): {
            "NSE:AAA-EQ": Decimal("105"),
            "NSE:BBB-EQ": Decimal("195"),
            "NSE:EXP-EQ": Decimal("25100"),
        },
        dt.date(2025, 2, 3): {
            "NSE:AAA-EQ": Decimal("110"),
            "NSE:BBB-EQ": Decimal("210"),
            "NSE:EXP-EQ": Decimal("25200"),
        },
        dt.date(2025, 2, 18): {
            "NSE:AAA-EQ": Decimal("120"),
            "NSE:BBB-EQ": Decimal("190"),
            "NSE:EXP-EQ": Decimal("25300"),
        },
        dt.date(2025, 3, 3): {
            "NSE:AAA-EQ": Decimal("130"),
            "NSE:BBB-EQ": Decimal("200"),
            "NSE:EXP-EQ": Decimal("25400"),
        },
        dt.date(2025, 3, 20): {
            "NSE:AAA-EQ": Decimal("125"),
            "NSE:BBB-EQ": Decimal("205"),
            "NSE:EXP-EQ": Decimal("25500"),
        },
    }
    ref = simulate_lot_sip(
        closes_by_date,
        symbols,
        start=dates[0],
        end=dates[-1],
        lots=Decimal("2"),
        sip_period="1m",
        no_of_sip=2,
        initial_corpus=Decimal("0"),
        sweep_residual=True,
        apply_costs=False,
        rebalance_after_sip=True,
        ignore_unaffordable=True,
    )

    bars = [
        Bar(
            instrument=sym,
            ts=dt.datetime.combine(d, dt.time(9, 15), tzinfo=dt.UTC),
            open=px,
            high=px,
            low=px,
            close=px,
            volume=1000,
            interval="1d",
        )
        for d in dates
        for sym, px in sorted(closes_by_date[d].items())
    ]
    ctx = SimulatedContext()
    strat = EqualWeightLotSip(
        instruments=", ".join(symbols),
        lots=2,
        sip_period="1m",
        no_of_sip=2,
        sweep_residual=1,
        rebalance_after_sip=1,
        ignore_unaffordable=1,
    )
    strat.run(ctx, bars)

    assert strat.sips_executed == ref.sips_executed == 2
    assert len(strat.rebalance_plans) == 3  # Jan, Feb (2 SIPs), Mar (post-SIP cashless rebalance)
    total_contrib = sum((amt for _, amt in strat.contributions), Decimal(0))
    assert Decimal(str(ref.total_invested)) == total_contrib
    actual_holdings = {sym: int(ctx.position(sym)) for sym in symbols if ctx.position(sym) > 0}
    assert actual_holdings == ref.final_holdings
    assert strat.ignored_symbols == ("NSE:EXP-EQ",)


def test_alpha30_equal_weight_lot_sip_catalog_step_registered() -> None:
    step_dir = ROOT / "catalog_steps" / "portfolio" / "alpha30_equal_weight_lot_sip"
    assert (step_dir / "step.toml").is_file()
    assert (step_dir / "config.toml").is_file()
    assert (step_dir / "strategy.py").is_file()

    reg = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
    entries = {s["name"]: s for s in reg["strategies"]}
    assert "alpha30_equal_weight_lot_sip" in entries
    assert entries["alpha30_equal_weight_lot_sip"]["category"] == "portfolio"

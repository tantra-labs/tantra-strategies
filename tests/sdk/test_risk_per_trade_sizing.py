"""Shared risk-per-trade sizing (gap 0011): golden vectors, wheel parity, invariants."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tantra import sizing as wheel_sizing

from tantra_strategies.sdk.sizing import risk_per_trade_qty

GOLDEN = Path(__file__).resolve().parent.parent / "golden" / "sizing_golden.json"
CASES: list[dict[str, Any]] = json.loads(GOLDEN.read_text())["cases"]


def _args(case: dict[str, Any]) -> dict[str, Decimal]:
    keys = ("equity", "risk_pct", "one_r", "lot", "entry", "max_fraction")
    return {k: Decimal(case[k]) for k in keys}


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['equity']}-{c['one_r']}-{c['lot']}")
def test_golden(case: dict[str, Any]) -> None:
    assert risk_per_trade_qty(**_args(case)) == Decimal(case["expected"])


@pytest.mark.parametrize("case", [c for c in CASES if c["parity_risk_budget"]])
def test_parity_with_wheel_risk_budget(case: dict[str, Any]) -> None:
    a = _args(case)
    wheel = wheel_sizing.risk_budget(
        a["equity"], a["risk_pct"] / Decimal(100), a["entry"], a["entry"] - a["one_r"]
    )
    assert risk_per_trade_qty(**a) == wheel


def _dec(lo: str, hi: str, places: int = 2) -> st.SearchStrategy[Decimal]:
    return st.decimals(min_value=Decimal(lo), max_value=Decimal(hi), places=places, allow_nan=False)


@given(
    equity=_dec("1000", "100000000"),
    risk_pct=_dec("0.1", "5"),
    one_r=_dec("0.05", "500"),
    lot=st.integers(min_value=1, max_value=1800).map(Decimal),
    entry=_dec("1", "100000"),
    max_fraction=_dec("0.05", "1"),
)
def test_invariants(
    equity: Decimal,
    risk_pct: Decimal,
    one_r: Decimal,
    lot: Decimal,
    entry: Decimal,
    max_fraction: Decimal,
) -> None:
    qty = risk_per_trade_qty(equity, risk_pct, one_r, lot, entry, max_fraction)
    assert qty >= 0
    assert qty % lot == 0
    assert qty * entry <= equity * max_fraction
    assert qty * one_r <= equity * risk_pct / Decimal(100)


def test_non_positive_inputs_size_to_zero() -> None:
    one = Decimal(1)
    assert risk_per_trade_qty(Decimal(100000), one, one, Decimal(0), Decimal(100), one) == 0
    assert risk_per_trade_qty(Decimal(100000), one, one, one, Decimal(0), one) == 0

"""Generate tests/golden/indicator_parity.json (deterministic, Decimal prec 28)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from tantra_library.indicators import (
    ADX,
    ATR,
    EMA,
    MACD,
    RSI,
    BollingerBands,
    Stochastic,
    Supertrend,
)
from tantra_library.primitives import SMA
from tantra_strategies.sdk.bar import Bar

OUT = Path(__file__).resolve().parent.parent / "tests" / "golden" / "indicator_parity.json"
PREC = 28
SPREAD = Decimal("0.35")
_TS = datetime(2024, 1, 1, tzinfo=UTC)


def _trend_chop(n: int) -> list[int]:
    out = []
    for i in range(n):
        out.append(10000 + 12 * i + ((i * 37) % 11 - 5) * 15 + (40 if (i // 7) % 2 else -40))
    return out


def _flat_gap_jump() -> list[int]:
    return [10000] * 30 + [10500] + [10500 + (k % 3) * 10 for k in range(1, 20)]


def _closes() -> dict[str, list[Decimal]]:
    cents = {
        "trend_chop_80": _trend_chop(80),
        "constant_40": [10000] * 40,
        "short_5": [10000, 10050, 9990, 10120, 10080],
        "flat_gap_jump": _flat_gap_jump(),
    }
    return {k: [Decimal(v) / 100 for v in vs] for k, vs in cents.items()}


def _bars(closes: list[Decimal]) -> list[list[Decimal]]:
    """Deterministic [open, high, low, close] rows derived from a close series."""
    rows = []
    prev = closes[0]
    for c in closes:
        o = prev
        rows.append([o, max(o, c) + SPREAD, min(o, c) - SPREAD, c])
        prev = c
    return rows


def make_bar(row: list[Decimal]) -> Bar:
    o, h, lo, c = row
    return Bar("X", _TS, o, h, lo, c, 1000)


def _s(x: Decimal) -> str:
    return str(x)


def _indicators() -> list[tuple[str, dict[str, Any], Any]]:
    return [
        ("SMA", {"period": 5}, lambda: SMA(5)),
        ("EMA", {"period": 10}, lambda: EMA(10)),
        ("RSI", {"period": 14}, lambda: RSI(14)),
        (
            "BollingerBands",
            {"period": 20, "deviations": "2"},
            lambda: BollingerBands(20, Decimal(2)),
        ),
        ("MACD", {"fast": 12, "slow": 26, "signal": 9}, lambda: MACD(12, 26, 9)),
        ("Supertrend", {"period": 10, "multiplier": "3"}, lambda: Supertrend(10, Decimal(3))),
        ("ATR", {"period": 14}, lambda: ATR(14)),
        ("ADX", {"period": 14}, lambda: ADX(14)),
        ("Stochastic", {"period": 14, "d_period": 3}, lambda: Stochastic(14, 3)),
    ]


BAR_INDICATORS = {"Supertrend", "ATR", "ADX", "Stochastic"}


def replay(name: str, ind: Any, closes: list[Decimal], bars: list[list[Decimal]]) -> list[Any]:
    rows: list[Any] = []
    for c, row in zip(closes, bars, strict=True):
        v = ind.update(make_bar(row) if name in BAR_INDICATORS else c)
        if v is None:
            rows.append(None)
        elif name == "BollingerBands":
            rows.append({"upper": _s(v.upper), "middle": _s(v.middle), "lower": _s(v.lower)})
        elif name == "MACD":
            rows.append({"macd": _s(v.macd), "signal": _s(v.signal), "histogram": _s(v.histogram)})
        elif name == "Stochastic":
            rows.append({"k": _s(v.k), "d": None if v.d is None else _s(v.d)})
        else:
            rows.append(_s(v))
    return rows


def build() -> dict[str, Any]:
    getcontext().prec = PREC
    cases = []
    for cname, closes in _closes().items():
        bars = _bars(closes)
        for name, params, factory in _indicators():
            cases.append(
                {
                    "case": cname,
                    "indicator": name,
                    "params": params,
                    "closes": [_s(c) for c in closes],
                    "bars": [[_s(x) for x in row] for row in bars],
                    "values": replay(name, factory(), closes, bars),
                }
            )
    return {
        "source": "tantra_library (tools/gen_indicator_golden.py), Decimal arithmetic",
        "decimal_prec": PREC,
        "cases": cases,
    }


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n")


if __name__ == "__main__":
    main()

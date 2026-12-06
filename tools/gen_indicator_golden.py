"""Generate tests/golden/indicator_parity.json (deterministic, Decimal prec 28)."""

from __future__ import annotations

import json
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from tantra_library.indicators import EMA, RSI, BollingerBands
from tantra_library.primitives import SMA

OUT = Path(__file__).resolve().parent.parent / "tests" / "golden" / "indicator_parity.json"
PREC = 28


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
    ]


def replay(name: str, ind: Any, closes: list[Decimal]) -> list[Any]:
    rows: list[Any] = []
    for c in closes:
        v = ind.update(c)
        if v is None:
            rows.append(None)
        elif name == "BollingerBands":
            rows.append({"upper": _s(v.upper), "middle": _s(v.middle), "lower": _s(v.lower)})
        else:
            rows.append(_s(v))
    return rows


def build() -> dict[str, Any]:
    getcontext().prec = PREC
    cases = []
    for cname, closes in _closes().items():
        for name, params, factory in _indicators():
            cases.append(
                {
                    "case": cname,
                    "indicator": name,
                    "params": params,
                    "closes": [_s(c) for c in closes],
                    "values": replay(name, factory(), closes),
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

"""Generate tests/golden/indicator_parity.json (deterministic, Decimal prec 28)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, getcontext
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
from tantra_library.primitives import RMA, SMA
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


# --- Reference implementations for gap 0016 step 4 (wheel delegation). Plain Decimal, no Rust. ---


class RocRef:
    """100 * (x - x[n]) / x[n]; a zero base yields no value (None)."""

    def __init__(self, n: int) -> None:
        self.n, self.w = n, []

    def update(self, x: Decimal) -> Decimal | None:
        self.w.append(x)
        if len(self.w) <= self.n:
            return None
        base = self.w[-self.n - 1]
        return None if base == 0 else Decimal(100) * (x - base) / base


class WmaRef:
    def __init__(self, n: int) -> None:
        self.n, self.w = n, []

    def update(self, x: Decimal) -> Decimal | None:
        self.w.append(x)
        self.w = self.w[-self.n :]
        if len(self.w) < self.n:
            return None
        num = sum((i + 1) * v for i, v in enumerate(self.w))
        return num / Decimal(self.n * (self.n + 1) // 2)


class HmaRef:
    """WMA(2*WMA(n//2) - WMA(n), round_half_up(sqrt(n))) (TradingView ta.hma)."""

    def __init__(self, n: int) -> None:
        root = int(Decimal(n).sqrt().quantize(Decimal(1), rounding=ROUND_HALF_UP))
        self.half, self.full = WmaRef(max(1, n // 2)), WmaRef(n)
        self.out = WmaRef(max(1, root))

    def update(self, x: Decimal) -> Decimal | None:
        h, f = self.half.update(x), self.full.update(x)
        if h is None or f is None:
            return None
        return self.out.update(2 * h - f)


class UoRef:
    """Ultimate Oscillator 7/14/28, BP = c - min(l, pc), TR = max(h, pc) - min(l, pc)."""

    def __init__(self) -> None:
        self.pc: Decimal | None = None
        self.bp: list[Decimal] = []
        self.tr: list[Decimal] = []

    def update(self, b: list[Decimal]) -> Decimal | None:
        _, h, lo, c = b
        pc, self.pc = self.pc, c
        if pc is None:
            return None
        self.bp.append(c - min(lo, pc))
        self.tr.append(max(h, pc) - min(lo, pc))
        if len(self.bp) < 28:
            return None

        def avg(n: int) -> Decimal:
            t = sum(self.tr[-n:])
            return sum(self.bp[-n:]) / t if t != 0 else Decimal(0)

        return Decimal(100) * (4 * avg(7) + 2 * avg(14) + avg(28)) / 7


class ChandelierRef:
    """long = HH(n) - mult*ATR(n); short = LL(n) + mult*ATR(n); value from bar n."""

    def __init__(self, n: int, mult: Decimal) -> None:
        self.n, self.mult, self.atr = n, mult, ATR(n)
        self.h: list[Decimal] = []
        self.lo: list[Decimal] = []

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        self.h.append(b[1])
        self.lo.append(b[2])
        a = self.atr.update(make_bar(b))
        if a is None or len(self.h) < self.n:
            return None
        return {
            "long_stop": _s(max(self.h[-self.n :]) - self.mult * a),
            "short_stop": _s(min(self.lo[-self.n :]) + self.mult * a),
        }


class KeltnerRef:
    """EMA(first seed, n) of close +/- mult * ATR(n)."""

    def __init__(self, n: int, mult: Decimal) -> None:
        self.mult, self.ema, self.atr = mult, EMA(n), ATR(n)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        m, a = self.ema.update(b[3]), self.atr.update(make_bar(b))
        if m is None or a is None:
            return None
        return {"upper": _s(m + self.mult * a), "middle": _s(m), "lower": _s(m - self.mult * a)}


class PsarRef:
    """Wilder Parabolic SAR: starts long on bar 2 with SAR = first low, EP = max high."""

    def __init__(self, start: Decimal, step: Decimal, cap: Decimal) -> None:
        self.start, self.step, self.cap = start, step, cap
        self.prev: tuple[Decimal, Decimal] | None = None
        self.sar: Decimal | None = None
        self.af, self.ep, self.up = start, Decimal(0), True

    def update(self, b: list[Decimal]) -> Decimal | None:
        h, lo = b[1], b[2]
        prev, self.prev = self.prev, (h, lo)
        if prev is None:
            return None
        ph, pl = prev
        if self.sar is None:
            self.sar, self.af, self.ep, self.up = pl, self.start, max(h, ph), True
            return self.sar
        nxt = self.sar + self.af * (self.ep - self.sar)
        if self.up and lo < nxt:
            self.up, self.sar, self.af, self.ep = False, self.ep, self.start, lo
        elif not self.up and h > nxt:
            self.up, self.sar, self.af, self.ep = True, self.ep, self.start, h
        else:
            self.sar = min(nxt, pl, lo) if self.up else max(nxt, ph, h)
            if self.up and h > self.ep:
                self.ep, self.af = h, min(self.af + self.step, self.cap)
            elif not self.up and lo < self.ep:
                self.ep, self.af = lo, min(self.af + self.step, self.cap)
        return self.sar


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
        ("ROC", {"period": 9}, lambda: RocRef(9)),
        ("RMA", {"period": 14}, lambda: RMA(14)),
        ("HMA", {"period": 14}, lambda: HmaRef(14)),
        ("UltimateOscillator", {"fast": 7, "middle": 14, "slow": 28}, UoRef),
        ("ChandelierExit", {"period": 22, "mult": "3"}, lambda: ChandelierRef(22, Decimal(3))),
        ("Keltner", {"period": 20, "mult": "2"}, lambda: KeltnerRef(20, Decimal(2))),
        (
            "ParabolicSar",
            {"start": "0.02", "step": "0.02", "cap": "0.2"},
            lambda: PsarRef(Decimal("0.02"), Decimal("0.02"), Decimal("0.2")),
        ),
    ]


BAR_INDICATORS = {"Supertrend", "ATR", "ADX", "Stochastic"}
# Reference classes taking a raw [o, h, l, c] row instead of a close or a Bar.
ROW_INDICATORS = {"UltimateOscillator", "ChandelierExit", "Keltner", "ParabolicSar"}


def replay(name: str, ind: Any, closes: list[Decimal], bars: list[list[Decimal]]) -> list[Any]:
    rows: list[Any] = []
    for c, row in zip(closes, bars, strict=True):
        if name in ROW_INDICATORS:
            v = ind.update(row)
        else:
            v = ind.update(make_bar(row) if name in BAR_INDICATORS else c)
        if v is None:
            rows.append(None)
        elif name == "BollingerBands":
            rows.append({"upper": _s(v.upper), "middle": _s(v.middle), "lower": _s(v.lower)})
        elif name == "MACD":
            rows.append({"macd": _s(v.macd), "signal": _s(v.signal), "histogram": _s(v.histogram)})
        elif isinstance(v, dict):
            rows.append(v)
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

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


# --- Batch-1 "no Rust twin" references (gap 0016): mirror the tantra-ffi wheel math, plain Decimal. ---


class EmaSmaRef:
    """EMA, alpha = 2/(n+1), seeded with the SMA of the first n values (wheel default seed)."""

    def __init__(self, n: int) -> None:
        self.n, self.a, self.w, self.v = n, Decimal(2) / (n + 1), [], None

    def update(self, x: Decimal) -> Decimal | None:
        if self.v is None:
            self.w.append(x)
            if len(self.w) < self.n:
                return None
            self.v = sum(self.w) / self.n
        else:
            self.v = self.a * x + (1 - self.a) * self.v
        return self.v


class DemaRef:
    def __init__(self, n: int) -> None:
        self.e1, self.e2 = EmaSmaRef(n), EmaSmaRef(n)

    def update(self, x: Decimal) -> Decimal | None:
        e1 = self.e1.update(x)
        if e1 is None:
            return None
        e2 = self.e2.update(e1)
        return None if e2 is None else 2 * e1 - e2


class TemaRef:
    def __init__(self, n: int) -> None:
        self.e1, self.e2, self.e3 = EmaSmaRef(n), EmaSmaRef(n), EmaSmaRef(n)

    def update(self, x: Decimal) -> Decimal | None:
        e1 = self.e1.update(x)
        if e1 is None:
            return None
        e2 = self.e2.update(e1)
        if e2 is None:
            return None
        e3 = self.e3.update(e2)
        return None if e3 is None else 3 * e1 - 3 * e2 + e3


class KamaRef:
    """Kaufman AMA: seeded with the close before the first computed bar (period + 1 bars)."""

    def __init__(self, n: int, fast: int, slow: int) -> None:
        self.n = n
        self.fa, self.sa = Decimal(2) / (fast + 1), Decimal(2) / (slow + 1)
        self.w: list[Decimal] = []
        self.v: Decimal | None = None

    def update(self, x: Decimal) -> Decimal | None:
        self.w.append(x)
        self.w = self.w[-(self.n + 1) :]
        if len(self.w) < self.n + 1:
            return None
        path = sum((abs(b - a) for a, b in zip(self.w, self.w[1:], strict=False)), Decimal(0))
        er = abs(x - self.w[0]) / path if path > 0 else Decimal(0)
        sc = (er * (self.fa - self.sa) + self.sa) ** 2
        prev = self.w[-2] if self.v is None else self.v
        self.v = prev + sc * (x - prev)
        return self.v


class LsmaRef:
    """Endpoint of the least-squares line over n bars, shifted back by offset bars."""

    def __init__(self, n: int, offset: int) -> None:
        self.n, self.k, self.w = n, n - 1 - offset, []

    def update(self, x: Decimal) -> Decimal | None:
        self.w = (self.w + [x])[-self.n :]
        if len(self.w) < self.n:
            return None
        n = self.n
        sx = Decimal(n * (n - 1)) / 2
        sxx = Decimal((n - 1) * n * (2 * n - 1)) / 6
        sy = sxy = Decimal(0)
        for i, y in enumerate(self.w):
            sy += y
            sxy += i * y
        slope = (n * sxy - sx * sy) / (n * sxx - sx * sx)
        return (sy - slope * sx) / n + slope * self.k


class McGinleyRef:
    """md += (c - md) / (k n (c/md)^4); ratio 1 if md <= 0; unchanged if divisor is 0."""

    def __init__(self, n: int, k: Decimal) -> None:
        self.n, self.k, self.v = n, k, None

    def update(self, x: Decimal) -> Decimal:
        if self.v is None:
            self.v = x
            return x
        md = self.v
        ratio = x / md if md > 0 else Decimal(1)
        den = self.k * self.n * ratio**4
        if den > 0:
            self.v = md + (x - md) / den
        return self.v


class VwmaRef:
    """sum(close*volume) / sum(volume) over n bars; the latest close if the window volume is 0."""

    def __init__(self, n: int) -> None:
        self.n, self.cv, self.v = n, [], []

    def update(self, c: Decimal, v: Decimal) -> Decimal | None:
        self.cv = (self.cv + [c * v])[-self.n :]
        self.v = (self.v + [v])[-self.n :]
        if len(self.cv) < self.n:
            return None
        vol = sum(self.v, Decimal(0))
        return c if vol == 0 else sum(self.cv, Decimal(0)) / vol


class MomentumRef:
    """x - x[length]."""

    def __init__(self, n: int) -> None:
        self.n, self.w = n, []

    def update(self, x: Decimal) -> Decimal | None:
        self.w = (self.w + [x])[-(self.n + 1) :]
        return x - self.w[0] if len(self.w) == self.n + 1 else None


class AwesomeRef:
    """SMA(fast) - SMA(slow) of the median price (high + low) / 2."""

    def __init__(self, fast: int, slow: int) -> None:
        self.f, self.s = SMA(fast), SMA(slow)

    def update(self, b: list[Decimal]) -> Decimal | None:
        m = (b[1] + b[2]) / 2
        f, s = self.f.update(m), self.s.update(m)
        return f - s if f is not None and s is not None else None


class ForceIndexRef:
    """EMA(sma seed, n) of (close - prev close) * volume; first value after n + 1 bars."""

    def __init__(self, n: int) -> None:
        self.ema, self.prev = EmaSmaRef(n), None

    def update(self, c: Decimal, v: Decimal) -> Decimal | None:
        prev, self.prev = self.prev, c
        return None if prev is None else self.ema.update((c - prev) * v)


class PvtRef:
    """Cumulative (close - prev) / prev * volume; first bar 0; term 0 if prev is 0."""

    def __init__(self) -> None:
        self.prev, self.v = None, Decimal(0)

    def update(self, c: Decimal, v: Decimal) -> Decimal:
        if self.prev:
            self.v += (c - self.prev) / self.prev * v
        self.prev = c
        return self.v


class AdRef:
    """Cumulative ((C-L)-(H-C))/(H-L) * V; 0 when H == L."""

    def __init__(self) -> None:
        self.v = Decimal(0)

    def update(self, b: list[Decimal], vol: Decimal) -> Decimal:
        h, lo, c = b[1], b[2], b[3]
        if h != lo:
            self.v += ((c - lo) - (h - c)) / (h - lo) * vol
        return self.v


def _volumes(cname: str, n: int) -> list[Decimal]:
    """Deterministic volumes; flat_gap_jump carries a zero-volume stretch (VWMA zero-window case)."""
    out = [Decimal(1000 + ((i * 37) % 13) * 100) for i in range(n)]
    if cname == "flat_gap_jump":
        for i in range(10, 22):
            out[i] = Decimal(0)
    return out


def _batch1() -> list[tuple[str, dict[str, Any], Any]]:
    return [
        ("WMA", {"period": 9}, lambda: WmaRef(9)),
        ("DEMA", {"period": 10}, lambda: DemaRef(10)),
        ("TEMA", {"period": 10}, lambda: TemaRef(10)),
        ("KAMA", {"period": 10, "fast": 2, "slow": 30}, lambda: KamaRef(10, 2, 30)),
        ("LSMA", {"period": 14, "offset": 2}, lambda: LsmaRef(14, 2)),
        ("McGinleyDynamic", {"period": 14, "k": "0.6"}, lambda: McGinleyRef(14, Decimal("0.6"))),
        ("VWMA", {"period": 10}, lambda: VwmaRef(10)),
        ("Momentum", {"period": 10}, lambda: MomentumRef(10)),
        ("AwesomeOscillator", {"fast": 5, "slow": 34}, lambda: AwesomeRef(5, 34)),
        ("ForceIndex", {"period": 13}, lambda: ForceIndexRef(13)),
        ("PriceVolumeTrend", {}, PvtRef),
        ("AccumulationDistribution", {}, AdRef),
    ]


# Batch-1 replay shape: close only / [o,h,l,c] row / (close, volume) / (row, volume).
_B1_ROW = {"AwesomeOscillator"}
_B1_CV = {"VWMA", "ForceIndex", "PriceVolumeTrend"}
_B1_ROWV = {"AccumulationDistribution"}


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


def replay_batch1(
    name: str, ind: Any, closes: list[Decimal], bars: list[list[Decimal]], vols: list[Decimal]
) -> list[Any]:
    """Replay a batch-1 reference indicator (shape depends on the kind, see _B1_*)."""
    vals: list[Any] = []
    for c, row, v in zip(closes, bars, vols, strict=True):
        if name in _B1_ROW:
            r = ind.update(row)
        elif name in _B1_CV:
            r = ind.update(c, v)
        elif name in _B1_ROWV:
            r = ind.update(row, v)
        else:
            r = ind.update(c)
        vals.append(None if r is None else _s(r))
    return vals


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
    for cname, closes in _closes().items():
        bars = _bars(closes)
        vols = _volumes(cname, len(closes))
        for name, params, factory in _batch1():
            vals = replay_batch1(name, factory(), closes, bars, vols)
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name in _B1_CV or name in _B1_ROWV:
                case["volumes"] = [_s(v) for v in vols]
            case["values"] = vals
            cases.append(case)
    return {
        "source": "tantra_library (tools/gen_indicator_golden.py), Decimal arithmetic",
        "decimal_prec": PREC,
        "cases": cases,
    }


def main() -> None:
    OUT.write_text(json.dumps(build(), indent=1) + "\n")


if __name__ == "__main__":
    main()

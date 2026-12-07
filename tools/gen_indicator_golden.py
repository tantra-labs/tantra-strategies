"""Generate tests/golden/indicator_parity.json (deterministic, Decimal prec 28)."""

from __future__ import annotations

import itertools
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


# --- Batch-1 "no Rust twin" references (gap 0016): mirror tantra-ffi wheel math, Decimal. ---


class EmaSmaRef:
    """EMA, alpha = 2/(n+1), seeded with the SMA of the first n values (wheel default seed)."""

    def __init__(self, n: int) -> None:
        self.n = n
        self.a = Decimal(2) / (n + 1)
        self.w: list[Decimal] = []
        self.v: Decimal | None = None

    def update(self, x: Decimal) -> Decimal | None:
        if self.v is None:
            self.w.append(x)
            if len(self.w) < self.n:
                return None
            self.v = sum(self.w, Decimal(0)) / self.n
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
        self.w = ([*self.w, x])[-self.n :]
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
        self.cv = ([*self.cv, c * v])[-self.n :]
        self.v = ([*self.v, v])[-self.n :]
        if len(self.cv) < self.n:
            return None
        vol = sum(self.v, Decimal(0))
        return c if vol == 0 else sum(self.cv, Decimal(0)) / vol


class MomentumRef:
    """x - x[length]."""

    def __init__(self, n: int) -> None:
        self.n, self.w = n, []

    def update(self, x: Decimal) -> Decimal | None:
        self.w = ([*self.w, x])[-(self.n + 1) :]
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
    """Deterministic volumes; flat_gap_jump has a zero-volume stretch (VWMA zero-window)."""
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


def _pop_stats(w: list[Decimal]) -> tuple[Decimal, Decimal]:
    """(mean, population standard deviation) of a full window, two-pass."""
    n = len(w)
    mean = sum(w, Decimal(0)) / n
    var = sum(((x - mean) ** 2 for x in w), Decimal(0)) / n
    return mean, var.sqrt()


class _Win:
    def __init__(self, n: int) -> None:
        self.n, self.w = n, []

    def push(self, x: Decimal) -> list[Decimal] | None:
        self.w = ([*self.w, x])[-self.n :]
        return self.w if len(self.w) == self.n else None


class StdRef:
    """Population standard deviation over n values."""

    def __init__(self, n: int) -> None:
        self.w = _Win(n)

    def update(self, x: Decimal) -> Decimal | None:
        w = self.w.push(x)
        return None if w is None else _pop_stats(w)[1]


class ZScoreRef:
    """(x - mean) / population stdev; 0 when the stdev is 0."""

    def __init__(self, n: int) -> None:
        self.w = _Win(n)

    def update(self, x: Decimal) -> Decimal | None:
        w = self.w.push(x)
        if w is None:
            return None
        mean, sd = _pop_stats(w)
        return (x - mean) / sd if sd > 0 else Decimal(0)


class BandwidthRef:
    """100 * (upper - lower) / middle with population-stdev bands; 0 if the middle is 0."""

    def __init__(self, n: int, k: Decimal) -> None:
        self.w, self.k = _Win(n), k

    def update(self, x: Decimal) -> Decimal | None:
        w = self.w.push(x)
        if w is None:
            return None
        mean, sd = _pop_stats(w)
        return Decimal(0) if mean == 0 else Decimal(100) * (2 * self.k * sd) / mean


class PercentBRef:
    """(x - lower) / (upper - lower); 0.5 when the bands have zero width."""

    def __init__(self, n: int, k: Decimal) -> None:
        self.w, self.k = _Win(n), k

    def update(self, x: Decimal) -> Decimal | None:
        w = self.w.push(x)
        if w is None:
            return None
        mean, sd = _pop_stats(w)
        width = 2 * self.k * sd
        return Decimal("0.5") if width == 0 else (x - (mean - self.k * sd)) / width


class EnvelopeRef:
    """MA(close, n) * (1 +/- percent/100); MA is SMA or SMA-seeded EMA."""

    def __init__(self, n: int, pct: Decimal, ma: str) -> None:
        self.ma = SMA(n) if ma == "sma" else EmaSmaRef(n)
        self.k = pct / 100

    def update(self, x: Decimal) -> dict[str, str] | None:
        m = self.ma.update(x)
        if m is None:
            return None
        return {"upper": _s(m * (1 + self.k)), "middle": _s(m), "lower": _s(m * (1 - self.k))}


def _ret(cur: Decimal, prev: Decimal) -> Decimal:
    return cur / prev - 1 if prev > 0 else Decimal(0)


class _PairRef:
    def __init__(self, n: int) -> None:
        self.n, self.prev, self.x, self.y = n, None, [], []

    def push(self, c: Decimal, b: Decimal) -> tuple[list[Decimal], list[Decimal]] | None:
        prev, self.prev = self.prev, (c, b)
        if prev is None:
            return None
        self.x = ([*self.x, _ret(c, prev[0])])[-self.n :]
        self.y = ([*self.y, _ret(b, prev[1])])[-self.n :]
        return (self.x, self.y) if len(self.x) == self.n else None


def _co(x: list[Decimal], y: list[Decimal]) -> tuple[Decimal, Decimal]:
    n = len(x)
    mx, my = sum(x, Decimal(0)) / n, sum(y, Decimal(0)) / n
    sxy = sum(((a - mx) * (b - my) for a, b in zip(x, y, strict=True)), Decimal(0))
    syy = sum(((b - my) ** 2 for b in y), Decimal(0))
    return sxy, syy


class CovarianceRef:
    """Sample covariance (n - 1) of asset and benchmark simple returns over n returns."""

    def __init__(self, n: int) -> None:
        self.p = _PairRef(n)

    def update(self, c: Decimal, b: Decimal) -> Decimal | None:
        r = self.p.push(c, b)
        return None if r is None else _co(*r)[0] / (self.p.n - 1)


class BetaRef:
    """cov(asset, bench) / var(bench) of simple returns over n returns; 0 if var is 0."""

    def __init__(self, n: int) -> None:
        self.p = _PairRef(n)

    def update(self, c: Decimal, b: Decimal) -> Decimal | None:
        r = self.p.push(c, b)
        if r is None:
            return None
        sxy, syy = _co(*r)
        return sxy / syy if syy > 0 else Decimal(0)


class ChaikinOscRef:
    """EMA(A/D, fast) - EMA(A/D, slow), SMA-seeded EMAs."""

    def __init__(self, fast: int, slow: int) -> None:
        self.ad, self.f, self.s = AdRef(), EmaSmaRef(fast), EmaSmaRef(slow)

    def update(self, b: list[Decimal], vol: Decimal) -> Decimal | None:
        ad = self.ad.update(b, vol)
        f, s = self.f.update(ad), self.s.update(ad)
        return None if f is None or s is None else f - s


class VolOscRef:
    """100 * (EMA(v, short) - EMA(v, long)) / EMA(v, long); 0 if the long EMA is 0."""

    def __init__(self, short: int, long: int) -> None:
        self.s, self.l = EmaSmaRef(short), EmaSmaRef(long)

    def update(self, v: Decimal) -> Decimal | None:
        s, lg = self.s.update(v), self.l.update(v)
        if s is None or lg is None:
            return None
        return Decimal(100) * (s - lg) / lg if lg != 0 else Decimal(0)


class EomRef:
    """SMA(n) of divisor * change(hl2) * (high - low) / volume; 0 for a zero-volume bar."""

    def __init__(self, n: int, divisor: Decimal) -> None:
        self.sma, self.d, self.prev = SMA(n), divisor, None

    def update(self, b: list[Decimal], vol: Decimal) -> Decimal | None:
        hl2 = (b[1] + b[2]) / 2
        prev, self.prev = self.prev, hl2
        if prev is None:
            return None
        eom = self.d * (hl2 - prev) * (b[1] - b[2]) / vol if vol != 0 else Decimal(0)
        return self.sma.update(eom)


class ChaikinVolRef:
    """Percent change over roc bars of the SMA-seeded EMA(high - low, n); 0 if the old EMA is 0."""

    def __init__(self, n: int, roc: int) -> None:
        self.e, self.roc, self.h = EmaSmaRef(n), roc, []

    def update(self, b: list[Decimal]) -> Decimal | None:
        e = self.e.update(b[1] - b[2])
        if e is None:
            return None
        self.h = ([*self.h, e])[-(self.roc + 1) :]
        if len(self.h) <= self.roc:
            return None
        old = self.h[0]
        return Decimal(0) if old == 0 else Decimal(100) * (e - old) / old


def _benchmarks(cname: str, n: int) -> list[Decimal]:
    """Deterministic benchmark closes; flat_gap_jump starts with a zero-variance stretch."""
    out = [Decimal(5000 + 9 * i + ((i * 53) % 19 - 9) * 11) / 100 for i in range(n)]
    if cname == "flat_gap_jump":
        for i in range(0, 30):
            out[i] = Decimal(100)
    return out


def _batch2() -> list[tuple[str, dict[str, Any], Any]]:
    return [
        ("BollingerBandwidth", {"period": 20, "mult": "2"}, lambda: BandwidthRef(20, Decimal(2))),
        ("BollingerPercentB", {"period": 20, "mult": "2"}, lambda: PercentBRef(20, Decimal(2))),
        (
            "Envelope",
            {"length": 20, "percent": "10", "ma_type": "sma"},
            lambda: EnvelopeRef(20, Decimal(10), "sma"),
        ),
        (
            "EnvelopeEma",
            {"length": 20, "percent": "10", "ma_type": "ema"},
            lambda: EnvelopeRef(20, Decimal(10), "ema"),
        ),
        ("StandardDeviation", {"length": 5}, lambda: StdRef(5)),
        ("ZScore", {"length": 20}, lambda: ZScoreRef(20)),
        ("Covariance", {"length": 20}, lambda: CovarianceRef(20)),
        ("Beta", {"length": 20}, lambda: BetaRef(20)),
        ("ChaikinOscillator", {"fast": 3, "slow": 10}, lambda: ChaikinOscRef(3, 10)),
        ("VolumeOscillator", {"short": 5, "long": 10}, lambda: VolOscRef(5, 10)),
        (
            "EaseOfMovement",
            {"period": 14, "divisor": "10000"},
            lambda: EomRef(14, Decimal(10000)),
        ),
        ("ChaikinVolatility", {"length": 10, "roc_length": 10}, lambda: ChaikinVolRef(10, 10)),
    ]


# Batch-2 replay shape: row only / (row, volume) / volume only / (close, benchmark) / dict output.
_B2_ROW = {"ChaikinVolatility"}
_B2_ROWV = {"ChaikinOscillator", "EaseOfMovement"}
_B2_V = {"VolumeOscillator"}
_B2_PAIR = {"Covariance", "Beta"}
_B2_DICT = {"Envelope", "EnvelopeEma"}


def replay_batch2(
    name: str,
    ind: Any,
    closes: list[Decimal],
    bars: list[list[Decimal]],
    vols: list[Decimal],
    bench: list[Decimal],
) -> list[Any]:
    """Replay a batch-2 reference indicator (shape depends on the kind, see _B2_*)."""
    vals: list[Any] = []
    for c, row, v, b in zip(closes, bars, vols, bench, strict=True):
        if name in _B2_ROW:
            r = ind.update(row)
        elif name in _B2_ROWV:
            r = ind.update(row, v)
        elif name in _B2_V:
            r = ind.update(v)
        elif name in _B2_PAIR:
            r = ind.update(c, b)
        else:
            r = ind.update(c)
        vals.append(r if name in _B2_DICT or r is None else _s(r))
    return vals


# --- Batch-3 "no Rust twin" references (gap 0016): mirror tantra-ffi wheel math, Decimal. ---


def _ma_ref(kind: str, n: int) -> Any:
    return {"sma": SMA, "ema": EmaSmaRef, "rma": RMA}[kind](n)


class StochRsiRef:
    """Stochastic of Wilder RSI over stoch_length; K = SMA(raw, k), D = SMA(K, d); flat window 0."""

    def __init__(self, rl: int, sl: int, ks: int, ds: int) -> None:
        self.rsi, self.sl, self.w = RSI(rl), sl, []
        self.k, self.d = SMA(ks), SMA(ds)

    def update(self, c: Decimal) -> dict[str, str] | None:
        r = self.rsi.update(c)
        if r is None:
            return None
        self.w = ([*self.w, r])[-self.sl :]
        if len(self.w) < self.sl:
            return None
        hi, lo = max(self.w), min(self.w)
        k = self.k.update(Decimal(100) * (r - lo) / (hi - lo) if hi != lo else Decimal(0))
        d = self.d.update(k) if k is not None else None
        return None if k is None or d is None else {"k": _s(k), "d": _s(d)}


class ConnorsRef:
    """mean(RSI(close), RSI(up/down streak), PercentRank(1-bar ROC over rank_length))."""

    def __init__(self, rl: int, sl: int, rank: int) -> None:
        self.rsi, self.srsi, self.rank = RSI(rl), RSI(sl), rank
        self.prev: Decimal | None = None
        self.streak = 0
        self.rocs: list[Decimal] = []

    def update(self, c: Decimal) -> Decimal | None:
        r = self.rsi.update(c)
        prev, self.prev = self.prev, c
        if prev is None:
            return None
        if c > prev:
            self.streak = self.streak + 1 if self.streak > 0 else 1
        elif c < prev:
            self.streak = self.streak - 1 if self.streak < 0 else -1
        else:
            self.streak = 0
        sr = self.srsi.update(Decimal(self.streak))
        roc = Decimal(100) * (c - prev) / prev if prev != 0 else Decimal(0)
        rank = None
        if len(self.rocs) == self.rank:
            rank = Decimal(100) * sum(1 for v in self.rocs if v <= roc) / self.rank
        self.rocs = ([*self.rocs, roc])[-self.rank :]
        return None if r is None or sr is None or rank is None else (r + sr + rank) / 3


class TsiRef:
    """100 * EMA_s(EMA_l(dx)) / EMA_s(EMA_l(|dx|)) (SMA-seeded EMAs); 0 on a zero denominator."""

    def __init__(self, long: int, short: int, sig: int) -> None:
        self.prev: Decimal | None = None
        self.n1, self.n2 = EmaSmaRef(long), EmaSmaRef(short)
        self.d1, self.d2 = EmaSmaRef(long), EmaSmaRef(short)
        self.sig = EmaSmaRef(sig)

    def update(self, c: Decimal) -> dict[str, str] | None:
        prev, self.prev = self.prev, c
        if prev is None:
            return None
        dx = c - prev
        n, d = self.n1.update(dx), self.d1.update(abs(dx))
        if n is None or d is None:
            return None
        n2, d2 = self.n2.update(n), self.d2.update(d)
        if n2 is None or d2 is None:
            return None
        t = Decimal(100) * n2 / d2 if d2 != 0 else Decimal(0)
        s = self.sig.update(t)
        return None if s is None else {"tsi": _s(t), "signal": _s(s)}


class KdjRef:
    """RSV over fastk bars (0 on a flat window); K = MA(RSV), D = MA(K), J = 3K - 2D."""

    def __init__(self, fastk: int, slowk: int, slowd: int, kma: str, dma: str) -> None:
        self.n, self.h, self.lo = fastk, [], []
        self.k, self.d = _ma_ref(kma, slowk), _ma_ref(dma, slowd)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        self.h = ([*self.h, b[1]])[-self.n :]
        self.lo = ([*self.lo, b[2]])[-self.n :]
        if len(self.h) < self.n:
            return None
        hh, ll = max(self.h), min(self.lo)
        k = self.k.update((b[3] - ll) / (hh - ll) * Decimal(100) if hh != ll else Decimal(0))
        d = self.d.update(k) if k is not None else None
        if k is None or d is None:
            return None
        return {"k": _s(k), "d": _s(d), "j": _s(3 * k - 2 * d)}


class CoppockRef:
    """WMA(ROC(long) + ROC(short), wma_length), ROC in percent."""

    def __init__(self, wma: int, long: int, short: int) -> None:
        self.a, self.b, self.w = RocRef(long), RocRef(short), WmaRef(wma)

    def update(self, c: Decimal) -> Decimal | None:
        a, b = self.a.update(c), self.b.update(c)
        return None if a is None or b is None else self.w.update(a + b)


def _swma(w: list[Decimal]) -> Decimal:
    return (w[0] + 2 * w[1] + 2 * w[2] + w[3]) / 6


class RvgiRef:
    """SMA(SWMA(close - open), n) / SMA(SWMA(high - low), n); signal = SWMA(rvgi); 0 on zero den."""

    def __init__(self, n: int) -> None:
        self.co, self.hl, self.r = [], [], []
        self.num, self.den = SMA(n), SMA(n)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        self.co = ([*self.co, b[3] - b[0]])[-4:]
        self.hl = ([*self.hl, b[1] - b[2]])[-4:]
        if len(self.co) < 4:
            return None
        n, d = self.num.update(_swma(self.co)), self.den.update(_swma(self.hl))
        if n is None or d is None:
            return None
        self.r = ([*self.r, n / d if d != 0 else Decimal(0)])[-4:]
        if len(self.r) < 4:
            return None
        return {"rvgi": _s(self.r[-1]), "signal": _s(_swma(self.r))}


class ChandeKrollRef:
    """long = max over q of (HH(p) - x ATR(p)); short = min over q of (LL(p) + x ATR(p))."""

    def __init__(self, p: int, x: Decimal, q: int) -> None:
        self.p, self.x, self.q, self.atr = p, x, q, ATR(p)
        self.h, self.lo, self.hs, self.ls = [], [], [], []

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        self.h = ([*self.h, b[1]])[-self.p :]
        self.lo = ([*self.lo, b[2]])[-self.p :]
        a = self.atr.update(make_bar(b))
        if a is None:
            return None
        self.hs = ([*self.hs, max(self.h) - self.x * a])[-self.q :]
        self.ls = ([*self.ls, min(self.lo) + self.x * a])[-self.q :]
        if len(self.hs) < self.q:
            return None
        return {"long_stop": _s(max(self.hs)), "short_stop": _s(min(self.ls))}


class AdLineRef:
    """Cumulative advances - declines."""

    def __init__(self) -> None:
        self.t = Decimal(0)

    def update(self, adv: Decimal, dec: Decimal) -> Decimal:
        self.t += adv - dec
        return self.t


class McClellanRef:
    """EMA(fast) - EMA(slow) of net advances, both seeded with the first value (0 on bar 1)."""

    def __init__(self, fast: int, slow: int) -> None:
        self.f, self.s = EMA(fast), EMA(slow)

    def update(self, adv: Decimal, dec: Decimal) -> Decimal:
        f, s = self.f.update(adv - dec), self.s.update(adv - dec)
        return f - s if f is not None and s is not None else Decimal(0)


class TrinRef:
    """(advances / declines) / (adv_volume / dec_volume); neutral 1 if any denominator part <= 0."""

    def update(self, adv: Decimal, dec: Decimal, av: Decimal, dv: Decimal) -> Decimal:
        if dec <= 0 or av <= 0 or dv <= 0:
            return Decimal(1)
        return (adv / dec) / (av / dv)


class UdvrRef:
    """adv_volume / dec_volume; neutral 1 when dec_volume <= 0."""

    def update(self, av: Decimal, dv: Decimal) -> Decimal:
        return av / dv if dv > 0 else Decimal(1)


class PcrRef:
    """SMA(smoothing) of put / call volume; a bar with call volume <= 0 counts as 1."""

    def __init__(self, n: int) -> None:
        self.sma = SMA(n)

    def update(self, put: Decimal, call: Decimal) -> Decimal | None:
        return self.sma.update(put / call if call > 0 else Decimal(1))


def _breadth(cname: str, n: int) -> dict[str, list[Decimal]]:
    """Deterministic breadth series; flat_gap_jump carries a zero declines/volume/call stretch."""
    out = {
        "advances": [Decimal(100 + (i * 37) % 53) for i in range(n)],
        "declines": [Decimal(80 + (i * 29) % 61) for i in range(n)],
        "adv_volume": [Decimal(1_000_000 + ((i * 41) % 17) * 50_000) for i in range(n)],
        "dec_volume": [Decimal(900_000 + ((i * 23) % 19) * 40_000) for i in range(n)],
        "put_volume": [Decimal(5000 + ((i * 31) % 23) * 120) for i in range(n)],
        "call_volume": [Decimal(6000 + ((i * 17) % 29) * 100) for i in range(n)],
    }
    if cname == "flat_gap_jump":
        for i in range(10, 22):
            out["declines"][i] = Decimal(0)
            out["dec_volume"][i] = Decimal(0)
            out["call_volume"][i] = Decimal(0)
    return out


def _batch3() -> list[tuple[str, dict[str, Any], Any]]:
    kdj = {"fastk": 9, "slowk": 3, "slowd": 3}
    return [
        (
            "StochRsi",
            {"rsi_length": 14, "stoch_length": 14, "k_smooth": 3, "d_smooth": 3},
            lambda: StochRsiRef(14, 14, 3, 3),
        ),
        (
            "ConnorsRsi",
            {"rsi_length": 3, "streak_length": 2, "rank_length": 20},
            lambda: ConnorsRef(3, 2, 20),
        ),
        ("Tsi", {"long": 25, "short": 13, "signal": 13}, lambda: TsiRef(25, 13, 13)),
        (
            "Kdj",
            {**kdj, "slowk_ma": "sma", "slowd_ma": "sma"},
            lambda: KdjRef(9, 3, 3, "sma", "sma"),
        ),
        (
            "KdjMixed",
            {**kdj, "slowk_ma": "ema", "slowd_ma": "rma"},
            lambda: KdjRef(9, 3, 3, "ema", "rma"),
        ),
        (
            "CoppockCurve",
            {"wma_length": 10, "long_roc": 14, "short_roc": 11},
            lambda: CoppockRef(10, 14, 11),
        ),
        ("RelativeVigorIndex", {"length": 10}, lambda: RvgiRef(10)),
        (
            "ChandeKrollStop",
            {"p": 10, "x": "1", "q": 9},
            lambda: ChandeKrollRef(10, Decimal(1), 9),
        ),
        ("AdvanceDeclineLine", {}, AdLineRef),
        ("McClellanOscillator", {"fast": 19, "slow": 39}, lambda: McClellanRef(19, 39)),
        ("Trin", {}, TrinRef),
        ("UpDownVolumeRatio", {}, UdvrRef),
        ("PutCallRatio", {"smoothing": 3}, lambda: PcrRef(3)),
    ]


# Batch-3 replay shape: close only (default) / [o,h,l,c] row / named breadth inputs.
_B3_ROW = {"Kdj", "KdjMixed", "RelativeVigorIndex", "ChandeKrollStop"}
_B3_INPUTS = {
    "AdvanceDeclineLine": ("advances", "declines"),
    "McClellanOscillator": ("advances", "declines"),
    "Trin": ("advances", "declines", "adv_volume", "dec_volume"),
    "UpDownVolumeRatio": ("adv_volume", "dec_volume"),
    "PutCallRatio": ("put_volume", "call_volume"),
}


def replay_batch3(
    name: str,
    ind: Any,
    closes: list[Decimal],
    bars: list[list[Decimal]],
    inputs: dict[str, list[Decimal]],
) -> list[Any]:
    """Replay a batch-3 reference indicator (shape depends on the kind, see _B3_*)."""
    vals: list[Any] = []
    for i, (c, row) in enumerate(zip(closes, bars, strict=True)):
        if name in _B3_ROW:
            r = ind.update(row)
        elif name in _B3_INPUTS:
            r = ind.update(*(inputs[k][i] for k in _B3_INPUTS[name]))
        else:
            r = ind.update(c)
        vals.append(r if r is None or isinstance(r, dict) else _s(r))
    return vals


# --- Batch-4 "no Rust twin" references (gap 0016): mirror tantra-ffi wheel math, Decimal. ---
# Transcendental results (exp/ln/log10 in Alma/Hurst/HistoricalVolatility/Choppiness) are compared
# with a declared absolute tolerance of 1e-12 by the Rust and wheel parity tests (_B4_TOL_KINDS).
# Statistics are two-pass over the window (the wheel's O(1) running-sum variants lose precision).

_B4_TOL_KINDS = ("Alma", "HurstExponent", "HistoricalVolatility", "ChoppinessIndex")
_B4_TOL = "1e-12"


class AlmaRef:
    """Gaussian-weighted MA: w_i = exp(-(i-m)^2 / (2 s^2)), m = floor(offset*(n-1)), s = n/sigma."""

    def __init__(self, n: int, offset: Decimal, sigma: Decimal) -> None:
        m = (offset * (n - 1)).quantize(Decimal(1), rounding="ROUND_FLOOR")
        s = Decimal(n) / sigma
        w = [(-((Decimal(i) - m) ** 2) / (2 * s * s)).exp() for i in range(n)]
        tot = sum(w, Decimal(0))
        self.w, self.win = [v / tot for v in w], _Win(n)

    def update(self, x: Decimal) -> Decimal | None:
        win = self.win.push(x)
        return (
            None
            if win is None
            else sum((a * b for a, b in zip(self.w, win, strict=True)), Decimal(0))
        )


class HurstRef:
    """Single-window R/S Hurst: ln(R/S)/ln(n) over n = length-1 increments, clamped to [0, 1]."""

    def __init__(self, length: int) -> None:
        self.win = _Win(length)

    def update(self, x: Decimal) -> Decimal | None:
        w = self.win.push(x)
        if w is None:
            return None
        d = [b - a for a, b in itertools.pairwise(w)]
        n = len(d)
        m = sum(d, Decimal(0)) / n
        s = (sum(((v - m) ** 2 for v in d), Decimal(0)) / n).sqrt()
        cum, lo, hi = Decimal(0), Decimal(0), Decimal(0)
        for v in d:
            cum += v - m
            lo, hi = min(lo, cum), max(hi, cum)
        r = hi - lo
        if s <= 0 or r <= 0:
            return Decimal("0.5")
        return max(Decimal(0), min(Decimal(1), (r / s).ln() / Decimal(n).ln()))


class HistVolRef:
    """100 * population stdev of ln(close/prev) over n returns * sqrt(periods_per_year)."""

    def __init__(self, n: int, ppy: Decimal) -> None:
        self.ppy, self.prev, self.win = ppy, None, _Win(n)

    def update(self, x: Decimal) -> Decimal | None:
        prev, self.prev = self.prev, x
        if prev is None:
            return None
        r = (x / prev).ln() if x > 0 and prev > 0 else Decimal(0)
        w = self.win.push(r)
        return None if w is None else Decimal(100) * _pop_stats(w)[1] * self.ppy.sqrt()


class ChopRef:
    """100 * log10(sum(TR, n) / (highest high - lowest low)) / log10(n); first TR = high - low."""

    def __init__(self, n: int) -> None:
        self.n, self.prev = n, None
        self.tr, self.h, self.l = _Win(n), _Win(n), _Win(n)

    def update(self, b: list[Decimal]) -> Decimal | None:
        h, lo, c = b[1], b[2], b[3]
        prev, self.prev = self.prev, c
        tr = h - lo if prev is None else max(h - lo, abs(h - prev), abs(lo - prev))
        wt, wh, wl = self.tr.push(tr), self.h.push(h), self.l.push(lo)
        if wt is None or wh is None or wl is None:
            return None
        rng, total = max(wh) - min(wl), sum(wt, Decimal(0))
        if rng <= 0 or total <= 0:
            return Decimal(0)
        return Decimal(100) * (total / rng).log10() / Decimal(self.n).log10()


class CorrRef:
    """Pearson correlation of close vs benchmark over n bars, clamped to [-1, 1]; 0 if flat."""

    def __init__(self, n: int) -> None:
        self.x, self.y = _Win(n), _Win(n)

    def update(self, x: Decimal, y: Decimal) -> Decimal | None:
        wx, wy = self.x.push(x), self.y.push(y)
        if wx is None or wy is None:
            return None
        n = len(wx)
        mx, my = sum(wx, Decimal(0)) / n, sum(wy, Decimal(0)) / n
        cov = sum(((a - mx) * (b - my) for a, b in zip(wx, wy, strict=True)), Decimal(0))
        vx = sum(((a - mx) ** 2 for a in wx), Decimal(0))
        vy = sum(((b - my) ** 2 for b in wy), Decimal(0))
        if vx <= 0 or vy <= 0:
            return Decimal(0)
        r = cov / (vx * vy).sqrt()
        return Decimal(1) if r > 1 else max(r, Decimal(-1))


class FractalsRef:
    """5-bar Williams fractals, flags (1/0) for bar t-2: strictly beyond the two bars each side."""

    def __init__(self) -> None:
        self.h, self.l = _Win(5), _Win(5)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        h, lo = self.h.push(b[1]), self.l.push(b[2])
        if h is None or lo is None:
            return None
        up = all(h[2] > h[i] for i in (0, 1, 3, 4))
        down = all(lo[2] < lo[i] for i in (0, 1, 3, 4))
        return {"up": "1" if up else "0", "down": "1" if down else "0"}


_FIB = ("l0", "l236", "l382", "l500", "l618", "l786", "l1000")
_FIB_RATIOS = (
    Decimal(0), Decimal("0.236"), Decimal("0.382"), Decimal("0.5"),
    Decimal("0.618"), Decimal("0.786"), Decimal(1),
)  # fmt: skip


class FibRef:
    """Levels of the rolling n-bar range: highest high - range * ratio."""

    def __init__(self, n: int) -> None:
        self.h, self.l = _Win(n), _Win(n)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        h, lo = self.h.push(b[1]), self.l.push(b[2])
        if h is None or lo is None:
            return None
        hi, low = max(h), min(lo)
        rng = hi - low
        return {k: _s(hi - rng * r) for k, r in zip(_FIB, _FIB_RATIOS, strict=True)}


class LinRegRef:
    """Least-squares line over n closes: end value, slope, end +/- dev * population residual std."""

    def __init__(self, n: int, up: Decimal, lo: Decimal) -> None:
        self.n, self.up, self.lo, self.win = n, up, lo, _Win(n)

    def update(self, x: Decimal) -> dict[str, str] | None:
        w = self.win.push(x)
        if w is None:
            return None
        n = self.n
        sx = Decimal(n * (n - 1)) / 2
        sxx = Decimal((n - 1) * n * (2 * n - 1)) / 6
        sy = sum(w, Decimal(0))
        sxy = sum((Decimal(i) * y for i, y in enumerate(w)), Decimal(0))
        slope = (n * sxy - sx * sy) / (n * sxx - sx * sx)
        icpt = (sy - slope * sx) / n
        sse = sum(((y - (icpt + slope * i)) ** 2 for i, y in enumerate(w)), Decimal(0))
        std = (sse / n).sqrt()
        end = icpt + slope * (n - 1)
        return {
            "value": _s(end),
            "slope": _s(slope),
            "upper": _s(end + self.up * std),
            "lower": _s(end - self.lo * std),
        }


class KlingerRef:
    """Signed volume (+V if hlc3 >= prev) -> SMA-seeded EMA(fast) - EMA(slow), EMA signal."""

    def __init__(self, fast: int, slow: int, signal: int) -> None:
        self.f, self.s, self.sig, self.prev = (
            EmaSmaRef(fast),
            EmaSmaRef(slow),
            EmaSmaRef(signal),
            None,
        )

    def update(self, b: list[Decimal], vol: Decimal) -> dict[str, str] | None:
        tp = (b[1] + b[2] + b[3]) / 3
        prev, self.prev = self.prev, tp
        if prev is None:
            return None
        sv = vol if tp >= prev else -vol
        f, s = self.f.update(sv), self.s.update(sv)
        if f is None or s is None:
            return None
        k = f - s
        sig = self.sig.update(k)
        return None if sig is None else {"klinger": _s(k), "signal": _s(sig)}


class _AtrFirstRef:
    """Wilder ATR, first TR = high - low, SMA seed over the first n true ranges."""

    def __init__(self, n: int) -> None:
        self.n, self.prev, self.seed, self.v = n, None, [], None

    def update(self, h: Decimal, lo: Decimal, c: Decimal) -> Decimal | None:
        prev, self.prev = self.prev, c
        tr = h - lo if prev is None else max(h - lo, abs(h - prev), abs(lo - prev))
        if self.v is None:
            self.seed.append(tr)
            if len(self.seed) < self.n:
                return None
            self.v = sum(self.seed, Decimal(0)) / self.n
        else:
            self.v = (self.v * (self.n - 1) + tr) / self.n
        return self.v


class VolStopRef:
    """ATR trailing volatility stop; direction +1 = uptrend (stop below close), -1 = downtrend."""

    def __init__(self, n: int, mult: Decimal) -> None:
        self.atr, self.mult, self.started, self.up = _AtrFirstRef(n), mult, False, True
        self.mx = self.mn = self.stop = Decimal(0)

    def update(self, b: list[Decimal]) -> dict[str, str] | None:
        c = b[3]
        atr = self.atr.update(b[1], b[2], c)
        if atr is None:
            return None
        m = self.mult * atr
        if not self.started:
            self.started = True
            self.mx = self.mn = c
            self.stop = c - m
        self.mx, self.mn = max(self.mx, c), min(self.mn, c)
        if self.up:
            self.stop = max(self.stop, self.mx - m)
        else:
            self.stop = min(self.stop, self.mn + m)
        up = c - self.stop >= 0
        if up != self.up:
            self.mx = self.mn = c
            self.stop = c - m if up else c + m
            self.up = up
        return {"value": _s(self.stop), "direction": "1" if self.up else "-1"}


def _batch4_closes() -> dict[str, list[Decimal]]:
    """The shared close series plus a zigzag that produces Williams fractals and stop flips."""
    zig = []
    for i in range(60):
        t = i % 16
        zig.append(Decimal(10000 + (t if t <= 8 else 16 - t) * 90 + ((i * 7) % 5) * 10) / 100)
    return {**_closes(), "zigzag_60": zig}


def _bars4(closes: list[Decimal]) -> list[list[Decimal]]:
    """[open, high, low, close] rows centred on the close with a deterministic wick jitter.

    Unlike `_bars` (whose high/low tie with the neighbouring bar at every local close extreme)
    these rows can form strict 5-bar Williams fractals.
    """
    rows = []
    prev = closes[0]
    for i, c in enumerate(closes):
        hi = c + SPREAD + Decimal((i * 3) % 4) / 10
        lo = c - SPREAD - Decimal((i * 5) % 3) / 10
        rows.append([prev, max(hi, prev), min(lo, prev), c])
        prev = c
    return rows


def _batch4() -> list[tuple[str, dict[str, Any], Any]]:
    return [
        (
            "Alma",
            {"period": 9, "offset": "0.85", "sigma": "6"},
            lambda: AlmaRef(9, Decimal("0.85"), Decimal(6)),
        ),
        ("HurstExponent", {"length": 20}, lambda: HurstRef(20)),
        (
            "HistoricalVolatility",
            {"length": 10, "periods_per_year": "252"},
            lambda: HistVolRef(10, Decimal(252)),
        ),
        ("ChoppinessIndex", {"length": 14}, lambda: ChopRef(14)),
        ("Correlation", {"length": 20}, lambda: CorrRef(20)),
        ("WilliamsFractals", {}, FractalsRef),
        ("FibonacciRetracement", {"length": 20}, lambda: FibRef(20)),
        (
            "LinearRegression",
            {"length": 20, "upper_deviation": "2", "lower_deviation": "1.5"},
            lambda: LinRegRef(20, Decimal(2), Decimal("1.5")),
        ),
        (
            "KlingerOscillator",
            {"fast": 5, "slow": 10, "signal": 4},
            lambda: KlingerRef(5, 10, 4),
        ),
        ("VolatilityStop", {"length": 10, "mult": "2"}, lambda: VolStopRef(10, Decimal(2))),
    ]


# Batch-4 replay shape: close only (default) / [o,h,l,c] row / (row, volume) / (close, benchmark).
_B4_ROW = {"ChoppinessIndex", "WilliamsFractals", "FibonacciRetracement", "VolatilityStop"}
_B4_ROWV = {"KlingerOscillator"}
_B4_PAIR = {"Correlation"}


def replay_batch4(
    name: str,
    ind: Any,
    closes: list[Decimal],
    bars: list[list[Decimal]],
    vols: list[Decimal],
    bench: list[Decimal],
) -> list[Any]:
    """Replay a batch-4 reference indicator (shape depends on the kind, see _B4_*)."""
    vals: list[Any] = []
    for c, row, v, b in zip(closes, bars, vols, bench, strict=True):
        if name in _B4_ROW:
            r = ind.update(row)
        elif name in _B4_ROWV:
            r = ind.update(row, v)
        elif name in _B4_PAIR:
            r = ind.update(c, b)
        else:
            r = ind.update(c)
        vals.append(r if r is None or isinstance(r, dict) else _s(r))
    return vals


class MfiRef:
    """Standard Money Flow Index on tp*v split by tp vs prev (50 if 0 flow, 100 if + only)."""

    def __init__(self, n: int) -> None:
        self.n, self.prev, self.pos, self.neg = n, None, [], []

    def update(self, row: list[Decimal], vol: Decimal) -> Decimal | None:
        tp = (row[1] + row[2] + row[3]) / 3
        prev, self.prev = self.prev, tp
        if prev is None:
            return None
        raw = tp * vol
        self.pos = ([*self.pos, raw if tp > prev else Decimal(0)])[-self.n :]
        self.neg = ([*self.neg, raw if tp < prev else Decimal(0)])[-self.n :]
        if len(self.pos) < self.n:
            return None
        pos, neg = sum(self.pos, Decimal(0)), sum(self.neg, Decimal(0))
        if neg == 0:
            return Decimal(50) if pos == 0 else Decimal(100)
        return Decimal(100) - Decimal(100) / (Decimal(1) + pos / neg)


def _batch5() -> list[tuple[str, dict[str, Any], Any]]:
    return [("MFI", {"period": 14}, lambda: MfiRef(14))]


def replay_batch5(
    name: str, ind: Any, closes: list[Decimal], bars: list[list[Decimal]], vols: list[Decimal]
) -> list[Any]:
    """Replay a batch-5 reference indicator (MFI takes a row and volume)."""
    vals: list[Any] = []
    for row, v in zip(bars, vols, strict=True):
        r = ind.update(row, v)
        vals.append(None if r is None else _s(r))
    return vals


class KstRef:
    """KST: sum(w * SMA(ROC(r_i), s_i)) for w=1..4, signal=SMA(kst)."""

    def __init__(self, rocs: tuple[int, ...], smas: tuple[int, ...], signal: int) -> None:
        self.rocs = [RocRef(r) for r in rocs]
        self.smas = [SMA(s) for s in smas]
        self.sig = SMA(signal)

    def update(self, close: Decimal) -> dict[str, str] | None:
        parts = []
        for roc, sma in zip(self.rocs, self.smas, strict=True):
            r = roc.update(close)
            v = sma.update(r) if r is not None else None
            if v is not None:
                parts.append(v)
        if len(parts) < len(self.rocs):
            return None
        kst = sum((w * p for w, p in enumerate(parts, 1)), Decimal(0))
        sig = self.sig.update(kst)
        return None if sig is None else {"kst": _s(kst), "signal": _s(sig)}


class FisherRef:
    """Ehlers Fisher on hl2 over a length window; (fisher, trigger = previous fisher)."""

    def __init__(self, length: int) -> None:
        self.n, self.w, self.v, self.fish = length, [], Decimal(0), Decimal(0)

    def update(self, high: Decimal, low: Decimal) -> dict[str, str] | None:
        hl2 = (high + low) / 2
        self.w = ([*self.w, hl2])[-self.n :]
        if len(self.w) < self.n:
            return None
        hi, lo = max(self.w), min(self.w)
        v = (
            Decimal("0.66") * ((hl2 - lo) / max(hi - lo, Decimal("0.001")) - Decimal("0.5"))
            + Decimal("0.67") * self.v
        )
        v = (
            Decimal("0.999")
            if v > Decimal("0.99")
            else Decimal("-0.999")
            if v < Decimal("-0.99")
            else v
        )
        fish = (
            Decimal("0.5") * ((Decimal(1) + v) / (Decimal(1) - v)).ln() + Decimal("0.5") * self.fish
        )
        trigger, self.v, self.fish = self.fish, v, fish
        return {"fisher": _s(fish), "trigger": _s(trigger)}


class VwapRef:
    """Session VWAP on hlc3 reset on IST day; bands = vwap +/- mult * vol-weighted sd."""

    def __init__(self, band_mult: Decimal) -> None:
        self.m, self.day = band_mult, None
        self.v = self.pv = self.pv2 = Decimal(0)

    def update(self, row: list[Decimal], vol: Decimal, ts: int) -> dict[str, str]:
        day = (ts + 19800) // 86400
        if day != self.day:
            self.day = day
            self.v = self.pv = self.pv2 = Decimal(0)
        tp = (row[1] + row[2] + row[3]) / 3
        self.v += vol
        self.pv += tp * vol
        self.pv2 += tp * tp * vol
        if self.v == 0:
            return {"vwap": _s(tp), "upper": _s(tp), "lower": _s(tp)}
        vw = self.pv / self.v
        sd = (max(Decimal(0), self.pv2 / self.v - vw * vw)).sqrt()
        return {"vwap": _s(vw), "upper": _s(vw + self.m * sd), "lower": _s(vw - self.m * sd)}


_VWAP_T0 = (
    1704110400  # 2024-01-01 12:00 UTC; hourly bars cross IST midnight (18:30 UTC) every 24 bars
)
_VWAP_STEP = 3600


def _vwap_ts(n: int) -> list[int]:
    return [_VWAP_T0 + _VWAP_STEP * i for i in range(n)]


def _vwap_volumes(cname: str, n: int) -> list[Decimal]:
    """Shared volumes; flat_gap_jump has zero volume across first IST midnight (bars 5..12)."""
    out = _volumes(cname, n)
    if cname == "flat_gap_jump":
        for i in range(5, 13):
            out[i] = Decimal(0)
    return out


_B6_KINDS = ("KST", "FisherTransform", "VWAP")


def _batch6() -> list[tuple[str, dict[str, Any], Any]]:
    return [
        (
            "KST",
            {"roc": [10, 15, 20, 30], "sma": [10, 10, 10, 15], "signal": 9},
            lambda: KstRef((10, 15, 20, 30), (10, 10, 10, 15), 9),
        ),
        ("FisherTransform", {"length": 9}, lambda: FisherRef(9)),
        ("VWAP", {"band_mult": "1"}, lambda: VwapRef(Decimal(1))),
    ]


def replay_batch6(
    name: str,
    ind: Any,
    closes: list[Decimal],
    bars: list[list[Decimal]],
    vols: list[Decimal],
    tss: list[int],
) -> list[Any]:
    """Replay a batch-6 reference indicator (close / (high, low) / (row, volume, ts))."""
    vals: list[Any] = []
    for i, c in enumerate(closes):
        if name == "KST":
            vals.append(ind.update(c))
        elif name == "FisherTransform":
            vals.append(ind.update(bars[i][1], bars[i][2]))
        else:
            vals.append(ind.update(bars[i], vols[i], tss[i]))
    return vals


class IchimokuRef:
    """Ichimoku cloud as plotted on the current bar: spans computed displacement-1 bars earlier."""

    def __init__(self, tenkan: int, kijun: int, senkou_b: int, displacement: int) -> None:
        self.n = (tenkan, kijun, senkou_b)
        self.disp = displacement
        self.h: list[Decimal] = []
        self.l: list[Decimal] = []
        self.spans: list[tuple[Decimal, Decimal]] = []

    def _mid(self, n: int) -> Decimal:
        return (max(self.h[-n:]) + min(self.l[-n:])) / 2

    def update(self, high: Decimal, low: Decimal) -> dict[str, str] | None:
        w = max(self.n)
        self.h = ([*self.h, high])[-w:]
        self.l = ([*self.l, low])[-w:]
        if len(self.h) < w:
            return None
        t, k, sb = (self._mid(n) for n in self.n)
        self.spans = ([*self.spans, ((t + k) / 2, sb)])[-self.disp :]
        if len(self.spans) < self.disp:
            return None
        a, b = self.spans[0]
        return {"span_a": _s(a), "span_b": _s(b)}


class PivotRef:
    """Session pivots from previous IST H/L/C (standard/fibonacci/camarilla/woodie)."""

    def __init__(self, mode: str) -> None:
        self.mode, self.day, self.levels = mode, None, None
        self.h = self.l = self.c = Decimal(0)

    def _compute(self, h: Decimal, lo: Decimal, c: Decimal) -> dict[str, str]:
        r = h - lo
        p = (h + lo + 2 * c) / 4 if self.mode == "woodie" else (h + lo + c) / 3
        if self.mode in ("standard", "woodie"):
            v = (p, 2 * p - lo, p + r, h + 2 * (p - lo), 2 * p - h, p - r, lo - 2 * (h - p))
        elif self.mode == "fibonacci":
            a, b = Decimal("0.382"), Decimal("0.618")
            v = (p, p + a * r, p + b * r, p + r, p - a * r, p - b * r, p - r)
        else:
            k = Decimal("1.1") * r
            v = (p, c + k / 12, c + k / 6, c + k / 4, c - k / 12, c - k / 6, c - k / 4)
        return dict(
            zip(("pp", "r1", "r2", "r3", "s1", "s2", "s3"), (_s(x) for x in v), strict=True)
        )

    def update(self, high: Decimal, low: Decimal, close: Decimal, ts: int) -> dict[str, str] | None:
        day = (ts + 19800) // 86400
        if self.day is None:
            self.day, self.h, self.l = day, high, low
        elif day != self.day:
            self.levels = self._compute(self.h, self.l, self.c)
            self.day, self.h, self.l = day, high, low
        else:
            self.h, self.l = max(self.h, high), min(self.l, low)
        self.c = close
        return self.levels


_ICHIMOKU_PARAMS = ((9, 26, 52, 26), (2, 3, 5, 1), (5, 3, 8, 4), (4, 9, 20, 10))
_PIVOT_MODES = ("standard", "fibonacci", "camarilla", "woodie")


def _batch7() -> list[tuple[str, dict[str, Any], Any]]:
    out: list[tuple[str, dict[str, Any], Any]] = []
    for t, k, sb, d in _ICHIMOKU_PARAMS:
        out.append(
            (
                "Ichimoku",
                {"tenkan": t, "kijun": k, "senkou_b": sb, "displacement": d},
                lambda t=t, k=k, sb=sb, d=d: IchimokuRef(t, k, sb, d),
            )
        )
    for m in _PIVOT_MODES:
        out.append(("PivotPoints", {"mode": m}, lambda m=m: PivotRef(m)))
    return out


def replay_batch7(name: str, ind: Any, bars: list[list[Decimal]], tss: list[int]) -> list[Any]:
    """Replay a batch-7 reference indicator (Ichimoku: high/low; PivotPoints: high/low/close/ts)."""
    if name == "Ichimoku":
        return [ind.update(b[1], b[2]) for b in bars]
    return [ind.update(b[1], b[2], b[3], t) for b, t in zip(bars, tss, strict=True)]


class EmaFirstRef:
    """EMA, alpha = 2/(n+1), seeded with the first value (crate canonical `Ema`,
    emits from bar 1).
    """

    def __init__(self, n: int) -> None:
        self.a = Decimal(2) / (n + 1)
        self.v: Decimal | None = None

    def update(self, x: Decimal) -> Decimal:
        self.v = x if self.v is None else self.a * x + (1 - self.a) * self.v
        return self.v


class TrixRef:
    """TRIX: 100 * (ema3 - ema3[1]) / ema3[1] of a triple first-value-seeded EMA;
    a zero base gives 0.
    """

    def __init__(self, n: int) -> None:
        self.e = [EmaFirstRef(n) for _ in range(3)]
        self.prev: Decimal | None = None

    def update(self, close: Decimal) -> str | None:
        x = close
        for e in self.e:
            x = e.update(x)
        prev, self.prev = self.prev, x
        if prev is None:
            return None
        return _s(Decimal(0) if prev == 0 else (x - prev) / prev * 100)


class MassIndexRef:
    """Mass Index (Dorsey): rolling sum over n of EMA9(H-L) / EMA9(EMA9(H-L));
    a zero denominator gives 0.
    """

    def __init__(self, n: int) -> None:
        self.n, self.e1, self.e2, self.r = n, EmaFirstRef(9), EmaFirstRef(9), []

    def update(self, high: Decimal, low: Decimal) -> str | None:
        a = self.e1.update(max(high - low, Decimal(0)))
        b = self.e2.update(a)
        self.r = ([*self.r, Decimal(0) if b == 0 else a / b])[-self.n :]
        return _s(sum(self.r, Decimal(0))) if len(self.r) == self.n else None


class ElderRayRef:
    """Elder Ray: bull = high - EMA(close), bear = low - EMA(close);
    first-value-seeded EMA, emits from bar 1.
    """

    def __init__(self, n: int) -> None:
        self.e = EmaFirstRef(n)

    def update(self, high: Decimal, low: Decimal, close: Decimal) -> dict[str, str]:
        t = self.e.update(close)
        return {"bull_power": _s(high - t), "bear_power": _s(low - t)}


class CprRef:
    """Central Pivot Range from the H/L/C fed on each call:
    pivot=(H+L+C)/3, bc=(H+L)/2, tc=2*pivot-bc, width=|tc-bc|.
    """

    def update(self, high: Decimal, low: Decimal, close: Decimal) -> dict[str, str]:
        pivot = (high + low + close) / 3
        bc = (high + low) / 2
        tc = 2 * pivot - bc
        return {"pivot": _s(pivot), "bc": _s(bc), "tc": _s(tc), "width": _s(abs(tc - bc))}


_TRIX_PERIODS = (15, 5)
_MASS_PERIODS = (25, 10)
_ELDER_PERIODS = (13, 5)


def _batch8() -> list[tuple[str, dict[str, Any], Any]]:
    out: list[tuple[str, dict[str, Any], Any]] = []
    for n in _TRIX_PERIODS:
        out.append(("Trix", {"period": n}, lambda n=n: TrixRef(n)))
    for n in _MASS_PERIODS:
        out.append(("MassIndex", {"period": n}, lambda n=n: MassIndexRef(n)))
    for n in _ELDER_PERIODS:
        out.append(("ElderRay", {"period": n}, lambda n=n: ElderRayRef(n)))
    out.append(("Cpr", {}, lambda: CprRef()))
    return out


def replay_batch8(
    name: str, ind: Any, closes: list[Decimal], bars: list[list[Decimal]]
) -> list[Any]:
    """Replay a batch-8 reference indicator
    (Trix: close; MassIndex: high/low; ElderRay/Cpr: high/low/close).
    """
    if name == "Trix":
        return [ind.update(c) for c in closes]
    if name == "MassIndex":
        return [ind.update(b[1], b[2]) for b in bars]
    return [ind.update(b[1], b[2], b[3]) for b in bars]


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
    for cname, closes in _closes().items():
        bars = _bars(closes)
        vols = _volumes(cname, len(closes))
        bench = _benchmarks(cname, len(closes))
        for name, params, factory in _batch2():
            vals = replay_batch2(name, factory(), closes, bars, vols, bench)
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name in _B2_ROWV or name in _B2_V:
                case["volumes"] = [_s(v) for v in vols]
            if name in _B2_PAIR:
                case["benchmarks"] = [_s(b) for b in bench]
            case["values"] = vals
            cases.append(case)
    for cname, closes in _closes().items():
        bars = _bars(closes)
        breadth = _breadth(cname, len(closes))
        for name, params, factory in _batch3():
            vals = replay_batch3(name, factory(), closes, bars, breadth)
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name in _B3_INPUTS:
                case["inputs"] = {k: [_s(v) for v in breadth[k]] for k in _B3_INPUTS[name]}
            case["values"] = vals
            cases.append(case)
    for cname, closes in _batch4_closes().items():
        bars = _bars4(closes)
        vols = _volumes(cname, len(closes))
        bench = _benchmarks(cname, len(closes))
        for name, params, factory in _batch4():
            vals = replay_batch4(name, factory(), closes, bars, vols, bench)
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name in _B4_ROWV:
                case["volumes"] = [_s(v) for v in vols]
            if name in _B4_PAIR:
                case["benchmarks"] = [_s(b) for b in bench]
            case["values"] = vals
            cases.append(case)
    for cname, closes in _batch4_closes().items():
        bars = _bars4(closes)
        vols = _volumes(cname, len(closes))
        for name, params, factory in _batch5():
            cases.append(
                {
                    "case": cname,
                    "indicator": name,
                    "params": params,
                    "closes": [_s(c) for c in closes],
                    "bars": [[_s(x) for x in row] for row in bars],
                    "volumes": [_s(v) for v in vols],
                    "values": replay_batch5(name, factory(), closes, bars, vols),
                }
            )
    for cname, closes in _batch4_closes().items():
        bars = _bars4(closes)
        tss = _vwap_ts(len(closes))
        vols = _vwap_volumes(cname, len(closes))
        for name, params, factory in _batch6():
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name == "VWAP":
                case["volumes"] = [_s(v) for v in vols]
                case["timestamps"] = tss
            case["values"] = replay_batch6(name, factory(), closes, bars, vols, tss)
            cases.append(case)
    for cname, closes in _batch4_closes().items():
        bars = _bars4(closes)
        tss = _vwap_ts(len(closes))
        for name, params, factory in _batch7():
            case = {
                "case": cname,
                "indicator": name,
                "params": params,
                "closes": [_s(c) for c in closes],
                "bars": [[_s(x) for x in row] for row in bars],
            }
            if name == "PivotPoints":
                case["timestamps"] = tss
            case["values"] = replay_batch7(name, factory(), bars, tss)
            cases.append(case)
    for cname, closes in _batch4_closes().items():
        bars = _bars4(closes)
        for name, params, factory in _batch8():
            cases.append(
                {
                    "case": cname,
                    "indicator": name,
                    "params": params,
                    "closes": [_s(c) for c in closes],
                    "bars": [[_s(x) for x in row] for row in bars],
                    "values": replay_batch8(name, factory(), closes, bars),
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

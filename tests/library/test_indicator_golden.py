import importlib.util
import json
from decimal import Decimal, getcontext
from pathlib import Path

import pytest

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

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "tests" / "golden" / "indicator_parity.json"

_spec = importlib.util.spec_from_file_location(
    "gen_indicator_golden", ROOT / "tools" / "gen_indicator_golden.py"
)
assert _spec is not None and _spec.loader is not None
_gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gen)

DATA = json.loads(GOLDEN.read_text())


def _make(name, params):
    if name == "SMA":
        return SMA(params["period"])
    if name == "EMA":
        return EMA(params["period"])
    if name == "RSI":
        return RSI(params["period"])
    if name == "BollingerBands":
        return BollingerBands(params["period"], Decimal(params["deviations"]))
    if name == "MACD":
        return MACD(params["fast"], params["slow"], params["signal"])
    if name == "Supertrend":
        return Supertrend(params["period"], Decimal(params["multiplier"]))
    if name == "ATR":
        return ATR(params["period"])
    if name == "ADX":
        return ADX(params["period"])
    if name == "Stochastic":
        return Stochastic(params["period"], params["d_period"])
    # Reference classes defined in the generator (root gap 0016 step 4 additions).
    for gname, gparams, factory in [
        *_gen._indicators(),
        *_gen._batch1(),
        *_gen._batch2(),
        *_gen._batch3(),
        *_gen._batch4(),
        *_gen._batch5(),
        *_gen._batch6(),
        *_gen._batch7(),
        *_gen._batch8(),
    ]:
        if gname == name and gparams == params:
            return factory()
    raise AssertionError(name)


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: f"{c['case']}-{c['indicator']}")
def test_replay_matches_golden(case):
    getcontext().prec = DATA["decimal_prec"]
    closes = [Decimal(c) for c in case["closes"]]
    bars = [[Decimal(x) for x in row] for row in case["bars"]]
    ind = _make(case["indicator"], case["params"])
    if case["indicator"] in {n for n, _, _ in _gen._batch1()}:
        vols = [Decimal(v) for v in case.get("volumes", ["0"] * len(closes))]
        assert _gen.replay_batch1(case["indicator"], ind, closes, bars, vols) == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch2()}:
        vols = [Decimal(v) for v in case.get("volumes", ["0"] * len(closes))]
        bench = [Decimal(b) for b in case.get("benchmarks", ["0"] * len(closes))]
        got = _gen.replay_batch2(case["indicator"], ind, closes, bars, vols, bench)
        assert got == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch3()}:
        inputs = {k: [Decimal(v) for v in vs] for k, vs in case.get("inputs", {}).items()}
        got = _gen.replay_batch3(case["indicator"], ind, closes, bars, inputs)
        assert got == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch4()}:
        vols = [Decimal(v) for v in case.get("volumes", ["0"] * len(closes))]
        bench = [Decimal(b) for b in case.get("benchmarks", ["0"] * len(closes))]
        got = _gen.replay_batch4(case["indicator"], ind, closes, bars, vols, bench)
        assert got == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch5()}:
        vols = [Decimal(v) for v in case["volumes"]]
        assert _gen.replay_batch5(case["indicator"], ind, closes, bars, vols) == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch6()}:
        vols = [Decimal(v) for v in case.get("volumes", ["0"] * len(closes))]
        tss = case.get("timestamps", [0] * len(closes))
        assert _gen.replay_batch6(case["indicator"], ind, closes, bars, vols, tss) == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch7()}:
        tss = case.get("timestamps", [0] * len(closes))
        assert _gen.replay_batch7(case["indicator"], ind, bars, tss) == case["values"]
    elif case["indicator"] in {n for n, _, _ in _gen._batch8()}:
        assert _gen.replay_batch8(case["indicator"], ind, closes, bars) == case["values"]
    else:
        assert _gen.replay(case["indicator"], ind, closes, bars) == case["values"]


def test_regeneration_is_identical():
    assert _gen.build() == DATA


_SIBLING_COPIES = {
    "tantra-ffi": ROOT.parent
    / "tantra-ffi"
    / "python"
    / "tests"
    / "golden"
    / "indicator_parity.json",
    "tantra-market": ROOT.parent
    / "tantra-market"
    / "crates"
    / "tantra-market-indicators"
    / "tests"
    / "golden"
    / "indicator_parity.json",
}


@pytest.mark.parametrize("repo", sorted(_SIBLING_COPIES))
def test_sibling_golden_copy_is_identical(repo):
    copy = _SIBLING_COPIES[repo]
    if not copy.parent.is_dir():
        pytest.skip(
            f"sibling checkout {repo} absent ({copy.parent}); run tools/sync_indicator_golden.py"
        )
    assert copy.read_bytes() == GOLDEN.read_bytes(), (
        f"{repo} golden copy drifted; run python tools/sync_indicator_golden.py"
    )

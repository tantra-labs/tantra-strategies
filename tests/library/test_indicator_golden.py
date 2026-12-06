import importlib.util
import json
from decimal import Decimal, getcontext
from pathlib import Path

import pytest

from tantra_library.indicators import EMA, RSI, BollingerBands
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
    raise AssertionError(name)


@pytest.mark.parametrize("case", DATA["cases"], ids=lambda c: f"{c['case']}-{c['indicator']}")
def test_replay_matches_golden(case):
    getcontext().prec = DATA["decimal_prec"]
    closes = [Decimal(c) for c in case["closes"]]
    assert (
        _gen.replay(case["indicator"], _make(case["indicator"], case["params"]), closes)
        == case["values"]
    )


def test_regeneration_is_identical():
    assert _gen.build() == DATA

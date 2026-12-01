"""UC1-UC3 manifests load, instantiate, and validate."""

from __future__ import annotations

from pathlib import Path

import pytest

from tantra_strategies import StrategyManifest

ROOT = Path(__file__).resolve().parents[2] / "manifests" / "strategies"
NAMES = [
    "qvm_diversified_lumpsum",
    "defined_risk_vertical_spread",
    "monthly_sip_swing_core_satellite",
]


@pytest.mark.parametrize("name", NAMES)
def test_uc_manifest(name: str) -> None:
    manifest = StrategyManifest.load_toml(ROOT / f"{name}.toml")
    assert manifest.validate_parameters() == []
    assert manifest.instantiate() is not None

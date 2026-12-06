"""Packaging, py.typed, packaged _data sync, licensing & wheel contract tests (gaps 0016, 0017)."""

from __future__ import annotations

import importlib.resources as ir
import tomllib
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, get_type_hints

import pytest

from tantra_strategies.manifest import validate as manifest_validate
from tantra_strategies.sdk import wheel_bridge

ROOT = Path(__file__).resolve().parent.parent


def test_py_typed_and_license_notice_files_exist() -> None:
    assert (ROOT / "tantra_strategies" / "py.typed").is_file()
    assert (ROOT / "tantra_library" / "py.typed").is_file()
    assert (ROOT / "LICENSE").is_file()
    assert (ROOT / "NOTICE").is_file()
    assert (ROOT / "THIRD_PARTY_NOTICES.md").is_file()
    assert (ROOT / "constraints.txt").is_file()

    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "LuxAlgo" in notice and "CC-BY-NC-SA-4.0" in notice
    assert "BigBeluga" in notice
    assert "Skyrexio" in notice


def test_packaged_data_directory_matches_repo_root() -> None:
    data_pkg = ir.files("tantra_strategies._data")
    assert data_pkg.joinpath("registry.json").is_file()

    pkg_data_root = ROOT / "tantra_strategies" / "_data"
    assert (pkg_data_root / "registry.json").read_bytes() == (ROOT / "registry.json").read_bytes()

    for rel_dir in ("manifests", "schema", "catalog_steps"):
        src_dir = ROOT / rel_dir
        dst_dir = pkg_data_root / rel_dir
        src_files = sorted(
            p.relative_to(src_dir)
            for p in src_dir.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        )
        dst_files = sorted(
            p.relative_to(dst_dir)
            for p in dst_dir.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        )
        assert src_files == dst_files, f"sync mismatch in {rel_dir}"
        for rel in src_files:
            assert (dst_dir / rel).read_bytes() == (src_dir / rel).read_bytes(), f"diff in {rel}"


def test_pyproject_pins_and_validator_entrypoint() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = pyproject["project"]["dependencies"]
    assert any(d.startswith("tantra~=") for d in deps), deps
    assert any(d.startswith("pydantic>=") and "<3" in d for d in deps), deps
    opt = pyproject["project"]["optional-dependencies"]
    assert any(d.startswith("tantra-data~=") for d in opt["lakehouse"]), opt
    scripts = pyproject["project"]["scripts"]
    assert "tantra-validate-manifests" in scripts
    assert manifest_validate.main(["--quiet"]) == 0


def test_wheel_bridge_protocols_are_strongly_typed() -> None:
    for cls in (wheel_bridge.WheelInstrument, wheel_bridge.WheelBar, wheel_bridge.WheelHost):
        for method_or_attr in cls.__annotations__.values():
            assert method_or_attr is not Any
        for attr_name in dir(cls):
            val = getattr(cls, attr_name, None)
            if callable(val) and not attr_name.startswith("_"):
                hints = get_type_hints(val)
                for h in hints.values():
                    assert h is not Any, f"Any found in {cls.__name__}.{attr_name}: {hints}"


def test_real_wheel_host_contract() -> None:
    tantra = pytest.importorskip("tantra")
    from tantra.bar import Bar as WheelBar
    from tantra.instrument import InstrumentId as WheelInstrumentId

    iid = WheelInstrumentId("RELIANCE-EQ", "NSE")
    bar = WheelBar(
        iid,
        int(datetime(2025, 1, 2, 9, 15, tzinfo=UTC).timestamp() * 1_000_000_000),
        Decimal("100.0"),
        Decimal("102.0"),
        Decimal("99.0"),
        Decimal("101.0"),
        Decimal("1000"),
    )
    assert bar.instrument_id.symbol == "RELIANCE-EQ"
    assert bar.close == Decimal("101.0")
    runner = tantra.StrategyRunner(tantra.PaperExchange("1000000"), "test-algo")
    assert hasattr(runner, "run_bars")

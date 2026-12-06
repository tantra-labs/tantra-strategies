"""Provenance, SPDX licensing, MCP hardening (R1) & registry golden contract (R3)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from tantra_library import Entry, EntryKind, Provenance, build_default_registry, default_registry
from tantra_library.catalog import PACKAGE_VERSION
from tantra_library.mcp.server import LibraryMcpServer
from tantra_library.scene_projection import frame_to_scene
from tantra_strategies.sdk.bar import Bar

ROOT = Path(__file__).resolve().parent.parent.parent
GOLDEN_REGISTRY = ROOT / "tests" / "golden" / "library_registry.json"


def _bars(n: int = 25) -> list[Bar]:
    t0 = datetime(2025, 1, 1, tzinfo=UTC)
    return [
        Bar(
            instrument="NSE:TEST-EQ",
            ts=t0 + timedelta(days=i),
            open=Decimal(100 + i),
            high=Decimal(103 + i),
            low=Decimal(98 + i),
            close=Decimal(101 + i),
            volume=1000,
        )
        for i in range(n)
    ]


def test_provenance_spdx_fields_and_entry_version() -> None:
    reg = default_registry()
    assert reg is default_registry()
    assert build_default_registry() is not reg

    third_party_markers = ("luxalgo", "bigbeluga", "skyrexio", "tradingview")
    for entry in reg.entries():
        assert isinstance(entry.entry_version, str) and entry.entry_version
        origin_l = entry.provenance.origin.lower() if entry.provenance else ""
        is_third_party = entry.provenance is not None and (
            entry.provenance.reference_url is not None
            or any(m in origin_l for m in third_party_markers)
        )
        if is_third_party:
            prov = entry.provenance
            assert prov is not None
            assert prov.license_spdx, f"{entry.id} missing license_spdx"
            assert prov.attribution, f"{entry.id} missing attribution"
            assert isinstance(prov.commercial_use, bool)
            if "luxalgo" in origin_l:
                assert prov.license_spdx == "CC-BY-NC-SA-4.0"
                assert prov.commercial_use is False

    # Model supports explicit SPDX provenance fields.
    custom = Entry(
        id="ind.custom-test",
        kind=EntryKind.INDICATOR,
        title="Custom",
        summary="Test",
        entry_version="2.1.0",
        provenance=Provenance(
            origin="ThirdParty",
            license_spdx="MIT",
            attribution="Author (2025)",
            commercial_use=True,
        ),
    )
    d = custom.to_dict()
    assert d["entry_version"] == "2.1.0"
    assert isinstance(d["provenance"], dict)
    assert d["provenance"]["license_spdx"] == "MIT"
    assert d["provenance"]["attribution"] == "Author (2025)"
    assert d["provenance"]["commercial_use"] is True


def test_overlay_scene_metadata_carries_provenance_and_entry_version() -> None:
    reg = default_registry()
    entry = reg.get("ind.predictive-ranges")
    bars = _bars(30)
    frame = reg.evaluate(entry.id, {}, bars)
    scene = frame_to_scene(entry, frame, bars, symbol="NSE:TEST-EQ", timeframe="1d")
    assert scene.metadata["entry_id"] == entry.id
    assert scene.metadata["entry_version"] == entry.entry_version
    assert scene.metadata["license_spdx"] == "CC-BY-NC-SA-4.0"
    assert "LuxAlgo" in str(scene.metadata["attribution"])
    assert scene.metadata["commercial_use"] is False
    assert "provenance" in scene.to_dict()["metadata"]


def test_mcp_server_version_protocol_validation_and_cancellation() -> None:
    srv = LibraryMcpServer(call_timeout_seconds=0.5)

    ok_init = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18"},
        }
    )
    assert ok_init is not None
    res = ok_init["result"]
    assert isinstance(res, dict)
    assert res["protocolVersion"] == "2025-06-18"
    assert res["serverInfo"]["version"] == PACKAGE_VERSION  # type: ignore[index]

    bad_init = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }
    )
    assert bad_init is not None
    assert bad_init["error"]["code"] == -32602  # type: ignore[index]

    # Cancellation notification marks request id cancelled before execution.
    assert srv.handle({"method": "notifications/cancelled", "params": {"requestId": 42}}) is None
    cancelled_resp = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 42,
            "method": "tools/call",
            "params": {"name": "tantra_library_search", "arguments": {"query": "atr"}},
        }
    )
    assert cancelled_resp is not None
    assert cancelled_resp["error"]["code"] == -32800  # type: ignore[index]

    # Describe exposes entry_version & license_spdx.
    desc = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "tantra_library_describe",
                "arguments": {"id": "ind.predictive-ranges", "format": "json"},
            },
        }
    )
    assert desc is not None
    payload = json.loads(desc["result"]["content"][0]["text"])  # type: ignore[index]
    assert payload["entry_version"] == "1.0.0"
    assert payload["provenance"]["license_spdx"] == "CC-BY-NC-SA-4.0"


def test_golden_library_registry_and_recipe_step_cross_check() -> None:
    assert GOLDEN_REGISTRY.exists(), f"missing golden registry contract at {GOLDEN_REGISTRY}"
    expected = json.loads(GOLDEN_REGISTRY.read_text(encoding="utf-8"))
    actual = [e.to_dict() for e in default_registry().entries()]
    assert actual == expected

    root_reg = json.loads((ROOT / "registry.json").read_text(encoding="utf-8"))
    step_names = {s["name"] for s in root_reg["strategies"]}
    for entry in default_registry().entries(EntryKind.RECIPE):
        assert entry.runnable_step is not None
        step_short = entry.runnable_step.split(".", 1)[-1]
        assert step_short in step_names, (
            f"{entry.id} -> {entry.runnable_step} missing in registry.json"
        )


def test_mcp_deadline_enforced_on_slow_call() -> None:
    class _SlowRegistry:
        def search(self, *args: object, **kwargs: object) -> list[Entry]:
            import time

            time.sleep(0.25)
            return []

    srv = LibraryMcpServer(registry=_SlowRegistry(), call_timeout_seconds=0.05)  # type: ignore[arg-type]
    resp = srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "tantra_library_search", "arguments": {"query": "x"}},
        }
    )
    assert resp is not None
    res = resp["result"]
    assert isinstance(res, dict)
    assert res["isError"] is True
    assert "timeout" in str(res["content"][0]["text"]).lower()  # type: ignore[index]


@pytest.mark.parametrize("pv", ["2024-11-05", "2025-03-26", "2025-06-18"])
def test_supported_protocol_versions_accepted(pv: str) -> None:
    srv = LibraryMcpServer()
    resp = srv.handle({"id": 1, "method": "initialize", "params": {"protocolVersion": pv}})
    assert resp is not None and resp["result"]["protocolVersion"] == pv  # type: ignore[index]
    assert sys.version_info >= (3, 11)

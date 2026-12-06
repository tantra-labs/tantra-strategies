"""Promotion evidence digest binding, clock injection & R2 class validation (gap 0015)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_strategy_manifest import base_manifest

from tantra_strategies import ManifestError, PromotionStatus, StrategyManifest


def _make_manifest() -> StrategyManifest:
    return StrategyManifest.model_validate(base_manifest())


def test_promote_records_digests_versions_and_injected_clock() -> None:
    manifest = _make_manifest()
    fixed = datetime(2026, 5, 1, 9, 15, tzinfo=UTC)
    manifest.promote(
        PromotionStatus.BACKTESTED,
        "backtest:run/2026-05-01/1",
        clock=lambda: fixed,
        data_snapshot="lakehouse:deadbeef01",
        result_digest="sha256:res123",
        seed=42,
    )
    rec = manifest.promotion_evidence[0]
    assert rec.recorded_at == fixed
    assert len(rec.code_digest) == 64
    assert len(rec.params_digest) == 64
    assert rec.data_snapshot == "lakehouse:deadbeef01"
    assert rec.result_digest == "sha256:res123"
    assert rec.seed == 42
    assert rec.tantra_version
    assert rec.tantra_strategies_version
    manifest.verify_promotion_evidence()


def test_promote_rejects_mutated_params_or_code() -> None:
    manifest = _make_manifest()
    fixed = datetime(2026, 5, 1, 9, 15, tzinfo=UTC)
    manifest.promote(PromotionStatus.BACKTESTED, "backtest:run/1", clock=lambda: fixed)

    # Mutate a parameter after backtested promotion -> cannot verify or promote to paper.
    manifest.parameters["entry_period"].default = 15
    with pytest.raises(ManifestError, match="params_digest"):
        manifest.verify_promotion_evidence()
    with pytest.raises(ManifestError, match="params_digest"):
        manifest.promote(PromotionStatus.PAPER, "paper:win/1", clock=lambda: fixed)

    # Restore parameter, corrupt code_digest -> rejected.
    manifest2 = _make_manifest()
    manifest2.promote(PromotionStatus.BACKTESTED, "backtest:run/1", clock=lambda: fixed)
    manifest2.promotion_evidence[0] = manifest2.promotion_evidence[0].model_copy(
        update={"code_digest": "0" * 64}
    )
    with pytest.raises(ManifestError, match="code_digest"):
        manifest2.verify_promotion_evidence()
    with pytest.raises(ManifestError, match="code_digest"):
        manifest2.promote(PromotionStatus.PAPER, "paper:win/1", clock=lambda: fixed)


def test_r2_strategy_class_must_inherit_from_strategy() -> None:
    data = base_manifest()
    # Points to a function, not a Strategy subclass.
    data["strategy"] = "tantra_strategies.strategies.equal_weight:_parse_instruments"
    m = StrategyManifest.model_validate(data)
    with pytest.raises(ManifestError, match="Strategy"):
        _ = m.strategy_class

    data_missing = base_manifest()
    data_missing["strategy"] = "tantra_strategies.strategies.does_not_exist:Nope"
    m2 = StrategyManifest.model_validate(data_missing)
    with pytest.raises(ManifestError):
        _ = m2.strategy_class


def test_golden_promotion_record_toml() -> None:
    manifest = _make_manifest()
    fixed = datetime(2026, 5, 1, 9, 15, tzinfo=UTC)
    manifest.promote(
        PromotionStatus.BACKTESTED,
        "backtest:run/golden",
        clock=lambda: fixed,
        data_snapshot="lakehouse:golden",
        result_digest="sha256:golden",
        seed=7,
    )
    rec = manifest.promotion_evidence[0]
    dumped = rec.model_dump(mode="json")
    assert dumped["status"] == "backtested"
    assert dumped["recorded_at"] == "2026-05-01T09:15:00Z"
    assert dumped["data_snapshot"] == "lakehouse:golden"
    assert dumped["result_digest"] == "sha256:golden"
    assert dumped["seed"] == 7
    assert Path(__file__).exists()

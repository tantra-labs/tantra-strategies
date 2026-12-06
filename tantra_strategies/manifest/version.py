"""Promotion workflow for versioned strategy manifests (Phase 3 & gap 0015).

A manifest version advances strictly forward through
``draft -> backtested -> paper -> live``. Every promotion past ``draft``
requires an evidence reference describing which backtest run / paper-trading
window / live deployment justified the move, plus deterministic code/parameter
digests bound into :class:`PromotionRecord`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class ManifestError(ValueError):
    """Raised when manifest class resolution or promotion evidence verification fails."""


class PromotionStatus(StrEnum):
    """Lifecycle stage of one ``StrategyManifest`` version."""

    DRAFT = "draft"
    BACKTESTED = "backtested"
    PAPER = "paper"
    LIVE = "live"


PROMOTION_ORDER: tuple[PromotionStatus, ...] = (
    PromotionStatus.DRAFT,
    PromotionStatus.BACKTESTED,
    PromotionStatus.PAPER,
    PromotionStatus.LIVE,
)

#: Evidence reference prefix required to promote into each status.
_PROMOTION_EVIDENCE_PREFIX: dict[PromotionStatus, str] = {
    PromotionStatus.BACKTESTED: "backtest:",
    PromotionStatus.PAPER: "paper:",
    PromotionStatus.LIVE: "live:",
}


def evidence_prefix(status: PromotionStatus) -> str:
    """Return the evidence-ref prefix required to promote to ``status``."""
    prefix = _PROMOTION_EVIDENCE_PREFIX.get(status)
    if prefix is None:
        raise ValueError(f"no evidence reference applies to promotion to {status.value!r}")
    return prefix


class PromotionRecord(BaseModel):
    """One audited promotion step with its justifying evidence and digest bindings."""

    model_config = ConfigDict(extra="forbid")

    status: PromotionStatus
    evidence_ref: str = Field(min_length=1)
    recorded_at: datetime
    note: str = ""
    code_digest: str = ""
    params_digest: str = ""
    data_snapshot: str | None = None
    result_digest: str | None = None
    seed: int | None = None
    tantra_version: str = ""
    tantra_strategies_version: str = ""


def utc_now() -> datetime:
    """Timezone-aware UTC clock; overridable via ``promote(at=...)`` or ``clock=...``."""
    return datetime.now(UTC)

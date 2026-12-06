"""Universe, Classification & Screen primitives for strategies (plan 0002).

Pure value objects and fail-closed availability exceptions. No I/O or clock
queries in domain types.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date


class UniverseUnavailable(RuntimeError):
    """Universe snapshot unavailable. Upstream: tantra-data gap 0009 / plan 0002."""


class ClassificationUnavailable(RuntimeError):
    """Instrument classification unavailable. Upstream: tantra-data plan 0002."""


class ScreenUnavailable(RuntimeError):
    """Screener backend unavailable. Upstream: tantra-runtime / tantra-data plan 0010."""


@dataclass(frozen=True, slots=True)
class InstrumentClassification:
    """Sector, industry, market-cap bucket, and index memberships for an instrument."""

    instrument: str
    sector: str
    industry: str = ""
    cap_bucket: str = ""
    index_memberships: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ScreenQuery:
    """Structured screen query backed by a preset or filter mapping."""

    preset_id: str | None = None
    filters: Mapping[str, object] = field(default_factory=dict)
    as_of: date | None = None

    def key(self) -> str:
        if self.preset_id is not None:
            return self.preset_id
        items = ",".join(f"{k}={self.filters[k]!r}" for k in sorted(self.filters))
        return f"filters:{items}"


@dataclass(frozen=True, slots=True)
class ScreenResult:
    """Result returned by ``StrategyContext.screen(...)``."""

    query_id: str
    symbols: tuple[str, ...]
    as_of: date | None = None

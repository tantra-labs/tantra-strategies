"""StrategyManifest: a versioned sidecar describing one production strategy.

Phase 1 of plan 0001 & gap 0015. Each ``manifests/strategies/*.toml`` file names
the strategy class, the parameter defaults/bounds it was validated against, its
target instruments, and its capital allocation (an absolute ``Money`` amount or
a portfolio weight). Promotion steps bind SHA-256 digests of the strategy
source file and canonical parameters so post-promotion mutations are rejected.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import inspect
import json
import tomllib
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tantra_strategies.manifest.params import ParameterSpec
from tantra_strategies.manifest.version import (
    PROMOTION_ORDER,
    ManifestError,
    PromotionRecord,
    PromotionStatus,
    evidence_prefix,
    utc_now,
)
from tantra_strategies.sdk.parameter import Parameter
from tantra_strategies.sdk.strategy import Strategy


def _pkg_version(name: str, default: str = "0.1.0") -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return default


class InstrumentSelector(BaseModel):
    """``target_instruments``: an explicit ``InstrumentId`` list or a rule."""

    model_config = ConfigDict(extra="forbid")

    instruments: list[str] = Field(
        default_factory=list,
        description='Explicit InstrumentId list, e.g. ["NSE:RELIANCE-EQ"].',
    )
    rule: str | None = Field(default=None, description="Instrument-selection rule.")

    @model_validator(mode="after")
    def _requires_a_target(self) -> Self:
        if not self.instruments and not self.rule:
            raise ValueError("target_instruments must set instruments or rule")
        return self


class CapitalAllocation(BaseModel):
    """``capital_allocation``: an absolute Money amount or a weight, not both."""

    model_config = ConfigDict(extra="forbid")

    absolute: Decimal | None = Field(default=None, description="Absolute Money amount (INR).")
    weight: Decimal | None = Field(default=None, description="Portfolio fraction in (0, 1].")

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        has_absolute = self.absolute is not None
        has_weight = self.weight is not None
        if has_absolute == has_weight:
            raise ValueError("capital_allocation must set exactly one of absolute or weight")
        if self.weight is not None and not Decimal("0") < self.weight <= Decimal("1"):
            raise ValueError("capital_allocation.weight must be in the open unit interval (0, 1]")
        if self.absolute is not None and self.absolute < 0:
            raise ValueError("capital_allocation.absolute must be non-negative")
        return self


StrategyFamily = Literal[
    "arbitrage",
    "execution",
    "market_making",
    "mean_reversion",
    "options",
    "portfolio",
    "size",
    "trend",
]


class StrategyManifest(BaseModel):
    """A versioned, promotable strategy definition."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    title: str | None = None
    family: StrategyFamily | None = None
    version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    strategy: str = Field(pattern=r"^tantra_strategies\.[A-Za-z0-9_.]+:[A-Za-z_][A-Za-z0-9_]*$")
    parameters: dict[str, ParameterSpec] = Field(min_length=1)
    target_instruments: InstrumentSelector
    capital_allocation: CapitalAllocation
    promotion_status: PromotionStatus = PromotionStatus.DRAFT
    promotion_evidence: list[PromotionRecord] = Field(default_factory=list)

    # -- strategy class interop (R2) ----------------------------------------
    @property
    def strategy_class(self) -> type[Strategy]:
        module_name, _, class_name = self.strategy.partition(":")
        try:
            module = importlib.import_module(module_name)
            cls = getattr(module, class_name)
        except Exception as exc:
            raise ManifestError(f"cannot resolve strategy {self.strategy!r}: {exc}") from exc
        if not isinstance(cls, type) or not issubclass(cls, Strategy):
            raise ManifestError(f"strategy {self.strategy!r} must resolve to a Strategy subclass")
        return cls

    def instantiate(self, **overrides: object) -> Strategy:
        """Build a strategy instance with this version's parameter defaults."""
        parameters: dict[str, object] = {
            name: spec.default for name, spec in self.parameters.items()
        }
        parameters.update(overrides)
        return self.strategy_class(**parameters)

    def validate_parameters(self) -> list[str]:
        """Cross-check declared parameters against the strategy class.

        Every declared parameter must exist as a ``Parameter`` descriptor on
        the strategy class, and its default must satisfy the descriptor bounds.
        """
        errors: list[str] = []
        strategy_class = self.strategy_class
        for name, spec in self.parameters.items():
            descriptor = vars(strategy_class).get(name)
            if not isinstance(descriptor, Parameter):
                errors.append(
                    f"parameter {name!r} is not a declarative Parameter on {self.strategy!r}"
                )
                continue
            try:
                descriptor.validate(spec.default)
            except ValueError as exc:
                errors.append(f"parameter {name!r}: {exc}")
        return errors

    # -- digest & promotion workflow (Phase 3 & gap 0015) -------------------
    def compute_code_digest(self) -> str:
        """SHA-256 hex digest of the resolved strategy implementation source file."""
        cls = self.strategy_class
        src_file = inspect.getsourcefile(cls)
        if src_file is None:
            raise ManifestError(f"cannot locate source file for {self.strategy!r}")
        data = Path(src_file).read_bytes()
        return hashlib.sha256(data).hexdigest()

    def compute_params_digest(self) -> str:
        """Canonical JSON SHA-256 hex digest of declared manifest parameters."""
        payload = {
            name: spec.model_dump(mode="json") for name, spec in sorted(self.parameters.items())
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def verify_promotion_evidence(self) -> None:
        """Verify all recorded promotion evidence matches current code & parameters."""
        if not self.promotion_evidence:
            return
        cur_code = self.compute_code_digest()
        cur_params = self.compute_params_digest()
        for record in self.promotion_evidence:
            if record.params_digest and record.params_digest != cur_params:
                raise ManifestError(
                    f"params_digest mismatch on {record.status.value} evidence "
                    f"({record.evidence_ref})"
                )
            if record.code_digest and record.code_digest != cur_code:
                raise ManifestError(
                    f"code_digest mismatch on {record.status.value} evidence "
                    f"({record.evidence_ref})"
                )

    def promote(
        self,
        status: PromotionStatus,
        evidence_ref: str,
        *,
        note: str = "",
        at: datetime | None = None,
        clock: Callable[[], datetime] | None = None,
        data_snapshot: str | None = None,
        result_digest: str | None = None,
        seed: int | None = None,
    ) -> None:
        """Advance ``promotion_status`` one stage along draft->backtested->paper->live.

        Promotions must move exactly one stage forward and, past ``draft``, must
        carry an evidence reference prefixed for the target status
        (``backtest:``, ``paper:``, or ``live:``). Any existing evidence digests
        must still match current code and parameters before promoting further.
        """
        self.verify_promotion_evidence()
        current = PROMOTION_ORDER.index(self.promotion_status)
        target = PROMOTION_ORDER.index(status)
        if target != current + 1:
            raise ValueError(
                f"cannot promote {self.promotion_status.value} -> {status.value}: "
                "promotions must advance exactly one stage forward"
            )
        prefix = evidence_prefix(status)
        if not evidence_ref.startswith(prefix):
            raise ValueError(
                f"promotion to {status.value} requires evidence_ref starting with {prefix!r}"
            )
        recorded_at = at if at is not None else (clock() if clock is not None else utc_now())
        self.promotion_evidence.append(
            PromotionRecord(
                status=status,
                evidence_ref=evidence_ref,
                recorded_at=recorded_at,
                note=note,
                code_digest=self.compute_code_digest(),
                params_digest=self.compute_params_digest(),
                data_snapshot=data_snapshot,
                result_digest=result_digest,
                seed=seed,
                tantra_version=_pkg_version("tantra"),
                tantra_strategies_version=_pkg_version("tantra-strategies"),
            )
        )
        self.promotion_status = status

    # -- loading -------------------------------------------------------------
    @classmethod
    def from_toml(cls, text: str) -> Self:
        return cls.model_validate(tomllib.loads(text))

    @classmethod
    def load_toml(cls, path: str | Path) -> Self:
        return cls.from_toml(Path(path).read_text(encoding="utf-8"))

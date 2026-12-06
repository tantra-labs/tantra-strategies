"""Declarative hyperparameter descriptor.

Jesse-style declarative parameters::

    class MyStrategy(Strategy):
        fast: Parameter[int] = Parameter(default=10, min=5, max=50, step=5, kind="int")

Values are validated at class definition time (via ``__set_name__``) and on
every assignment: floats are rejected, ``kind`` / ``choices`` are checked,
values must fall inside ``[min, max]``, and align to ``step`` from ``min``.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Generic, Literal, TypeVar, overload

T = TypeVar("T")
ParamKind = Literal["int", "decimal", "bool", "str", "enum"]


def _reject_float(value: object, label: str) -> None:
    if isinstance(value, float):
        raise TypeError(f"{label}: floats are not accepted; pass int, Decimal, or str")


def _as_decimal(value: Any, label: str = "parameter") -> Decimal:
    _reject_float(value, label)
    if isinstance(value, bool):
        raise TypeError(f"{label}: expected numeric value, got bool")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, str)):
        try:
            dec = Decimal(str(value).strip())
        except InvalidOperation as exc:
            raise ValueError(f"{label}: invalid numeric value {value!r}") from exc
    else:
        raise TypeError(f"{label}: expected Decimal, int, or str, got {type(value).__name__}")
    if not dec.is_finite():
        raise ValueError(f"{label}: value must be finite, got {value!r}")
    return dec


class Parameter(Generic[T]):
    """A typed, validated, declarative strategy hyperparameter."""

    def __init__(
        self,
        default: T,
        min: Any | None = None,
        max: Any | None = None,
        step: Any | None = None,
        *,
        kind: ParamKind | None = None,
        choices: Sequence[T] | None = None,
        description: str = "",
    ) -> None:
        _reject_float(default, "parameter default")
        _reject_float(min, "parameter min")
        _reject_float(max, "parameter max")
        _reject_float(step, "parameter step")
        self.default: T = default
        self.min = min
        self.max = max
        self.step = step
        self.kind: ParamKind | None = kind
        self.choices: tuple[T, ...] = tuple(choices) if choices is not None else ()
        self.description = description
        self._name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        del owner
        self._name = name
        self.validate(self.default)

    @overload
    def __get__(self, instance: None, owner: type | None = None) -> Parameter[T]: ...

    @overload
    def __get__(self, instance: object, owner: type | None = None) -> T: ...

    def __get__(self, instance: object | None, owner: type | None = None) -> Parameter[T] | T:
        if instance is None:
            return self
        return instance.__dict__.get(self._name, self.default)  # type: ignore[no-any-return]

    def __set__(self, instance: object, value: T) -> None:
        self.validate(value)
        instance.__dict__[self._name] = value

    def _label(self) -> str:
        return self._name or "parameter"

    def _validate_kind(self, value: object) -> None:
        label = self._label()
        _reject_float(value, label)
        if self.kind is None:
            return
        if self.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{label}: expected int, got {type(value).__name__}")
        elif self.kind == "decimal":
            _as_decimal(value, label)
        elif self.kind == "bool":
            if not isinstance(value, bool):
                raise TypeError(f"{label}: expected bool, got {type(value).__name__}")
        elif self.kind in ("str", "enum") and not isinstance(value, str):
            raise TypeError(f"{label}: expected str, got {type(value).__name__}")

    def validate(self, value: Any) -> None:
        label = self._label()
        _reject_float(value, label)
        self._validate_kind(value)
        if self.choices and value not in self.choices:
            raise ValueError(f"{label}: {value!r} is not in allowed choices {list(self.choices)!r}")
        has_bounds = self.min is not None or self.max is not None or self.step is not None
        if not has_bounds:
            return
        dec = _as_decimal(value, label)
        if self.min is not None:
            minimum = _as_decimal(self.min, f"{label}.min")
            if dec < minimum:
                raise ValueError(f"{label}: {value} below minimum {self.min}")
        if self.max is not None:
            maximum = _as_decimal(self.max, f"{label}.max")
            if dec > maximum:
                raise ValueError(f"{label}: {value} above maximum {self.max}")
        if self.step is not None and self.min is not None:
            offset = dec - _as_decimal(self.min, f"{label}.min")
            step = _as_decimal(self.step, f"{label}.step")
            if step <= 0:
                raise ValueError(f"{label}: step must be positive, got {self.step}")
            if offset % step != 0:
                raise ValueError(
                    f"{label}: {value} is not aligned to step {self.step} from min {self.min}"
                )

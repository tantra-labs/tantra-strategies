"""Package-safe manifest & schema validator entrypoint (gap 0016)."""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from collections.abc import Sequence
from importlib.resources.abc import Traversable
from typing import Any

from tantra_strategies.manifest.basket import BasketManifest
from tantra_strategies.manifest.strategy import StrategyManifest
from tantra_strategies.resources import data_root


def _load_validator(root: Traversable, schema_rel: str) -> Any:
    try:
        import jsonschema

        raw = root.joinpath(schema_rel).read_text(encoding="utf-8")
        return jsonschema.Draft7Validator(json.loads(raw))
    except ImportError:
        return None


def _schema_errors(data: dict[str, object], validator: Any) -> list[str]:
    if validator is None:
        return []
    return sorted(str(err.message) for err in validator.iter_errors(data))


def _toml_files(directory: Traversable) -> list[Traversable]:
    found: list[Traversable] = []
    if not directory.is_dir():
        return found
    for item in directory.iterdir():
        if item.is_dir():
            found.extend(_toml_files(item))
        elif item.is_file() and item.name.endswith(".toml"):
            found.append(item)
    return sorted(found, key=lambda p: p.name)


def validate_all(*, quiet: bool = False) -> int:
    """Validate all packaged (or repo-root) strategy and basket manifests."""
    root = data_root()
    strat_validator = _load_validator(root, "schema/strategy-manifest.schema.json")
    basket_validator = _load_validator(root, "schema/basket-manifest.schema.json")
    strat_files = _toml_files(root.joinpath("manifests/strategies"))
    basket_files = _toml_files(root.joinpath("manifests/baskets"))

    registry: dict[str, set[str]] = {}
    for item in strat_files:
        data = tomllib.loads(item.read_text(encoding="utf-8"))
        registry.setdefault(str(data["name"]), set()).add(str(data["version"]))

    failures = 0
    for item in strat_files:
        data = tomllib.loads(item.read_text(encoding="utf-8"))
        errors = _schema_errors(data, strat_validator)
        try:
            manifest = StrategyManifest.model_validate(data)
            errors.extend(f"parameter {err}" for err in manifest.validate_parameters())
            manifest.instantiate()
        except Exception as exc:
            errors.append(f"StrategyManifest rejected {item.name}: {exc}")
        if not quiet:
            print(f"{'FAIL' if errors else 'ok'}   manifests/strategies/{item.name}")
            for err in errors:
                print(f"  - {err}")
        failures += bool(errors)

    for item in basket_files:
        data = tomllib.loads(item.read_text(encoding="utf-8"))
        errors = _schema_errors(data, basket_validator)
        try:
            basket = BasketManifest.model_validate(data)
            for member in basket.member_strategies:
                if member.version not in registry.get(member.name, set()):
                    errors.append(f"member {member.name}@{member.version} has no strategy manifest")
        except Exception as exc:
            errors.append(f"BasketManifest rejected {item.name}: {exc}")
        if not quiet:
            print(f"{'FAIL' if errors else 'ok'}   manifests/baskets/{item.name}")
            for err in errors:
                print(f"  - {err}")
        failures += bool(errors)

    return 1 if failures else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="tantra-validate-manifests",
        description="Validate strategy and basket TOML manifests against JSON schemas & classes.",
    )
    parser.add_argument("--quiet", action="store_true", help="Suppress per-file output.")
    args = parser.parse_args(list(argv) if argv is not None else None)
    return validate_all(quiet=bool(args.quiet))


if __name__ == "__main__":
    sys.exit(main())

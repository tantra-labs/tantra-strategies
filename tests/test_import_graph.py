"""Import-graph DAG & cycle-free verification (gap 0013)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from tantra_library.indicators import ATR as LibATR
from tantra_library.indicators import EMA as LibEMA
from tantra_library.indicators import RSI as LibRSI
from tantra_library.indicators import BollingerBands as LibBollingerBands
from tantra_library.primitives import SMA as LibSMA
from tantra_strategies.sdk.bar import Bar
from tantra_strategies.sdk.indicators import ATR, EMA, RSI, SMA, BollingerBands

ROOT = Path(__file__).resolve().parent.parent


def _module_name(path: Path) -> str:
    rel = path.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _local_imports(path: Path, known_prefixes: tuple[str, ...]) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    deps: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(known_prefixes):
                    deps.add(alias.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module is not None
            and node.module.startswith(known_prefixes)
        ):
            deps.add(node.module)
    return deps


def test_no_sdk_to_library_or_library_to_strategies_edges() -> None:
    prefixes = ("tantra_strategies", "tantra_library")
    graph: dict[str, set[str]] = {}
    for pkg in ("tantra_strategies", "tantra_library"):
        for py_file in sorted((ROOT / pkg).rglob("*.py")):
            mod = _module_name(py_file)
            graph[mod] = _local_imports(py_file, prefixes)

    sdk_to_lib = [
        (m, d)
        for m, deps in graph.items()
        if m.startswith("tantra_strategies.sdk")
        for d in deps
        if d.startswith("tantra_library")
    ]
    assert sdk_to_lib == [], f"forbidden sdk -> library edges: {sdk_to_lib}"

    sdk_to_strat = [
        (m, d)
        for m, deps in graph.items()
        if m.startswith("tantra_strategies.sdk")
        for d in deps
        if d.startswith(("tantra_strategies.strategies", "tantra_strategies.manifest"))
    ]
    assert sdk_to_strat == [], f"forbidden sdk -> strategies/manifest edges: {sdk_to_strat}"

    lib_to_strat = [
        (m, d)
        for m, deps in graph.items()
        if m.startswith("tantra_library")
        for d in deps
        if d.startswith(("tantra_strategies.strategies", "tantra_strategies.manifest"))
    ]
    assert lib_to_strat == [], f"forbidden library -> strategies/manifest edges: {lib_to_strat}"

    # Verify zero cycles in the module dependency graph (exact module edges).
    state: dict[str, int] = {}
    stack: list[str] = []

    def dfs(node: str) -> None:
        state[node] = 1
        stack.append(node)
        for dep in sorted(graph.get(node, ())):
            if dep not in graph:
                continue
            if state.get(dep, 0) == 1:
                cycle = " -> ".join([*stack[stack.index(dep) :], dep])
                raise AssertionError(f"module import cycle detected: {cycle}")
            if state.get(dep, 0) == 0:
                dfs(dep)
        stack.pop()
        state[node] = 2

    for mod in sorted(graph):
        if state.get(mod, 0) == 0:
            dfs(mod)


def test_sdk_indicators_match_tantra_library_exact_decimal() -> None:
    t0 = datetime(2025, 1, 1, tzinfo=UTC)
    bars = [
        Bar(
            instrument="NSE:TEST",
            ts=t0 + timedelta(days=i),
            open=Decimal(100 + i),
            high=Decimal(103 + i + (i % 3)),
            low=Decimal(98 + i - (i % 2)),
            close=Decimal(100 + i + (1 if i % 2 == 0 else -1)),
            volume=1000,
        )
        for i in range(25)
    ]

    s_sma, l_sma = SMA(5), LibSMA(5)
    s_ema, l_ema = EMA(5), LibEMA(5)
    s_rsi, l_rsi = RSI(5), LibRSI(5)
    s_atr, l_atr = ATR(5), LibATR(5)
    s_bb, l_bb = BollingerBands(5, 2), LibBollingerBands(5, Decimal(2))

    for bar in bars:
        s_sma.update(bar.close)
        lv_sma = l_sma.update(bar.close)
        if s_sma.ready and lv_sma is not None:
            assert s_sma.value == lv_sma

        s_ema.update(bar.close)
        lv_ema = l_ema.update(bar.close)
        if s_ema.ready and lv_ema is not None:
            assert s_ema.value == lv_ema

        s_rsi.update(bar.close)
        lv_rsi = l_rsi.update(bar.close)
        if s_rsi.ready and lv_rsi is not None:
            assert s_rsi.value == lv_rsi

        s_atr.update(bar)
        lv_atr = l_atr.update(bar)
        if s_atr.ready and lv_atr is not None:
            assert s_atr.value == lv_atr

        s_bb.update(bar.close)
        lv_bb = l_bb.update(bar.close)
        if s_bb.ready and lv_bb is not None:
            assert s_bb.middle == lv_bb.middle
            assert s_bb.upper == lv_bb.upper
            assert s_bb.lower == lv_bb.lower

"""QvmDiversifiedLumpSum (UC1): one-shot capped deployment."""

from __future__ import annotations

from decimal import Decimal

from conftest import basket_bars
from hypothesis import given, settings
from hypothesis import strategies as st
from tantra import research

from tantra_strategies import OrderSide, SimulatedContext
from tantra_strategies.sdk import PortfolioBaseline
from tantra_strategies.strategies import QvmDiversifiedLumpSum

REGIME = "NSE:NIFTY50-INDEX"
MEMBERS = [
    "NSE:INFY-EQ",
    "NSE:TCS-EQ",
    "NSE:HDFCBANK-EQ",
    "NSE:ICICIBANK-EQ",
    "NSE:RELIANCE-EQ",
    "NSE:ITC-EQ",
    "NSE:LT-EQ",
    "NSE:SUNPHARMA-EQ",
]
PARAMS: dict[str, object] = {"lookback": 5, "regime_period": 5}


def _bars(regime_step: int = 2, days: int = 10) -> list:
    sessions = []
    for day in range(days):
        row = [Decimal(100 + day * (i + 1)) for i in range(len(MEMBERS))]
        row.append(Decimal(1000 + day * regime_step))
        sessions.append(row)
    return basket_bars([*MEMBERS, REGIME], sessions)


def _run(
    baseline: PortfolioBaseline | None = None,
    regime_step: int = 2,
    **overrides: object,
) -> tuple[QvmDiversifiedLumpSum, SimulatedContext]:
    ctx = SimulatedContext()
    if baseline is not None:
        ctx.seed_portfolio_baseline(baseline)
    strategy = QvmDiversifiedLumpSum(**{**PARAMS, **overrides})
    ctx.seed_cash(Decimal(str(strategy.capital)))
    strategy.run(ctx, _bars(regime_step))
    return strategy, ctx


def test_deploys_once_within_capital() -> None:
    strategy, ctx = _run()
    assert strategy.regime_risk_on
    buys = [o for o in ctx.orders if o.side is OrderSide.BUY]
    assert len(buys) == len(strategy.allocation) == 5
    assert len({o.instrument for o in buys}) == 5
    assert sum(line.value for line in strategy.allocation) <= Decimal(100_000)
    assert all(isinstance(line.value, Decimal) for line in strategy.allocation)


def test_ranking_prefers_higher_momentum() -> None:
    strategy, _ = _run(max_sector_weight="1.00")
    picked = [line.instrument for line in strategy.allocation]
    assert picked == MEMBERS[::-1][:5]


def test_default_sector_cap_limits_it() -> None:
    strategy, _ = _run(
        factor_scores="NSE:INFY-EQ=9;NSE:TCS-EQ=8;NSE:HDFCBANK-EQ=1", max_single_weight="0.20"
    )
    it_value = sum(line.value for line in strategy.allocation if line.sector == "IT")
    assert it_value <= Decimal("0.30") * Decimal(100_000)


def test_baseline_it_overweight_skips_it_names() -> None:
    baseline = PortfolioBaseline(
        holdings_value={"NSE:WIPRO-EQ": Decimal(60_000)}, sectors={"NSE:WIPRO-EQ": "IT"}
    )
    strategy, _ = _run(baseline, factor_scores="NSE:INFY-EQ=9;NSE:TCS-EQ=8")
    assert strategy.total_equity == Decimal(160_000)
    assert all(line.sector != "IT" for line in strategy.allocation)
    single_cap = Decimal("0.20") * strategy.total_equity
    assert all(line.value <= single_cap for line in strategy.allocation)
    # Concentration parity: baseline-heavy holding is not worsened by us.
    research.evaluate_concentration(
        strategy.concentration_input(), {"max_single_instrument_weight": "0.40"}
    )


def test_baseline_explicit_sector_cap_applies() -> None:
    baseline = PortfolioBaseline(
        holdings_value={"NSE:WIPRO-EQ": Decimal(10_000)},
        sectors={"NSE:WIPRO-EQ": "IT"},
        sector_caps={"IT": Decimal("0.10")},
    )
    strategy, _ = _run(baseline, factor_scores="NSE:INFY-EQ=9;NSE:TCS-EQ=8")
    it_value = sum(line.value for line in strategy.allocation if line.sector == "IT")
    assert it_value + Decimal(10_000) <= Decimal("0.10") * strategy.total_equity


def test_risk_off_scales_deployment() -> None:
    strategy, _ = _run(regime_step=-2)
    assert not strategy.regime_risk_on
    assert strategy.deployable == Decimal(50_000)
    assert sum(line.value for line in strategy.allocation) <= Decimal(50_000)


def test_factor_scores_override_ranking() -> None:
    scores = "NSE:INFY-EQ=10;NSE:ITC-EQ=9;NSE:LT-EQ=8"
    strategy, _ = _run(factor_scores=scores, top_n=3)
    assert [line.instrument for line in strategy.allocation] == [
        "NSE:INFY-EQ",
        "NSE:ITC-EQ",
        "NSE:LT-EQ",
    ]


def test_concentration_parity() -> None:
    strategy, _ = _run()
    research.evaluate_concentration(
        strategy.concentration_input(), {"max_single_instrument_weight": "0.20"}
    )


@settings(max_examples=25, deadline=None)
@given(
    capital=st.integers(1_000, 1_000_000),
    top_n=st.integers(1, 8),
    single=st.sampled_from(["0.10", "0.20", "0.35", "0.50"]),
)
def test_allocation_properties(capital: int, top_n: int, single: str) -> None:
    strategy, ctx = _run(capital=capital, top_n=top_n, max_single_weight=single)
    assert sum((line.value for line in strategy.allocation), Decimal(0)) <= strategy.deployable
    assert all(line.quantity >= 1 for line in strategy.allocation)
    assert len(strategy.allocation) <= top_n
    assert all(
        line.value <= Decimal(single) * strategy.total_equity for line in strategy.allocation
    )
    assert len(ctx.orders) == len(strategy.allocation)


def test_waits_for_cash_before_deploying() -> None:
    ctx = SimulatedContext()
    strategy = QvmDiversifiedLumpSum(**PARAMS)
    strategy.run(ctx, _bars(2))
    assert strategy.allocation == []
    assert ctx.orders == []


def test_malformed_factor_score_is_a_value_error() -> None:
    import pytest

    with pytest.raises(ValueError, match="factor_scores"):
        _run(factor_scores=f"{MEMBERS[0]}=abc")

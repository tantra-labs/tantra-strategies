Educational reconstruction of publicly described concepts. Not financial advice. Not a validated profitable strategy. Blue Line and zone formulas are hypotheses, not disclosed proprietary logic.

# EE-Club-v2.0

A reproducible, confirmed-bar (`barstate.isconfirmed` / bar-close) Python reference engine, walk-forward backtester, and Pine Script v5 strategy implementing the 8-module **EE-Club-v2.0** specification strictly with exact `Decimal` arithmetic (zero floats in pricing, sizing, risk, or cost computation).

## Architecture (M1–M8)

| Module | File | Responsibility |
| --- | --- | --- |
| M1 Session Context | [`ee2_context.py`](ee2_context.py) | IST clock (`09:15–15:30`), anchor `O` (`09:16` close), `m∈[1,375]`, ATR(20, 1m), ADX(14, 1m), daily regime tag (`LOW`/`NORM`/`HIGH`) |
| M2 Zone Engine | [`ee2_zones.py`](ee2_zones.py) | Causal trailing `N=120` per-minute percentile bands `[Ub, Ut]` / `[Lb, Lt]`, `round(O, 50)` strikes, PD OHLC |
| M3 Blue Line Engine | [`ee2_midline.py`](ee2_midline.py) | Selectable 5 causal variants `A`–`E` (VWAP, zone mid, range mid, `w*O+(1-w)*VWAP`, volume-weighted median) |
| M4 Validation Engine | [`ee2_validate.py`](ee2_validate.py) | `V_candle` (`engulfing` / `wick` / `body` / `any`), `V_volume`, `V_momentum` |
| M5 Bias Dashboard | [`ee2_bias.py`](ee2_bias.py) | 3-state `BULL` / `BEAR` / `NEUT` directional filter + `0–100` confidence |
| M6 Signal Engine | [`ee2_signals.py`](ee2_signals.py) | Setups `S1`–`S5` (`S5` off by default), precedence, conflict suppression (`NO_TRADE:CONFLICT`), filters `F1`–`F9` (+ optional `F10` first-candle in-zone bias), trade FSM |
| M7 Risk & Trade Manager | [`ee2_risk.py`](ee2_risk.py) | `0.75%` risk sizing (`×0.5` in HIGH), `×1.25` stop widening in HIGH, 50/25/25 partials, BE & BL trail, NSE intraday costs, daily loss/streak HALT |
| M8 Output Layer | [`ee2_alerts.py`](ee2_alerts.py) | Dashboard snapshot + webhook JSON + deterministic SHA-256 `signal_id` |
| Walk-Forward Harness | [`ee2_backtest.py`](ee2_backtest.py) | `120/20` walk-forward evaluation, per-setup table, sensitivity grid, bootstrap 95% CI, Deflated Sharpe, SHA-256 trade reproducibility |
| TradingView Strategy | [`ee_club_v2.pine`](ee_club_v2.pine) | Non-repainting Pine v5 strategy with P1/P2 zone proxies, 5 BL plots, 13-row table & JSON webhooks |

## Quickstart

```python
from tantra_strategies.ee_club_v2 import EeClubV2Config, run_walk_forward_backtest

report = run_walk_forward_backtest(bars, EeClubV2Config(blue_line_variant="A"))
```

Verify determinism, causality, truth-table rows, and risk invariants:

```bash
cd tantra-strategies
pytest -v tests/strategies/test_ee_club_v2.py
```

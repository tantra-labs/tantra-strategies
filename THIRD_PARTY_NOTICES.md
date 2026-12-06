# Third-Party Notices & Provenance (`tantra-strategies` / `tantra_library`)

While the `tantra-strategies` SDK, manifest schema, and framework code are
released under the **MIT License** (see [`LICENSE`](LICENSE)), `tantra_library`
curates clean-room indicator and recipe implementations derived from public
TradingView scripts. Machine-readable provenance is embedded in every
[`Entry`](tantra_library/model.py) and exported via `OverlayScene.metadata` and
`tantra-library-mcp`.

| Concept / Indicator | Author / Origin | SPDX License | Commercial Use |
|---|---|---|---|
| Empirical S1/S2 & R1/R2 Zones (`ind.empirical-zones`) | Tantra Labs (clean-room) | `MIT` | `true` |
| Predictive Ranges (`ind.predictive-ranges`) | LuxAlgo (TradingView) | `CC-BY-NC-SA-4.0` | `false` |
| VIDYA (`ind.vidya`) | BigBeluga (TradingView) | `MPL-2.0` | `true` |
| Reversal Bars (`ind.reversal-bars`) | Skyrexio (TradingView) | `MPL-2.0` | `true` |

Entries marked `commercial_use: false` (`CC-BY-NC-SA-4.0`) are strictly for
non-commercial research and personal evaluation unless an independent license is
obtained from the upstream author.

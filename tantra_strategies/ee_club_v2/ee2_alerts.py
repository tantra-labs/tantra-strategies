"""M8 Output Layer: deterministic webhook signal IDs, alert JSON payload, and dashboard rows."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from tantra_strategies.sdk.clock import to_ist


@dataclass(frozen=True, slots=True)
class SignalOutput:
    """Confirmed-bar output emitted by EE-Club-v2.0 (zero floats, Decimal fields)."""

    signal: str  # BUY/SELL_ENTRY | *_EXIT | PARTIAL_EXIT | TRAIL_UPDATE | NO_TRADE | HALT | NONE
    setup_code: str
    confidence: int
    entry: Decimal | None
    stop: Decimal | None
    t1: Decimal | None
    t2: Decimal | None
    t3: Decimal | None
    reason_codes: tuple[str, ...]
    bar_time: datetime
    symbol: str
    side: str | None
    bias: str
    blue_line: Decimal
    zone: str
    signal_id: str

    def to_webhook_dict(self) -> dict[str, object]:
        """Serialize to Section 9.2 JSON-compatible alert webhook payload (Decimal strings)."""
        ist_ts = to_ist(self.bar_time)
        return {
            "strategy": "EE-Club-v2.0",
            "signal": self.signal,
            "setup": self.setup_code,
            "symbol": self.symbol,
            "side": self.side or "FLAT",
            "entry": str(self.entry) if self.entry is not None else None,
            "stop": str(self.stop) if self.stop is not None else None,
            "t1": str(self.t1) if self.t1 is not None else None,
            "t2": str(self.t2) if self.t2 is not None else None,
            "t3": str(self.t3) if self.t3 is not None else None,
            "confidence": self.confidence,
            "bias": self.bias,
            "blue_line": str(self.blue_line),
            "zone": self.zone,
            "reason_codes": list(self.reason_codes),
            "bar_time": ist_ts.isoformat(),
            "signal_id": self.signal_id,
        }


@dataclass(frozen=True, slots=True)
class DashboardRow:
    """M8 Section 9.3 dashboard state snapshot."""

    bias: str
    confidence: int
    blue_line: Decimal
    dist_bl_atr: Decimal
    upper_zone: tuple[Decimal, Decimal]
    lower_zone: tuple[Decimal, Decimal]
    zone_touched: str
    validation: bool
    active_setup: str
    signal: str
    trades_today: int
    pnl_pct_today: Decimal
    next_action: str


def make_signal_id(
    symbol: str,
    bar_time: datetime,
    signal: str,
    setup_code: str,
) -> str:
    """Deterministic SHA-256 keyed ID for webhook retry deduplication."""
    ist_ts = to_ist(bar_time)
    clean_sym = symbol.split(":")[-1].replace("-EQ", "").replace("-INDEX", "")
    raw = f"EE-Club-v2.0|{symbol}|{ist_ts.isoformat()}|{signal}|{setup_code}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    stamp = ist_ts.strftime("%Y%m%d-%H%M")
    tag = setup_code or signal
    return f"EE2-{clean_sym}-{stamp}-{tag}-{digest}"

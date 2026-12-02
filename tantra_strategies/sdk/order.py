"""Order domain: canonical enums, requests, and lifecycle events."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

# FROZEN: changing this namespace changes every derived client order id.
CLIENT_ORDER_ID_NAMESPACE = uuid.UUID("6f1d3a52-8b0e-5c47-9a21-4d7e0b93c6f8")


def derive_client_order_id(
    strategy_id: str, instrument: str, ts: datetime | None, intent_seq: int
) -> str:
    """Deterministic UUIDv5 client order id: replaying the same bar yields the same id."""
    stamp = ts.isoformat() if ts is not None else ""
    name = f"{strategy_id}|{instrument}|{stamp}|{intent_seq}"
    return str(uuid.uuid5(CLIENT_ORDER_ID_NAMESPACE, name))


class OrderSide(StrEnum):
    BUY = "buy"
    SELL = "sell"


class OrderType(StrEnum):
    LIMIT = "limit"
    MARKET = "market"
    STOP_LIMIT = "stop_limit"
    STOP_MARKET = "stop_market"


class TimeInForce(StrEnum):
    DAY = "day"
    IOC = "ioc"
    GTD = "gtd"


class OrderStatus(StrEnum):
    PENDING = "pending"
    OPEN = "open"
    PARTIALLY_FILLED = "partially_filled"
    COMPLETE = "complete"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class OrderRequest:
    """A strategy-authored order submission.

    ``client_order_id`` is the idempotency key (a canonical UUID; the runtime's
    ``tantra_core::OrderRequest.client_order_id``). When ``None`` the context
    assigns a deterministic one. The SDK does not expose ``algo_id``: the runtime
    risk gate injects the SEBI algo id on every order. ``tag`` stays free text.
    """

    instrument: str
    side: OrderSide
    quantity: Decimal
    order_type: OrderType = OrderType.MARKET
    limit_price: Decimal | None = None
    tag: str | None = None
    stop_price: Decimal | None = None
    oco_group: str | None = None
    client_order_id: str | None = None

    def __post_init__(self) -> None:
        if self.client_order_id is not None:
            object.__setattr__(self, "client_order_id", str(uuid.UUID(self.client_order_id)))
        if self.stop_price is not None and not isinstance(self.stop_price, Decimal):
            object.__setattr__(self, "stop_price", Decimal(str(self.stop_price)))
        if self.order_type in (OrderType.STOP_MARKET, OrderType.STOP_LIMIT) and (
            self.stop_price is None
        ):
            raise ValueError("stop orders require stop_price")
        object.__setattr__(
            self,
            "quantity",
            self.quantity if isinstance(self.quantity, Decimal) else Decimal(str(self.quantity)),
        )
        if self.quantity <= 0:
            raise ValueError("quantity must be positive")
        if self.limit_price is not None and not isinstance(self.limit_price, Decimal):
            object.__setattr__(self, "limit_price", Decimal(str(self.limit_price)))


@dataclass(frozen=True, slots=True)
class OrderEvent:
    """Execution lifecycle event delivered to ``Strategy.on_order_event``."""

    order_id: str
    instrument: str
    side: OrderSide
    status: OrderStatus
    quantity: Decimal
    filled_quantity: Decimal
    price: Decimal | None = None
    ts: datetime | None = None
    client_order_id: str | None = None

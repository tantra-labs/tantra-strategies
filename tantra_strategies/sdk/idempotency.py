"""Client order id assignment and duplicate-submit suppression (gap 0010)."""

from __future__ import annotations

import dataclasses
from collections import OrderedDict
from datetime import datetime

from tantra_strategies.sdk.order import OrderEvent, OrderRequest, derive_client_order_id

_SeqKey = tuple[str, datetime | None]


class ClientOrderIdAllocator:
    """Assigns deterministic ids from ``(strategy_id, instrument, ts, intent_seq)``.

    The intent sequence is kept per ``(instrument, ts)``, where ``ts`` is the
    latest bar/tick time observed for that instrument. So ids do not depend on
    the order in which bars of different instruments sharing a timestamp
    arrive, and a timestamp seen again (``t1, t2, t1``) continues its sequence
    instead of restarting it and colliding with an earlier order. Sequences are
    kept for the ``capacity`` most recent keys.
    """

    def __init__(self, strategy_id: str, capacity: int = 4096) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self._strategy_id = strategy_id
        self._capacity = capacity
        self._ts: dict[str, datetime] = {}
        self._seqs: OrderedDict[_SeqKey, int] = OrderedDict()

    def observe(self, instrument: str, ts: datetime) -> None:
        self._ts[instrument] = ts

    def assign(self, request: OrderRequest) -> OrderRequest:
        if request.client_order_id is not None:
            return request
        key: _SeqKey = (request.instrument, self._ts.get(request.instrument))
        seq = self._seqs.get(key, 0)
        self._seqs[key] = seq + 1
        self._seqs.move_to_end(key)
        while len(self._seqs) > self._capacity:
            self._seqs.popitem(last=False)
        cid = derive_client_order_id(self._strategy_id, key[0], key[1], seq)
        return dataclasses.replace(request, client_order_id=cid)


class DuplicateClientOrderIdMismatch(ValueError):
    """A client order id was reused for a different order."""


class RecentOrderIds:
    """Bounded insertion-ordered map of client order id to its first request and event.

    Contexts are single-threaded per strategy: the lookup, gateway call and
    ``remember`` are not atomic across threads. An id is remembered only once
    the gateway returns, so a retry after a gateway exception reaches the
    gateway again and relies on the broker-side idempotency key.
    """

    def __init__(self, capacity: int = 4096) -> None:
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self._capacity = capacity
        self._events: OrderedDict[str, tuple[OrderRequest, OrderEvent]] = OrderedDict()

    def get(self, client_order_id: str) -> OrderEvent | None:
        entry = self._events.get(client_order_id)
        return None if entry is None else entry[1]

    def prior_event(self, request: OrderRequest) -> OrderEvent | None:
        """Return the recorded event for a resubmitted id, or ``None`` when new.

        Raises:
            DuplicateClientOrderIdMismatch: the id was first used for a
                different instrument, side or quantity.
        """
        if request.client_order_id is None:
            return None
        entry = self._events.get(request.client_order_id)
        if entry is None:
            return None
        first, event = entry
        if (first.instrument, first.side, first.quantity) != (
            request.instrument,
            request.side,
            request.quantity,
        ):
            raise DuplicateClientOrderIdMismatch(
                f"client_order_id {request.client_order_id} was already used for "
                f"{first.side} {first.quantity} {first.instrument}"
            )
        return event

    def remember(self, request: OrderRequest, event: OrderEvent) -> None:
        if request.client_order_id is None:
            raise ValueError("cannot remember a request without client_order_id")
        self._events[request.client_order_id] = (request, event)
        while len(self._events) > self._capacity:
            self._events.popitem(last=False)

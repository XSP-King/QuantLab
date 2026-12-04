"""Small in-memory adapters for architecture exercises and tests."""

from __future__ import annotations

from datetime import datetime
from threading import RLock
from typing import Mapping, Sequence

from trading_workbench.interfaces import BrokerAdapter, MarketData
from trading_workbench.models import (
    BrokerOrderAck,
    Fill,
    MarketBar,
    OrderRequest,
)


class InMemoryMarketData(MarketData):
    def __init__(self, bars: Sequence[MarketBar] = ()) -> None:
        self._bars: dict[str, MarketBar] = {}
        self._lock = RLock()
        for bar in bars:
            self.update(bar)

    def update(self, bar: MarketBar) -> None:
        with self._lock:
            previous = self._bars.get(bar.symbol)
            if previous is not None and bar.timestamp < previous.timestamp:
                raise ValueError("market data updates cannot move backwards in time")
            self._bars[bar.symbol] = bar

    def latest_bars(self, symbols: Sequence[str]) -> Mapping[str, MarketBar]:
        if len(set(symbols)) != len(symbols):
            raise ValueError("requested symbols cannot contain duplicates")
        with self._lock:
            missing = [symbol for symbol in symbols if symbol not in self._bars]
            if missing:
                raise KeyError(f"latest bars are unavailable for: {', '.join(missing)}")
            return {symbol: self._bars[symbol] for symbol in symbols}


class RecordingBrokerAdapter(BrokerAdapter):
    """Records accepted requests but deliberately does not simulate executions."""

    def __init__(self) -> None:
        self._acks_by_client_id: dict[str, BrokerOrderAck] = {}
        self._requests_by_broker_id: dict[str, OrderRequest] = {}
        self._fills_by_broker_id: dict[str, list[Fill]] = {}
        self._cancelled: set[str] = set()
        self._lock = RLock()

    def submit_order(self, request: OrderRequest) -> BrokerOrderAck:
        with self._lock:
            existing = self._acks_by_client_id.get(request.client_order_id)
            if existing is not None:
                if self._requests_by_broker_id[existing.broker_order_id] != request:
                    raise ValueError(
                        "client_order_id already submitted with a different request"
                    )
                return existing
            ack = BrokerOrderAck(
                broker_order_id=f"broker-{len(self._acks_by_client_id) + 1:08d}",
                accepted_at=datetime.now(),
            )
            self._acks_by_client_id[request.client_order_id] = ack
            self._requests_by_broker_id[ack.broker_order_id] = request
            self._fills_by_broker_id[ack.broker_order_id] = []
            return ack

    def cancel_order(self, broker_order_id: str) -> bool:
        with self._lock:
            if broker_order_id not in self._requests_by_broker_id:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}")
            self._cancelled.add(broker_order_id)
            return True

    def poll_fills(self, broker_order_id: str) -> Sequence[Fill]:
        with self._lock:
            if broker_order_id not in self._requests_by_broker_id:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}")
            return tuple(self._fills_by_broker_id[broker_order_id])

    def publish_fill(self, broker_order_id: str, fill: Fill) -> None:
        with self._lock:
            request = self._requests_by_broker_id.get(broker_order_id)
            if request is None:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}")
            if fill.symbol != request.symbol or fill.side != request.side:
                raise ValueError("fill symbol and side must match the submitted request")
            fills = self._fills_by_broker_id[broker_order_id]
            for existing in fills:
                if existing.fill_id == fill.fill_id:
                    if existing != fill:
                        raise ValueError("fill_id already exists with different data")
                    return
            fills.append(fill)

    def is_cancelled(self, broker_order_id: str) -> bool:
        with self._lock:
            return broker_order_id in self._cancelled


class SystemClock:
    def now(self) -> datetime:
        return datetime.now()

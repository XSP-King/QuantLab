"""Deterministic in-memory PaperBroker for limit, market, and cancellation simulation."""

from __future__ import annotations

from dataclasses import dataclass
import math
from datetime import datetime
from threading import RLock
from typing import Mapping, Sequence

from trading_workbench.models import (
    BrokerOrderAck,
    Fill,
    MarketBar,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)


@dataclass(frozen=True)
class PaperBrokerConfig:
    commission_bps: float = 1.0
    fixed_commission: float = 0.0
    stamp_duty_bps: float = 0.0
    slippage_bps: float = 5.0
    partial_fill_ratio: float = 1.0

    def __post_init__(self) -> None:
        for name, value in (
            ("commission_bps", self.commission_bps),
            ("stamp_duty_bps", self.stamp_duty_bps),
            ("slippage_bps", self.slippage_bps),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if not math.isfinite(self.fixed_commission) or self.fixed_commission < 0:
            raise ValueError("fixed_commission must be finite and non-negative")
        if not math.isfinite(self.partial_fill_ratio) or not 0 < self.partial_fill_ratio <= 1:
            raise ValueError("partial_fill_ratio must be in the range (0, 1]")


class PaperBroker:
    """Matches submitted orders locally when a market bar is supplied."""

    def __init__(self, config: PaperBrokerConfig | None = None) -> None:
        self.config = config or PaperBrokerConfig()
        self._acks: dict[str, BrokerOrderAck] = {}
        self._requests: dict[str, OrderRequest] = {}
        self._broker_by_client: dict[str, str] = {}
        self._fills: dict[str, list[Fill]] = {}
        self._cancelled: set[str] = set()
        self._filled_quantity: dict[str, int] = {}
        self._frozen_cash = 0.0
        self._frozen_positions: dict[str, int] = {}
        self._bars: dict[str, MarketBar] = {}
        self._lock = RLock()

    @property
    def frozen_cash(self) -> float:
        with self._lock:
            return self._frozen_cash

    @property
    def frozen_positions(self) -> Mapping[str, int]:
        with self._lock:
            return dict(self._frozen_positions)

    def submit_order(self, request: OrderRequest) -> BrokerOrderAck:
        with self._lock:
            existing_id = self._broker_by_client.get(request.client_order_id)
            if existing_id is not None:
                if self._requests[existing_id] != request:
                    raise ValueError("client_order_id already submitted with a different request")
                return self._acks[existing_id]

            broker_order_id = f"paper-{len(self._requests) + 1:08d}"
            ack = BrokerOrderAck(broker_order_id, request.created_at)
            self._broker_by_client[request.client_order_id] = broker_order_id
            self._requests[broker_order_id] = request
            self._acks[broker_order_id] = ack
            self._fills[broker_order_id] = []
            self._filled_quantity[broker_order_id] = 0

            if request.side == OrderSide.BUY:
                estimated_price = request.reference_price * (
                    1.0 + self.config.slippage_bps / 10000.0
                )
                estimated_notional = request.quantity * estimated_price
                fees = estimated_notional * self.config.commission_bps / 10000.0
                fees += self.config.fixed_commission
                self._frozen_cash += estimated_notional + fees
            else:
                self._frozen_positions[request.symbol] = (
                    self._frozen_positions.get(request.symbol, 0) + request.quantity
                )
            return ack

    def cancel_order(self, broker_order_id: str) -> bool:
        with self._lock:
            request = self._requests.get(broker_order_id)
            if request is None:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}")
            if broker_order_id in self._cancelled:
                return True
            remaining = request.quantity - self._filled_quantity[broker_order_id]
            self._cancelled.add(broker_order_id)
            self._release_remaining(request, broker_order_id, remaining)
            return True

    def poll_fills(self, broker_order_id: str) -> Sequence[Fill]:
        with self._lock:
            if broker_order_id not in self._requests:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}")
            return tuple(self._fills[broker_order_id])

    def update_bar(self, bar: MarketBar) -> tuple[Fill, ...]:
        with self._lock:
            previous = self._bars.get(bar.symbol)
            if previous is not None and bar.timestamp < previous.timestamp:
                raise ValueError("market data updates cannot move backwards in time")
            self._bars[bar.symbol] = bar
            if bar.halted or bar.volume <= 0:
                return ()

            newly_created: list[Fill] = []
            for broker_order_id, request in tuple(self._requests.items()):
                if request.symbol != bar.symbol:
                    continue
                if broker_order_id in self._cancelled:
                    continue
                remaining = request.quantity - self._filled_quantity[broker_order_id]
                if remaining <= 0:
                    continue

                execution_price: float | None = None
                if request.order_type == OrderType.MARKET:
                    if request.side == OrderSide.BUY:
                        execution_price = bar.close * (
                            1.0 + self.config.slippage_bps / 10000.0
                        )
                    else:
                        execution_price = bar.close * (
                            1.0 - self.config.slippage_bps / 10000.0
                        )
                else:
                    limit_price = request.limit_price
                    if limit_price is None:
                        continue
                    if request.side == OrderSide.BUY and bar.low <= limit_price:
                        execution_price = min(limit_price, bar.close)
                    elif request.side == OrderSide.SELL and bar.high >= limit_price:
                        execution_price = max(limit_price, bar.close)

                if execution_price is None:
                    continue

                quantity = min(
                    remaining,
                    max(1, math.ceil(remaining * self.config.partial_fill_ratio)),
                )
                notional = quantity * execution_price
                commission = (
                    notional * self.config.commission_bps / 10000.0
                    + self.config.fixed_commission
                )
                stamp_duty = (
                    notional * self.config.stamp_duty_bps / 10000.0
                    if request.side == OrderSide.SELL
                    else 0.0
                )
                fill = Fill(
                    fill_id=f"{broker_order_id}-fill-{len(self._fills[broker_order_id]) + 1:08d}",
                    order_id="pending",
                    symbol=request.symbol,
                    side=request.side,
                    quantity=quantity,
                    price=execution_price,
                    commission=commission,
                    other_fees=stamp_duty,
                    timestamp=bar.timestamp,
                )
                # The TradingEngine supplies the local order_id; this broker exposes a mapping.
                local_order_id = getattr(self, "_local_order_ids", {}).get(broker_order_id)
                if local_order_id:
                    object.__setattr__(fill, "order_id", local_order_id)

                self._fills[broker_order_id].append(fill)
                self._filled_quantity[broker_order_id] += quantity
                self._release_fill_reserve(request, broker_order_id, quantity, execution_price)
                newly_created.append(fill)
            return tuple(newly_created)

    def bind_local_order(self, broker_order_id: str, local_order_id: str) -> None:
        with self._lock:
            if not hasattr(self, "_local_order_ids"):
                self._local_order_ids = {}
            self._local_order_ids[broker_order_id] = local_order_id

    def is_cancelled(self, broker_order_id: str) -> bool:
        with self._lock:
            return broker_order_id in self._cancelled

    def request_for(self, broker_order_id: str) -> OrderRequest:
        with self._lock:
            try:
                return self._requests[broker_order_id]
            except KeyError as exc:
                raise KeyError(f"unknown broker_order_id: {broker_order_id}") from exc

    def _release_fill_reserve(
        self,
        request: OrderRequest,
        broker_order_id: str,
        quantity: int,
        execution_price: float,
    ) -> None:
        if request.side == OrderSide.BUY:
            estimated_price = request.reference_price * (
                1.0 + self.config.slippage_bps / 10000.0
            )
            estimated_per_share = estimated_price + (
                self.config.commission_bps / 10000.0 * estimated_price
                + self.config.fixed_commission / request.quantity
            )
            release = quantity * estimated_per_share
            self._frozen_cash = max(0.0, self._frozen_cash - release)
        else:
            remaining_frozen = (
                self._frozen_positions.get(request.symbol, 0) - quantity
            )
            if remaining_frozen <= 0:
                self._frozen_positions.pop(request.symbol, None)
            else:
                self._frozen_positions[request.symbol] = remaining_frozen

    def _release_remaining(
        self,
        request: OrderRequest,
        broker_order_id: str,
        remaining: int,
    ) -> None:
        if request.side == OrderSide.BUY:
            estimated_price = request.reference_price * (
                1.0 + self.config.slippage_bps / 10000.0
            )
            estimated_per_share = estimated_price + (
                self.config.commission_bps / 10000.0 * estimated_price
                + self.config.fixed_commission / request.quantity
            )
            self._frozen_cash = max(0.0, self._frozen_cash - remaining * estimated_per_share)
        else:
            frozen = self._frozen_positions.get(request.symbol, 0) - remaining
            if frozen <= 0:
                self._frozen_positions.pop(request.symbol, None)
            else:
                self._frozen_positions[request.symbol] = frozen

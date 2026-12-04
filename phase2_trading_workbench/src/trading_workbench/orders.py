"""In-memory order lifecycle manager with client-key idempotency."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from threading import RLock

from trading_workbench.models import (
    Fill,
    Order,
    OrderRequest,
    OrderStatus,
)


class OrderManager:
    _ACTIVE_STATUSES = {
        OrderStatus.NEW,
        OrderStatus.SUBMITTED,
        OrderStatus.PARTIALLY_FILLED,
    }

    def __init__(self) -> None:
        self._orders: dict[str, Order] = {}
        self._client_ids: dict[str, str] = {}
        self._fills: dict[str, Fill] = {}
        self._lock = RLock()

    def create(self, request: OrderRequest) -> tuple[Order, bool]:
        with self._lock:
            existing_id = self._client_ids.get(request.client_order_id)
            if existing_id is not None:
                existing = self._orders[existing_id]
                if existing.request != request:
                    raise ValueError(
                        "client_order_id already exists with a different request"
                    )
                return existing, False

            order_id = f"order-{len(self._orders) + 1:08d}"
            order = Order(
                order_id=order_id,
                request=request,
                updated_at=request.created_at,
            )
            self._orders[order_id] = order
            self._client_ids[request.client_order_id] = order_id
            return order, True

    def restore_order(self, order: Order) -> None:
        with self._lock:
            existing = self._orders.get(order.order_id)
            if existing is not None and existing != order:
                raise ValueError("stored order conflicts with in-memory order")
            self._orders[order.order_id] = order
            self._client_ids[order.request.client_order_id] = order.order_id

    def restore_fill(self, fill: Fill) -> None:
        with self._lock:
            self._fills[fill.fill_id] = fill

    def get(self, order_id: str) -> Order:
        with self._lock:
            try:
                return self._orders[order_id]
            except KeyError as exc:
                raise KeyError(f"unknown order_id: {order_id}") from exc

    def get_by_client_id(self, client_order_id: str) -> Order | None:
        with self._lock:
            order_id = self._client_ids.get(client_order_id)
            return self._orders.get(order_id) if order_id is not None else None

    def list_orders(self) -> tuple[Order, ...]:
        with self._lock:
            return tuple(self._orders.values())

    def has_active_order(self, symbol: str) -> bool:
        with self._lock:
            return any(
                order.request.symbol == symbol
                and order.status in self._ACTIVE_STATUSES
                for order in self._orders.values()
            )

    def mark_submitted(
        self,
        order_id: str,
        broker_order_id: str,
        timestamp: datetime,
    ) -> Order:
        with self._lock:
            order = self.get(order_id)
            if order.status == OrderStatus.SUBMITTED:
                if order.broker_order_id != broker_order_id:
                    raise ValueError("submitted order has a different broker order id")
                return order
            if order.status != OrderStatus.NEW:
                raise ValueError(f"cannot submit order in {order.status.value} state")
            updated = replace(
                order,
                status=OrderStatus.SUBMITTED,
                broker_order_id=broker_order_id,
                updated_at=timestamp,
            )
            self._orders[order_id] = updated
            return updated

    def reject(self, order_id: str, reason: str, timestamp: datetime) -> Order:
        if not reason:
            raise ValueError("rejection reason must be non-empty")
        with self._lock:
            order = self.get(order_id)
            if order.status != OrderStatus.NEW:
                raise ValueError(f"cannot reject order in {order.status.value} state")
            updated = replace(
                order,
                status=OrderStatus.REJECTED,
                rejection_reason=reason,
                updated_at=timestamp,
            )
            self._orders[order_id] = updated
            return updated

    def validate_fill(self, fill: Fill) -> bool:
        """Validate fill and return False for an already-applied identical fill."""
        with self._lock:
            previous = self._fills.get(fill.fill_id)
            if previous is not None:
                if previous != fill:
                    raise ValueError("fill_id was already recorded with different data")
                return False
            order = self.get(fill.order_id)
            if order.status not in (
                OrderStatus.SUBMITTED,
                OrderStatus.PARTIALLY_FILLED,
            ):
                raise ValueError(f"cannot fill order in {order.status.value} state")
            if fill.symbol != order.request.symbol or fill.side != order.request.side:
                raise ValueError("fill symbol and side must match the order")
            if order.filled_quantity + fill.quantity > order.request.quantity:
                raise ValueError("fill quantity exceeds remaining order quantity")
            return True

    def record_fill(self, fill: Fill) -> tuple[Order, bool]:
        with self._lock:
            is_new = self.validate_fill(fill)
            if not is_new:
                return self.get(fill.order_id), False
            order = self.get(fill.order_id)
            total_filled = order.filled_quantity + fill.quantity
            old_notional = (
                (order.average_fill_price or 0.0) * order.filled_quantity
            )
            average_price = (
                old_notional + fill.price * fill.quantity
            ) / total_filled
            status = (
                OrderStatus.FILLED
                if total_filled == order.request.quantity
                else OrderStatus.PARTIALLY_FILLED
            )
            updated = replace(
                order,
                status=status,
                filled_quantity=total_filled,
                average_fill_price=average_price,
                updated_at=fill.timestamp,
            )
            self._orders[order.order_id] = updated
            self._fills[fill.fill_id] = fill
            return updated, True

    def cancel(self, order_id: str, timestamp: datetime) -> Order:
        with self._lock:
            order = self.get(order_id)
            if order.status not in (
                OrderStatus.SUBMITTED,
                OrderStatus.PARTIALLY_FILLED,
            ):
                raise ValueError(f"cannot cancel order in {order.status.value} state")
            updated = replace(
                order,
                status=OrderStatus.CANCELLED,
                updated_at=timestamp,
            )
            self._orders[order_id] = updated
            return updated

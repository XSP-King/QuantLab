"""Typed domain objects shared across trading-workbench modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
import math
from types import MappingProxyType
from typing import Mapping


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(str, Enum):
    NEW = "new"
    SUBMITTED = "submitted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass(frozen=True)
class MarketBar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    halted: bool = False

    def __post_init__(self) -> None:
        _require_non_empty(self.symbol, "symbol")
        if not isinstance(self.timestamp, datetime):
            raise TypeError("timestamp must be a datetime")
        for name, value in (
            ("open", self.open),
            ("high", self.high),
            ("low", self.low),
            ("close", self.close),
        ):
            _require_finite_positive(value, name)
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high must be at least open, close, and low")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("low must be at most open, close, and high")
        if not math.isfinite(self.volume) or self.volume < 0:
            raise ValueError("volume must be finite and non-negative")
        if not isinstance(self.halted, bool):
            raise TypeError("halted must be a bool")


@dataclass(frozen=True)
class Position:
    symbol: str
    quantity: int
    average_cost: float
    last_price: float

    def __post_init__(self) -> None:
        _require_non_empty(self.symbol, "symbol")
        if not isinstance(self.quantity, int) or isinstance(self.quantity, bool):
            raise TypeError("position quantity must be an integer")
        if self.quantity <= 0:
            raise ValueError("position quantity must be positive")
        _require_finite_positive(self.average_cost, "average_cost")
        _require_finite_positive(self.last_price, "last_price")

    @property
    def market_value(self) -> float:
        return self.quantity * self.last_price


@dataclass(frozen=True)
class AccountSnapshot:
    cash: float
    positions: Mapping[str, Position]
    realized_pnl: float
    total_fees: float

    def __post_init__(self) -> None:
        if not math.isfinite(self.cash) or self.cash < -1e-8:
            raise ValueError("cash must be finite and non-negative")
        if not math.isfinite(self.realized_pnl):
            raise ValueError("realized_pnl must be finite")
        if not math.isfinite(self.total_fees) or self.total_fees < 0:
            raise ValueError("total_fees must be finite and non-negative")
        copied = dict(self.positions)
        if any(symbol != position.symbol for symbol, position in copied.items()):
            raise ValueError("position mapping keys must match position symbols")
        object.__setattr__(self, "positions", MappingProxyType(copied))

    @property
    def market_value(self) -> float:
        return sum(position.market_value for position in self.positions.values())

    @property
    def equity(self) -> float:
        return self.cash + self.market_value

    def quantity(self, symbol: str) -> int:
        position = self.positions.get(symbol)
        return position.quantity if position else 0


@dataclass(frozen=True)
class TargetPosition:
    symbol: str
    quantity: int

    def __post_init__(self) -> None:
        _require_non_empty(self.symbol, "symbol")
        if not isinstance(self.quantity, int) or isinstance(self.quantity, bool):
            raise TypeError("target quantity must be an integer")
        if self.quantity < 0:
            raise ValueError("target quantity cannot be negative")


@dataclass(frozen=True)
class OrderRequest:
    client_order_id: str
    strategy_id: str
    symbol: str
    side: OrderSide
    quantity: int
    order_type: OrderType
    reference_price: float
    created_at: datetime
    limit_price: float | None = None

    def __post_init__(self) -> None:
        _require_non_empty(self.client_order_id, "client_order_id")
        _require_non_empty(self.strategy_id, "strategy_id")
        _require_non_empty(self.symbol, "symbol")
        if not isinstance(self.side, OrderSide):
            raise TypeError("side must be an OrderSide")
        if not isinstance(self.order_type, OrderType):
            raise TypeError("order_type must be an OrderType")
        if not isinstance(self.quantity, int) or isinstance(self.quantity, bool):
            raise TypeError("order quantity must be an integer")
        if self.quantity <= 0:
            raise ValueError("order quantity must be positive")
        _require_finite_positive(self.reference_price, "reference_price")
        if not isinstance(self.created_at, datetime):
            raise TypeError("created_at must be a datetime")
        if self.order_type == OrderType.LIMIT:
            if self.limit_price is None:
                raise ValueError("limit orders require a limit_price")
            _require_finite_positive(self.limit_price, "limit_price")
        elif self.limit_price is not None:
            raise ValueError("market orders cannot specify limit_price")


@dataclass(frozen=True)
class Order:
    order_id: str
    request: OrderRequest
    status: OrderStatus = OrderStatus.NEW
    broker_order_id: str | None = None
    filled_quantity: int = 0
    average_fill_price: float | None = None
    rejection_reason: str | None = None
    updated_at: datetime = field(default_factory=datetime.now)

    def __post_init__(self) -> None:
        _require_non_empty(self.order_id, "order_id")
        if not isinstance(self.status, OrderStatus):
            raise TypeError("status must be an OrderStatus")
        if not 0 <= self.filled_quantity <= self.request.quantity:
            raise ValueError("filled_quantity must be between zero and order quantity")
        if self.average_fill_price is not None:
            _require_finite_positive(self.average_fill_price, "average_fill_price")


@dataclass(frozen=True)
class Fill:
    fill_id: str
    order_id: str
    symbol: str
    side: OrderSide
    quantity: int
    price: float
    commission: float
    other_fees: float
    timestamp: datetime

    def __post_init__(self) -> None:
        _require_non_empty(self.fill_id, "fill_id")
        _require_non_empty(self.order_id, "order_id")
        _require_non_empty(self.symbol, "symbol")
        if not isinstance(self.side, OrderSide):
            raise TypeError("side must be an OrderSide")
        if not isinstance(self.quantity, int) or isinstance(self.quantity, bool):
            raise TypeError("fill quantity must be an integer")
        if self.quantity <= 0:
            raise ValueError("fill quantity must be positive")
        _require_finite_positive(self.price, "price")
        for name, value in (
            ("commission", self.commission),
            ("other_fees", self.other_fees),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and non-negative")
        if not isinstance(self.timestamp, datetime):
            raise TypeError("timestamp must be a datetime")


@dataclass(frozen=True)
class BrokerOrderAck:
    broker_order_id: str
    accepted_at: datetime

    def __post_init__(self) -> None:
        _require_non_empty(self.broker_order_id, "broker_order_id")
        if not isinstance(self.accepted_at, datetime):
            raise TypeError("accepted_at must be a datetime")


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.allowed and self.reason is not None:
            raise ValueError("allowed decisions cannot have a rejection reason")
        if not self.allowed and not self.reason:
            raise ValueError("rejected decisions require a reason")


@dataclass(frozen=True)
class RejectedOrder:
    request: OrderRequest
    reason: str


@dataclass(frozen=True)
class EngineCycleResult:
    strategy_id: str
    timestamp: datetime
    submitted_orders: tuple[Order, ...]
    rejected_orders: tuple[RejectedOrder, ...]


def _require_non_empty(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")


def _require_finite_positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")

"""Ports that keep strategy, market data, risk, and broker implementations apart."""

from __future__ import annotations

from typing import Mapping, Protocol, Sequence

from trading_workbench.models import (
    AccountSnapshot,
    BrokerOrderAck,
    Fill,
    MarketBar,
    OrderRequest,
    RiskDecision,
    TargetPosition,
)


class MarketData(Protocol):
    def latest_bars(self, symbols: Sequence[str]) -> Mapping[str, MarketBar]:
        """Return the latest validated bar for every requested symbol."""


class Strategy(Protocol):
    def generate_targets(
        self,
        bars: Mapping[str, MarketBar],
        portfolio: AccountSnapshot,
    ) -> Sequence[TargetPosition]:
        """Return desired absolute share quantities without mutating the account."""


class RiskManager(Protocol):
    def evaluate(
        self,
        request: OrderRequest,
        bar: MarketBar,
        portfolio: AccountSnapshot,
    ) -> RiskDecision:
        """Allow or reject an order and explain any rejection."""


class BrokerAdapter(Protocol):
    def submit_order(self, request: OrderRequest) -> BrokerOrderAck:
        """Submit idempotently by request.client_order_id."""

    def cancel_order(self, broker_order_id: str) -> bool:
        """Request cancellation; return whether the broker accepted it."""

    def poll_fills(self, broker_order_id: str) -> Sequence[Fill]:
        """Return newly observed fills for the broker order."""

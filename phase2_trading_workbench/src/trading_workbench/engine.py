"""Trading-cycle orchestration across strategy, risk, orders, portfolio, and broker."""

from __future__ import annotations

from datetime import datetime
from threading import RLock
from typing import Sequence

from trading_workbench.interfaces import (
    BrokerAdapter,
    MarketData,
    RiskManager,
    Strategy,
)
from trading_workbench.models import (
    AccountSnapshot,
    EngineCycleResult,
    Fill,
    MarketBar,
    Order,
    OrderRequest,
    OrderSide,
    OrderType,
    OrderStatus,
    Position,
    RejectedOrder,
    TargetPosition,
)
from trading_workbench.orders import OrderManager
from trading_workbench.portfolio import Portfolio


class TradingEngine:
    def __init__(
        self,
        market_data: MarketData,
        strategy: Strategy,
        risk_manager: RiskManager,
        order_manager: OrderManager,
        portfolio: Portfolio,
        broker: BrokerAdapter,
    ) -> None:
        self.market_data = market_data
        self.strategy = strategy
        self.risk_manager = risk_manager
        self.order_manager = order_manager
        self.portfolio = portfolio
        self.broker = broker
        self._lock = RLock()

    def run_cycle(
        self,
        strategy_id: str,
        symbols: Sequence[str],
    ) -> EngineCycleResult:
        if not strategy_id or not strategy_id.strip():
            raise ValueError("strategy_id must be a non-empty string")
        if isinstance(symbols, str):
            raise TypeError("symbols must be a sequence of symbol strings")
        if not symbols:
            raise ValueError("symbols cannot be empty")
        if any(not isinstance(symbol, str) or not symbol.strip() for symbol in symbols):
            raise ValueError("symbols must contain non-empty strings")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols cannot contain duplicates")

        with self._lock:
            bars = self.market_data.latest_bars(symbols)
            missing = set(symbols).difference(bars)
            if missing:
                raise ValueError(
                    f"market data omitted requested symbols: {', '.join(sorted(missing))}"
                )
            for symbol, bar in bars.items():
                if symbol != bar.symbol:
                    raise ValueError("market data mapping key does not match bar symbol")

            cycle_time = max(bar.timestamp for bar in bars.values())
            snapshot = self.portfolio.mark_to_market(
                {symbol: bar.close for symbol, bar in bars.items()}
            )
            targets = tuple(self.strategy.generate_targets(bars, snapshot))
            self._validate_targets(targets, set(symbols))

            submitted: list[Order] = []
            rejected: list[RejectedOrder] = []
            risk_snapshot = snapshot
            for target in targets:
                bar = bars[target.symbol]
                current_quantity = snapshot.quantity(target.symbol)
                delta = target.quantity - current_quantity
                if delta == 0:
                    continue
                side = OrderSide.BUY if delta > 0 else OrderSide.SELL
                request = OrderRequest(
                    client_order_id=self._client_order_id(
                        strategy_id,
                        target.symbol,
                        side,
                        abs(delta),
                        bar.timestamp,
                    ),
                    strategy_id=strategy_id,
                    symbol=target.symbol,
                    side=side,
                    quantity=abs(delta),
                    order_type=OrderType.MARKET,
                    reference_price=bar.close,
                    created_at=bar.timestamp,
                )

                previous = self.order_manager.get_by_client_id(
                    request.client_order_id
                )
                if previous is not None:
                    if previous.status == OrderStatus.NEW:
                        submitted.append(self._submit_new_order(previous))
                    else:
                        submitted.append(previous)
                    continue

                if self.order_manager.has_active_order(target.symbol):
                    rejected.append(
                        RejectedOrder(request, "active_order_exists")
                    )
                    continue

                decision = self.risk_manager.evaluate(request, bar, risk_snapshot)
                if not decision.allowed:
                    rejected.append(RejectedOrder(request, decision.reason or "rejected"))
                    continue

                order, created = self.order_manager.create(request)
                if created or order.status == OrderStatus.NEW:
                    order = self._submit_new_order(order)
                submitted.append(order)
                risk_snapshot = _reserve_estimated_order(risk_snapshot, request)

            return EngineCycleResult(
                strategy_id=strategy_id,
                timestamp=cycle_time,
                submitted_orders=tuple(submitted),
                rejected_orders=tuple(rejected),
            )

    def process_fill(self, fill: Fill) -> AccountSnapshot:
        """Apply an observed fill once to both the portfolio and order lifecycle."""
        with self._lock:
            is_new = self.order_manager.validate_fill(fill)
            if not is_new:
                return self.portfolio.snapshot()
            self.portfolio.validate_fill(fill)
            snapshot = self.portfolio.apply_fill(fill)
            self.order_manager.record_fill(fill)
            return snapshot

    def sync_fills(self, order_id: str) -> tuple[AccountSnapshot, ...]:
        order = self.order_manager.get(order_id)
        if not order.broker_order_id:
            raise ValueError("order has not been submitted to the broker")
        snapshots = []
        for fill in self.broker.poll_fills(order.broker_order_id):
            snapshots.append(self.process_fill(fill))
        return tuple(snapshots)

    def cancel_order(self, order_id: str) -> Order:
        with self._lock:
            order = self.order_manager.get(order_id)
            if not order.broker_order_id:
                raise ValueError("order has not been submitted to the broker")
            if order.status not in (
                OrderStatus.SUBMITTED,
                OrderStatus.PARTIALLY_FILLED,
            ):
                raise ValueError(f"cannot cancel order in {order.status.value} state")
            accepted = self.broker.cancel_order(order.broker_order_id)
            if not accepted:
                return order
            return self.order_manager.cancel(order_id, datetime.now())

    def _submit_new_order(self, order: Order) -> Order:
        acknowledgement = self.broker.submit_order(order.request)
        bind_local_order = getattr(self.broker, "bind_local_order", None)
        if bind_local_order is not None:
            bind_local_order(acknowledgement.broker_order_id, order.order_id)
        return self.order_manager.mark_submitted(
            order.order_id,
            acknowledgement.broker_order_id,
            acknowledgement.accepted_at,
        )

    @staticmethod
    def _validate_targets(
        targets: Sequence[TargetPosition],
        requested_symbols: set[str],
    ) -> None:
        seen: set[str] = set()
        for target in targets:
            if not isinstance(target, TargetPosition):
                raise TypeError("strategies must return TargetPosition instances")
            if target.symbol not in requested_symbols:
                raise ValueError(
                    f"strategy target {target.symbol} was not requested from market data"
                )
            if target.symbol in seen:
                raise ValueError(f"strategy returned duplicate target for {target.symbol}")
            seen.add(target.symbol)

    @staticmethod
    def _client_order_id(
        strategy_id: str,
        symbol: str,
        side: OrderSide,
        quantity: int,
        timestamp: datetime,
    ) -> str:
        return "|".join(
            (
                strategy_id,
                timestamp.isoformat(),
                symbol,
                side.value,
                str(quantity),
            )
        )


def _reserve_estimated_order(
    snapshot: AccountSnapshot,
    request: OrderRequest,
) -> AccountSnapshot:
    """Conservatively project accepted orders before evaluating the next one."""
    positions = dict(snapshot.positions)
    notional = request.quantity * request.reference_price
    cash = snapshot.cash
    position = positions.get(request.symbol)
    if request.side == OrderSide.BUY:
        cash = max(0.0, cash - notional)
        old_quantity = position.quantity if position else 0
        old_cost = position.average_cost * old_quantity if position else 0.0
        quantity = old_quantity + request.quantity
        average_cost = (old_cost + notional) / quantity
        positions[request.symbol] = Position(
            symbol=request.symbol,
            quantity=quantity,
            average_cost=average_cost,
            last_price=request.reference_price,
        )
    else:
        if position is None or request.quantity > position.quantity:
            raise ValueError("accepted sell request exceeds portfolio position")
        remaining = position.quantity - request.quantity
        if remaining:
            positions[request.symbol] = Position(
                symbol=request.symbol,
                quantity=remaining,
                average_cost=position.average_cost,
                last_price=request.reference_price,
            )
        else:
            positions.pop(request.symbol)
    return AccountSnapshot(
        cash=cash,
        positions=positions,
        realized_pnl=snapshot.realized_pnl,
        total_fees=snapshot.total_fees,
    )

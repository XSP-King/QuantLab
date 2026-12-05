"""Persistent application service for database and scheduled trading cycles."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from threading import RLock

from trading_workbench.adapters import InMemoryMarketData, RecordingBrokerAdapter
from trading_workbench.database import StateStore
from trading_workbench.engine import TradingEngine
from trading_workbench.models import (
    EngineCycleResult, Fill, MarketBar, OrderRequest, OrderSide, OrderType,
)
from trading_workbench.orders import OrderManager
from trading_workbench.portfolio import Portfolio
from trading_workbench.risk import BasicRiskManager
from trading_workbench.strategies import FixedTargetStrategy


class PersistentWorkbench:
    """Builds a trading workbench and persists its observable state."""

    def __init__(
        self,
        database_path: str | Path,
        strategy_targets: dict[str, int],
        initial_cash: float = 100_000,
        strategy_id: str = "persistent_demo",
        broker=None,
        risk_manager=None,
        strategy=None,
    ) -> None:
        self.store = StateStore(database_path)
        self.strategy_id = strategy_id
        bars = self.store.load_market_bars()
        self.market_data = InMemoryMarketData(bars)

        snapshot = self.store.latest_account_snapshot()
        self.portfolio = (
            Portfolio.restore(snapshot) if snapshot is not None
            else Portfolio(initial_cash)
        )
        self.order_manager = OrderManager()
        for order in self.store.load_orders():
            self.order_manager.restore_order(order)
        for fill in self.store.load_fills():
            self.order_manager.restore_fill(fill)
            self.portfolio.restore_fill(fill)

        self.broker = broker or RecordingBrokerAdapter()
        self.strategy = strategy or FixedTargetStrategy(strategy_targets)
        self.risk = risk_manager or BasicRiskManager()
        self.engine = TradingEngine(
            market_data=self.market_data,
            strategy=self.strategy,
            risk_manager=self.risk,
            order_manager=self.order_manager,
            portfolio=self.portfolio,
            broker=self.broker,
        )
        self._lock = RLock()

    def update_market_bar(self, bar: MarketBar) -> bool:
        with self._lock:
            inserted = self.store.upsert_market_bar(bar)
            self.market_data.update(bar)
            if inserted:
                update_bar = getattr(self.broker, "update_bar", None)
                if update_bar is not None:
                    for fill in update_bar(bar):
                        self.process_fill(fill)
                self.store.audit("market_update", f"saved market bar for {bar.symbol}", {
                    "symbol": bar.symbol,
                    "timestamp": bar.timestamp.isoformat(),
                    "close": bar.close,
                })
            return inserted

    def run_cycle(self, symbols: tuple[str, ...]) -> EngineCycleResult:
        with self._lock:
            try:
                result = self.engine.run_cycle(self.strategy_id, symbols)
            except Exception as exc:
                self.store.save_strategy_run(
                    self.strategy_id,
                    datetime.now(),
                    "error",
                    {"symbols": symbols, "error": str(exc)},
                )
                self.store.audit("strategy_error", str(exc), {
                    "strategy_id": self.strategy_id,
                    "symbols": list(symbols),
                })
                raise

            for order in result.submitted_orders:
                self.store.save_order(order)
            for rejected in result.rejected_orders:
                self.store.save_risk_event(
                    result.timestamp,
                    self.strategy_id,
                    rejected.request.symbol,
                    rejected.reason,
                    {"client_order_id": rejected.request.client_order_id,
                     "severity": "circuit_breaker" if "circuit_breaker" in rejected.reason else "restriction",
                     "side": rejected.request.side.value,
                     "quantity": rejected.request.quantity},
                )
            snapshot = self.portfolio.snapshot()
            self.store.save_account_snapshot(snapshot, result.timestamp)
            self.store.save_strategy_run(
                self.strategy_id,
                result.timestamp,
                "success",
                {
                    "submitted": len(result.submitted_orders),
                    "rejected": len(result.rejected_orders),
                    "equity": snapshot.equity,
                },
            )
            self.store.audit("strategy_cycle", f"completed {self.strategy_id}", {
                "submitted": len(result.submitted_orders),
                "rejected": len(result.rejected_orders),
            })
            return result

    def process_fill(self, fill: Fill):
        with self._lock:
            snapshot = self.engine.process_fill(fill)
            self.store.save_fill(fill)
            order = self.order_manager.get(fill.order_id)
            self.store.save_order(order)
            self.store.save_account_snapshot(snapshot, fill.timestamp)
            self.store.audit("fill", f"processed fill {fill.fill_id}", {
                "order_id": fill.order_id,
                "symbol": fill.symbol,
                "quantity": fill.quantity,
            })
            return snapshot

    def emergency_close(self, symbols: tuple[str, ...] | None = None):
        """Submit explicitly requested sell-to-zero orders through the paper broker only."""
        with self._lock:
            if not hasattr(self.broker, "update_bar"):
                raise RuntimeError("emergency close is available only with PaperBroker")
            snapshot = self.portfolio.snapshot()
            selected = tuple(symbols) if symbols is not None else tuple(snapshot.positions)
            if not selected:
                raise ValueError("no positions selected for emergency close")
            if len(set(selected)) != len(selected):
                raise ValueError("symbols cannot contain duplicates")
            held = tuple(symbol for symbol in selected if snapshot.quantity(symbol) > 0)
            if not held:
                return (), tuple({"symbol": symbol, "reason": "no_position"} for symbol in selected)
            bars = self.market_data.latest_bars(held)
            submitted = []
            skipped = []
            for symbol in selected:
                quantity = snapshot.quantity(symbol)
                if quantity <= 0:
                    skipped.append({"symbol": symbol, "reason": "no_position"})
                    continue
                bar = bars[symbol]
                if bar.halted or bar.volume <= 0:
                    skipped.append({"symbol": symbol, "reason": "symbol_not_tradeable"})
                    continue
                client_order_id = "|".join((
                    "manual-close", self.strategy_id, bar.timestamp.isoformat(),
                    symbol, str(quantity),
                ))
                request = OrderRequest(
                    client_order_id=client_order_id,
                    strategy_id=self.strategy_id,
                    symbol=symbol,
                    side=OrderSide.SELL,
                    quantity=quantity,
                    order_type=OrderType.MARKET,
                    reference_price=bar.close,
                    created_at=bar.timestamp,
                )
                order, created = self.order_manager.create(request)
                if created or order.status.value == "new":
                    ack = self.broker.submit_order(request)
                    bind_local_order = getattr(self.broker, "bind_local_order", None)
                    if bind_local_order is not None:
                        bind_local_order(ack.broker_order_id, order.order_id)
                    order = self.order_manager.mark_submitted(
                        order.order_id, ack.broker_order_id, ack.accepted_at,
                    )
                self.store.save_order(order)
                submitted.append(order)
            self.store.audit("emergency_close", "paper sell-to-zero requests submitted", {
                "symbols": selected,
                "orders": [order.order_id for order in submitted],
                "skipped": skipped,
            })
            return tuple(submitted), tuple(skipped)

    def missing_symbols(self, symbols: tuple[str, ...]) -> tuple[str, ...]:
        known = {bar.symbol for bar in self.store.load_market_bars()}
        return tuple(symbol for symbol in symbols if symbol not in known)

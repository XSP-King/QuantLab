from __future__ import annotations

from datetime import datetime, timedelta
import sys
from pathlib import Path
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_DIR))

from trading_workbench.adapters import InMemoryMarketData, RecordingBrokerAdapter
from trading_workbench.engine import TradingEngine
from trading_workbench.models import (
    Fill,
    MarketBar,
    OrderSide,
    OrderStatus,
    Position,
)
from trading_workbench.orders import OrderManager
from trading_workbench.portfolio import Portfolio
from trading_workbench.risk import BasicRiskConfig, BasicRiskManager
from trading_workbench.strategies import FixedTargetStrategy


class TradingWorkbenchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.timestamp = datetime(2024, 1, 2, 15, 0)
        self.bars = {
            "AAA": self.make_bar("AAA", 10.0),
            "BBB": self.make_bar("BBB", 20.0),
        }

    def make_bar(
        self,
        symbol: str,
        price: float,
        timestamp: datetime | None = None,
        halted: bool = False,
        volume: float = 10_000,
    ) -> MarketBar:
        return MarketBar(
            symbol=symbol,
            timestamp=timestamp or self.timestamp,
            open=price,
            high=price,
            low=price,
            close=price,
            volume=volume,
            halted=halted,
        )

    def build_engine(
        self,
        targets: dict[str, int],
        cash: float = 100_000,
        risk_config: BasicRiskConfig | None = None,
    ) -> tuple[TradingEngine, Portfolio, RecordingBrokerAdapter, OrderManager]:
        portfolio = Portfolio(cash)
        broker = RecordingBrokerAdapter()
        orders = OrderManager()
        engine = TradingEngine(
            market_data=InMemoryMarketData(tuple(self.bars.values())),
            strategy=FixedTargetStrategy(targets),
            risk_manager=BasicRiskManager(risk_config),
            order_manager=orders,
            portfolio=portfolio,
            broker=broker,
        )
        return engine, portfolio, broker, orders

    def test_strategy_only_returns_targets_without_mutating_snapshot(self) -> None:
        snapshot = Portfolio(50_000).snapshot()
        strategy = FixedTargetStrategy({"AAA": 100})

        targets = strategy.generate_targets(self.bars, snapshot)

        self.assertEqual(targets[0].quantity, 100)
        self.assertEqual(snapshot.cash, 50_000)
        with self.assertRaises(TypeError):
            strategy.targets["AAA"] = 200

    def test_engine_submits_order_and_duplicate_cycle_does_not_duplicate(self) -> None:
        engine, portfolio, broker, orders = self.build_engine({"AAA": 100})

        first = engine.run_cycle("demo", ["AAA"])
        repeated = engine.run_cycle("demo", ["AAA"])

        self.assertEqual(len(first.submitted_orders), 1)
        self.assertEqual(first.submitted_orders[0].status, OrderStatus.SUBMITTED)
        self.assertEqual(repeated.submitted_orders, first.submitted_orders)
        self.assertEqual(len(orders.list_orders()), 1)
        self.assertEqual(portfolio.snapshot().quantity("AAA"), 0)
        self.assertEqual(first.submitted_orders[0].broker_order_id, "broker-00000001")

    def test_fill_updates_portfolio_and_is_idempotent(self) -> None:
        engine, portfolio, broker, orders = self.build_engine({"AAA": 100})
        order = engine.run_cycle("demo", ["AAA"]).submitted_orders[0]
        fill = Fill(
            fill_id="fill-1",
            order_id=order.order_id,
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=100,
            price=10,
            commission=1,
            other_fees=0,
            timestamp=self.timestamp + timedelta(minutes=1),
        )
        broker.publish_fill(order.broker_order_id or "", fill)

        first_snapshots = engine.sync_fills(order.order_id)
        second_snapshots = engine.sync_fills(order.order_id)
        snapshot = portfolio.snapshot()

        self.assertEqual(len(first_snapshots), 1)
        self.assertEqual(len(second_snapshots), 1)
        self.assertAlmostEqual(snapshot.cash, 98_999)
        self.assertEqual(snapshot.quantity("AAA"), 100)
        self.assertAlmostEqual(snapshot.equity, 99_999)
        self.assertEqual(snapshot.total_fees, 1)
        self.assertEqual(orders.get(order.order_id).status, OrderStatus.FILLED)

    def test_partial_fill_then_cancel_preserves_filled_position(self) -> None:
        engine, portfolio, broker, orders = self.build_engine({"AAA": 200})
        order = engine.run_cycle("demo", ["AAA"]).submitted_orders[0]
        partial_fill = Fill(
            fill_id="partial-1",
            order_id=order.order_id,
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=100,
            price=10,
            commission=1,
            other_fees=0,
            timestamp=self.timestamp + timedelta(minutes=1),
        )
        broker.publish_fill(order.broker_order_id or "", partial_fill)
        engine.sync_fills(order.order_id)

        cancelled = engine.cancel_order(order.order_id)

        self.assertEqual(cancelled.status, OrderStatus.CANCELLED)
        self.assertEqual(cancelled.filled_quantity, 100)
        self.assertEqual(portfolio.snapshot().quantity("AAA"), 100)
        self.assertTrue(broker.is_cancelled(order.broker_order_id or ""))
        self.assertEqual(orders.get(order.order_id).status, OrderStatus.CANCELLED)

    def test_risk_rejects_halted_blacklisted_and_overweight_orders(self) -> None:
        halted_data = InMemoryMarketData([self.make_bar("AAA", 10, halted=True)])
        halted_engine = TradingEngine(
            halted_data,
            FixedTargetStrategy({"AAA": 100}),
            BasicRiskManager(),
            OrderManager(),
            Portfolio(100_000),
            RecordingBrokerAdapter(),
        )
        halted_result = halted_engine.run_cycle("demo", ["AAA"])
        self.assertEqual(
            halted_result.rejected_orders[0].reason,
            "symbol_not_tradeable",
        )

        engine, _, _, _ = self.build_engine(
            {"AAA": 100},
            risk_config=BasicRiskConfig(blacklisted_symbols=frozenset({"AAA"})),
        )
        blacklist_result = engine.run_cycle("demo", ["AAA"])
        self.assertEqual(
            blacklist_result.rejected_orders[0].reason,
            "symbol_blacklisted",
        )

        engine, _, _, _ = self.build_engine(
            {"AAA": 100},
            risk_config=BasicRiskConfig(max_symbol_weight=0.005),
        )
        overweight_result = engine.run_cycle("demo", ["AAA"])
        self.assertEqual(
            overweight_result.rejected_orders[0].reason,
            "max_symbol_weight_exceeded",
        )

    def test_risk_reserves_cash_across_orders_in_same_cycle(self) -> None:
        engine, _, _, _ = self.build_engine(
            {"AAA": 100, "BBB": 100},
            cash=1_500,
            risk_config=BasicRiskConfig(
                max_order_notional=5_000,
                max_symbol_weight=1,
            ),
        )

        result = engine.run_cycle("demo", ["AAA", "BBB"])

        self.assertEqual(len(result.submitted_orders), 1)
        self.assertEqual(len(result.rejected_orders), 1)
        self.assertEqual(result.rejected_orders[0].reason, "insufficient_cash")

    def test_portfolio_rejects_over_sell_and_cash_negative_fill(self) -> None:
        portfolio = Portfolio(1_000)
        sell_fill = Fill(
            fill_id="oversell",
            order_id="order-1",
            symbol="AAA",
            side=OrderSide.SELL,
            quantity=100,
            price=10,
            commission=0,
            other_fees=0,
            timestamp=self.timestamp,
        )
        with self.assertRaisesRegex(ValueError, "exceeds available position"):
            portfolio.apply_fill(sell_fill)

        expensive_buy = Fill(
            fill_id="too-expensive",
            order_id="order-2",
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=101,
            price=10,
            commission=1,
            other_fees=0,
            timestamp=self.timestamp,
        )
        with self.assertRaisesRegex(ValueError, "cash negative"):
            portfolio.apply_fill(expensive_buy)
        self.assertEqual(portfolio.snapshot().cash, 1_000)
        self.assertFalse(portfolio.snapshot().positions)

    def test_sell_fill_updates_realized_pnl_and_releases_position(self) -> None:
        portfolio = Portfolio(2_000)
        buy = Fill(
            fill_id="buy",
            order_id="order-buy",
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=100,
            price=10,
            commission=1,
            other_fees=0,
            timestamp=self.timestamp,
        )
        portfolio.apply_fill(buy)
        sell = Fill(
            fill_id="sell",
            order_id="order-sell",
            symbol="AAA",
            side=OrderSide.SELL,
            quantity=100,
            price=12,
            commission=2,
            other_fees=0,
            timestamp=self.timestamp + timedelta(days=1),
        )

        snapshot = portfolio.apply_fill(sell)

        self.assertAlmostEqual(snapshot.cash, 2_197)
        self.assertEqual(snapshot.quantity("AAA"), 0)
        self.assertAlmostEqual(snapshot.realized_pnl, 197)
        self.assertAlmostEqual(snapshot.total_fees, 3)

    def test_market_data_rejects_missing_symbols_duplicates_and_old_updates(self) -> None:
        market_data = InMemoryMarketData([self.bars["AAA"]])
        with self.assertRaisesRegex(KeyError, "BBB"):
            market_data.latest_bars(["AAA", "BBB"])
        with self.assertRaisesRegex(ValueError, "duplicates"):
            market_data.latest_bars(["AAA", "AAA"])
        with self.assertRaisesRegex(ValueError, "backwards"):
            market_data.update(
                self.make_bar(
                    "AAA",
                    9,
                    timestamp=self.timestamp - timedelta(days=1),
                )
            )
        with self.assertRaisesRegex(TypeError, "sequence of symbol strings"):
            engine, _, _, _ = self.build_engine({"AAA": 0})
            engine.run_cycle("demo", "AAA")

    def test_order_manager_rejects_conflicting_idempotency_key(self) -> None:
        engine, _, _, orders = self.build_engine({"AAA": 100})
        order = engine.run_cycle("demo", ["AAA"]).submitted_orders[0]
        different_request = order.request.__class__(
            client_order_id=order.request.client_order_id,
            strategy_id="other",
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=100,
            order_type=order.request.order_type,
            reference_price=10,
            created_at=self.timestamp,
        )

        with self.assertRaisesRegex(ValueError, "different request"):
            orders.create(different_request)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_DIR))

from trading_workbench.engine import TradingEngine
from trading_workbench.adapters import InMemoryMarketData
from trading_workbench.models import (
    MarketBar,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)
from trading_workbench.orders import OrderManager
from trading_workbench.paper import PaperBroker, PaperBrokerConfig
from trading_workbench.portfolio import Portfolio
from trading_workbench.risk import BasicRiskManager
from trading_workbench.strategies import FixedTargetStrategy


class PaperBrokerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.timestamp = datetime(2024, 1, 2, 15, 0)

    def bar(self, close: float = 10.0, timestamp: datetime | None = None,
            halted: bool = False) -> MarketBar:
        return MarketBar(
            symbol="AAA",
            timestamp=timestamp or self.timestamp,
            open=close,
            high=close + 1,
            low=close - 1,
            close=close,
            volume=100_000,
            halted=halted,
        )

    def build_engine(self, broker: PaperBroker, cash: float = 100_000):
        portfolio = Portfolio(cash)
        orders = OrderManager()
        engine = TradingEngine(
            InMemoryMarketData([self.bar()]),
            FixedTargetStrategy({"AAA": 100}),
            BasicRiskManager(),
            orders,
            portfolio,
            broker,
        )
        return engine, portfolio, orders

    def test_market_buy_matches_with_slippage_and_fees(self) -> None:
        broker = PaperBroker(PaperBrokerConfig(
            commission_bps=100,
            fixed_commission=1,
            slippage_bps=100,
        ))
        engine, portfolio, _ = self.build_engine(broker)
        order = engine.run_cycle("demo", ["AAA"]).submitted_orders[0]

        fills = broker.update_bar(self.bar())

        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0].order_id, order.order_id)
        snapshot = engine.process_fill(fills[0])
        self.assertEqual(snapshot.quantity("AAA"), 100)
        self.assertAlmostEqual(fills[0].price, 10.1)
        self.assertAlmostEqual(fills[0].commission, 11.1)
        self.assertAlmostEqual(snapshot.cash, 98_978.9)

    def test_limit_buy_only_matches_when_low_touches_limit(self) -> None:
        broker = PaperBroker()
        orders = OrderManager()
        request = OrderRequest(
            client_order_id="limit-buy",
            strategy_id="demo",
            symbol="AAA",
            side=OrderSide.BUY,
            quantity=100,
            order_type=OrderType.LIMIT,
            reference_price=10,
            created_at=self.timestamp,
            limit_price=9.5,
        )
        order, _ = orders.create(request)
        order = orders.mark_submitted(
            order.order_id,
            broker.submit_order(request).broker_order_id,
            self.timestamp,
        )

        self.assertEqual(broker.update_bar(MarketBar(
            symbol="AAA", timestamp=self.timestamp,
            open=10.0, high=10.5, low=9.8, close=10.0, volume=100_000,
        )), ())
        fills = broker.update_bar(MarketBar(
            symbol="AAA", timestamp=self.timestamp + timedelta(minutes=1),
            open=9.8, high=10.0, low=9.2, close=9.8, volume=100_000,
        ))

        self.assertEqual(len(fills), 1)
        self.assertEqual(fills[0].quantity, 100)
        self.assertAlmostEqual(fills[0].price, 9.5)

    def test_limit_sell_requires_high_at_or_above_limit(self) -> None:
        broker = PaperBroker()
        orders = OrderManager()
        request = OrderRequest(
            client_order_id="limit-sell",
            strategy_id="demo",
            symbol="AAA",
            side=OrderSide.SELL,
            quantity=50,
            order_type=OrderType.LIMIT,
            reference_price=12,
            created_at=self.timestamp,
            limit_price=12.5,
        )
        order, _ = orders.create(request)
        broker.submit_order(request)

        self.assertEqual(broker.update_bar(MarketBar(
            symbol="AAA", timestamp=self.timestamp,
            open=12.0, high=12.4, low=11.8, close=12.0, volume=100_000,
        )), ())
        fills = broker.update_bar(MarketBar(
            symbol="AAA", timestamp=self.timestamp + timedelta(minutes=1),
            open=12.0, high=13.0, low=11.8, close=12.8, volume=100_000,
        ))

        self.assertEqual(len(fills), 1)
        self.assertAlmostEqual(fills[0].price, 12.8)

    def test_partial_fill_and_cancel_leave_remaining_unfilled(self) -> None:
        broker = PaperBroker(PaperBrokerConfig(partial_fill_ratio=0.5))
        engine, portfolio, orders = self.build_engine(broker, cash=10_000)
        order = engine.run_cycle("demo", ["AAA"]).submitted_orders[0]

        first = broker.update_bar(self.bar())[0]
        engine.process_fill(first)

        self.assertEqual(orders.get(order.order_id).status, OrderStatus.PARTIALLY_FILLED)
        cancelled = engine.cancel_order(order.order_id)
        self.assertEqual(cancelled.status, OrderStatus.CANCELLED)
        self.assertTrue(broker.is_cancelled(order.broker_order_id))
        self.assertEqual(portfolio.snapshot().quantity("AAA"), 50)

    def test_halt_and_zero_volume_do_not_match(self) -> None:
        broker = PaperBroker()
        engine, _, _ = self.build_engine(broker)
        engine.run_cycle("demo", ["AAA"])

        halted = MarketBar(
            symbol="AAA", timestamp=self.timestamp,
            open=10, high=10, low=10, close=10,
            volume=100, halted=True,
        )
        zero_volume = MarketBar(
            symbol="AAA", timestamp=self.timestamp,
            open=10, high=10, low=10, close=10,
            volume=0,
        )

        self.assertEqual(broker.update_bar(halted), ())
        self.assertEqual(broker.update_bar(zero_volume), ())

    def test_sell_fill_includes_stamp_duty_and_releases_frozen_position(self) -> None:
        broker = PaperBroker(PaperBrokerConfig(stamp_duty_bps=100, slippage_bps=0))
        portfolio = Portfolio(1_000)
        orders = OrderManager()
        buy_request = OrderRequest(
            client_order_id="buy", strategy_id="demo", symbol="AAA",
            side=OrderSide.BUY, quantity=100, order_type=OrderType.MARKET,
            reference_price=10, created_at=self.timestamp,
        )
        buy_order, _ = orders.create(buy_request)
        buy_ack = broker.submit_order(buy_request)
        orders.mark_submitted(buy_order.order_id, buy_ack.broker_order_id, self.timestamp)
        portfolio.apply_fill(broker.update_bar(self.bar())[0].__class__(
            fill_id="buy-fill", order_id=buy_order.order_id, symbol="AAA",
            side=OrderSide.BUY, quantity=100, price=10,
            commission=0, other_fees=0, timestamp=self.timestamp,
        ))

        sell_request = OrderRequest(
            client_order_id="sell", strategy_id="demo", symbol="AAA",
            side=OrderSide.SELL, quantity=100, order_type=OrderType.MARKET,
            reference_price=12, created_at=self.timestamp + timedelta(minutes=1),
        )
        sell_order, _ = orders.create(sell_request)
        sell_ack = broker.submit_order(sell_request)
        sell_order = orders.mark_submitted(
            sell_order.order_id, sell_ack.broker_order_id,
            sell_request.created_at,
        )
        broker.bind_local_order(sell_ack.broker_order_id, sell_order.order_id)

        sell_fills = broker.update_bar(MarketBar(
            symbol="AAA", timestamp=sell_request.created_at,
            open=12, high=12.5, low=11.8, close=12, volume=100_000,
        ))

        self.assertEqual(len(sell_fills), 1)
        self.assertAlmostEqual(sell_fills[0].other_fees, 12.0)
        self.assertEqual(broker.frozen_positions.get("AAA", 0), 0)


if __name__ == "__main__":
    unittest.main()

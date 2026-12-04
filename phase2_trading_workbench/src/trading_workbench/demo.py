"""Run one transparent, in-memory trading cycle without a real broker."""

from __future__ import annotations

from datetime import datetime

from trading_workbench.adapters import InMemoryMarketData, RecordingBrokerAdapter
from trading_workbench.engine import TradingEngine
from trading_workbench.models import Fill, MarketBar, OrderSide
from trading_workbench.orders import OrderManager
from trading_workbench.portfolio import Portfolio
from trading_workbench.risk import BasicRiskManager
from trading_workbench.strategies import FixedTargetStrategy


def main() -> int:
    timestamp = datetime(2024, 1, 2, 15, 0)
    bar = MarketBar(
        symbol="000001.XSHE",
        timestamp=timestamp,
        open=10.0,
        high=10.2,
        low=9.9,
        close=10.1,
        volume=1_000_000,
    )
    portfolio = Portfolio(initial_cash=100_000)
    broker = RecordingBrokerAdapter()
    order_manager = OrderManager()
    engine = TradingEngine(
        market_data=InMemoryMarketData([bar]),
        strategy=FixedTargetStrategy({"000001.XSHE": 100}),
        risk_manager=BasicRiskManager(),
        order_manager=order_manager,
        portfolio=portfolio,
        broker=broker,
    )

    cycle = engine.run_cycle("demo_strategy", [bar.symbol])
    for rejected in cycle.rejected_orders:
        print(f"REJECTED {rejected.request.symbol}: {rejected.reason}")
    for order in cycle.submitted_orders:
        print(
            f"SUBMITTED {order.order_id} {order.request.side.value} "
            f"{order.request.quantity} {order.request.symbol}; "
            f"broker_id={order.broker_order_id}"
        )
        fill = Fill(
            fill_id="demo-fill-1",
            order_id=order.order_id,
            symbol=order.request.symbol,
            side=OrderSide.BUY,
            quantity=order.request.quantity,
            price=bar.close,
            commission=5.0,
            other_fees=0.0,
            timestamp=timestamp,
        )
        engine.process_fill(fill)

    snapshot = portfolio.snapshot()
    print(
        f"cash={snapshot.cash:.2f}, market_value={snapshot.market_value:.2f}, "
        f"equity={snapshot.equity:.2f}, positions={dict(snapshot.positions)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

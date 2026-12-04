"""Run the persistent workbench and optionally expose it over FastAPI."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta

from trading_workbench.application import PersistentWorkbench
from trading_workbench.models import MarketBar


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default="quantlab_phase2.db")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()

    workbench = PersistentWorkbench(
        args.database,
        strategy_targets={"AAA": 100},
        initial_cash=100_000,
        strategy_id="persistent_demo",
    )
    timestamp = datetime(2024, 1, 2, 15, 0)
    workbench.update_market_bar(MarketBar(
        symbol="AAA", timestamp=timestamp,
        open=10, high=10.5, low=9.8, close=10,
        volume=100_000,
    ))
    result = workbench.run_cycle(("AAA",))

    print("submitted:", [order.order_id for order in result.submitted_orders])
    print("rejected:", [rejected.reason for rejected in result.rejected_orders])
    print("cash/equity:", workbench.portfolio.snapshot().cash,
          workbench.portfolio.snapshot().equity)

    if args.serve:
        import uvicorn
        from trading_workbench.api import create_app
        from trading_workbench.scheduler import TradingScheduler

        scheduler = TradingScheduler(workbench)
        app = create_app(workbench, scheduler)
        uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()

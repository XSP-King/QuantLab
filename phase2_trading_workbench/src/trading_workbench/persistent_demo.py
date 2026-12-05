"""Run the persistent PaperBroker workbench and local monitoring API."""

from __future__ import annotations

import argparse
from datetime import datetime

from trading_workbench.application import PersistentWorkbench
from trading_workbench.config import AppConfig
from trading_workbench.logging_config import configure_logging
from trading_workbench.models import MarketBar
from trading_workbench.paper import PaperBroker, PaperBrokerConfig
from trading_workbench.risk_controls import RiskControlManager
from trading_workbench.runner import StrategyRunner, StrategyRunnerConfig


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--frequency", choices=("daily", "monthly"), default="daily")
    args = parser.parse_args()

    config = AppConfig.from_env()
    configure_logging(config.log_path)
    broker = PaperBroker(PaperBrokerConfig(
        commission_bps=1.0, stamp_duty_bps=5.0,
        slippage_bps=5.0, partial_fill_ratio=1.0,
    ))
    workbench = PersistentWorkbench(
        args.database or config.database_path,
        strategy_targets={"AAA": 100},
        initial_cash=100_000,
        strategy_id="persistent_demo",
        broker=broker,
    )
    risk = RiskControlManager(workbench.store)
    workbench.risk = risk
    workbench.engine.risk_manager = risk

    runner = StrategyRunner(
        workbench, strategy_id="persistent_demo", symbols=("AAA",),
        config=StrategyRunnerConfig(args.frequency),
    )

    if args.serve:
        import uvicorn
        from trading_workbench.api import create_app

        runner.start()
        app = create_app(workbench, runner=runner, api_key=config.api_key)
        uvicorn.run(app, host=config.api_host, port=config.api_port, timeout_keep_alive=5)
        return

    timestamp = datetime.now().replace(second=0, microsecond=0)
    workbench.update_market_bar(MarketBar(
        symbol="AAA", timestamp=timestamp,
        open=10, high=10.5, low=9.8, close=10,
        volume=100_000,
    ))
    result = runner.run_now()
    runner.shutdown()
    print("submitted:", [order.order_id for order in result.submitted_orders])
    print("rejected:", [rejected.reason for rejected in result.rejected_orders])
    snapshot = workbench.portfolio.snapshot()
    print("cash/equity:", snapshot.cash, snapshot.equity)


if __name__ == "__main__":
    main()

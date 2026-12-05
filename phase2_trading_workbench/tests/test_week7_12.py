from __future__ import annotations

from datetime import datetime
from pathlib import Path
import tempfile
import unittest

import sys
SOURCE_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_DIR))

from trading_workbench.application import PersistentWorkbench
from trading_workbench.models import MarketBar, OrderRequest, OrderSide, OrderType
from trading_workbench.reliability import RetryPolicy, backup_database, retry
from trading_workbench.risk import EnhancedRiskConfig, EnhancedRiskManager
from trading_workbench.runner import StrategyRunner, StrategyRunnerConfig


class Week712Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "workbench.db"
        self.workbench = PersistentWorkbench(self.db, {"AAA": 100})
        self.workbench.update_market_bar(MarketBar(
            symbol="AAA", timestamp=datetime(2024, 1, 2, 15),
            open=10, high=10, low=10, close=10, volume=100000,
        ))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_runner_lifecycle_persists_and_manual_run_is_safe(self) -> None:
        runner = StrategyRunner(self.workbench, "demo", ("AAA",), StrategyRunnerConfig("daily", {"fast": 5}))
        runner.start()
        runner.pause()
        runner.resume()
        result = runner.run_now()
        snapshot = runner.snapshot()

        restored = StrategyRunner(self.workbench, "demo", ("AAA",))
        self.assertEqual(snapshot["status"], "running")
        self.assertEqual(restored.snapshot()["status"], "running")
        self.assertEqual(len(result.submitted_orders), 1)

    def test_enhanced_risk_daily_limit_and_circuit_breaker(self) -> None:
        risk = EnhancedRiskManager(EnhancedRiskConfig(max_daily_orders=1))
        bar = MarketBar(symbol="AAA", timestamp=datetime(2024, 1, 2), open=10, high=10, low=10, close=10, volume=1000)
        request = OrderRequest("c1", "demo", "AAA", OrderSide.BUY, 1, OrderType.MARKET, 10, bar.timestamp)

        first = risk.evaluate(request, bar, self.workbench.portfolio.snapshot())
        second = risk.evaluate(request, bar, self.workbench.portfolio.snapshot())
        risk.record_trade_result(-1)

        self.assertTrue(first.allowed)
        self.assertFalse(second.allowed)
        self.assertEqual(second.reason, "max_daily_orders_exceeded")

    def test_retry_backup_and_persistence_status(self) -> None:
        attempts = []
        def flaky():
            attempts.append(1)
            if len(attempts) < 3:
                raise OSError("temporary IO failure")
            return "ok"

        self.assertEqual(retry(flaky, RetryPolicy(attempts=3, backoff_seconds=0)), "ok")
        backup = backup_database(self.db, Path(self.temp.name) / "backup.db")
        self.assertTrue(backup.is_file())
        status = self.workbench.store.market_data_status()
        self.assertEqual(status["bars"], 1)


if __name__ == "__main__":
    unittest.main()

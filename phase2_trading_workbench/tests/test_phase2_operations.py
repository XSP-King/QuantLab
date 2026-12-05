from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
import tempfile
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_DIR))

from fastapi.testclient import TestClient

from trading_workbench.api import create_app
from trading_workbench.application import PersistentWorkbench
from trading_workbench.models import AccountSnapshot, Fill, MarketBar, OrderSide
from trading_workbench.paper import PaperBroker
from trading_workbench.portfolio import Portfolio
from trading_workbench.risk_controls import RiskControlConfig, RiskControlManager
from trading_workbench.runner import StrategyRunner, StrategyRunnerConfig


class Phase2OperationsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "state.db"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def workbench(self, strategy_id: str = "demo", targets=None, cash=100_000):
        app = PersistentWorkbench(
            self.database, targets or {"AAA": 100}, initial_cash=cash,
            strategy_id=strategy_id,
        )
        now = datetime.now().replace(microsecond=0)
        app.update_market_bar(MarketBar(
            symbol="AAA", timestamp=now, open=10, high=10.5,
            low=9.5, close=10, volume=10_000,
        ))
        return app, now

    def test_strategy_runner_state_and_schedule_period_idempotency(self) -> None:
        app, _ = self.workbench()
        runner = StrategyRunner(app, "demo", ("AAA",), StrategyRunnerConfig("daily"))
        self.assertEqual(runner.state()["status"], "stopped")
        runner.start()

        first = runner._scheduled_run()
        duplicate = runner._scheduled_run()

        self.assertIsNotNone(first)
        self.assertIsNone(duplicate)
        self.assertEqual(runner.state()["last_signal"]["submitted"], 1)
        runner.shutdown()

    def test_runner_lifecycle_transitions(self) -> None:
        app, _ = self.workbench()
        runner = StrategyRunner(app, "demo", ("AAA",), StrategyRunnerConfig("monthly"))

        runner.start()
        self.assertEqual(runner.state()["status"], "running")
        runner.pause()
        self.assertEqual(runner.state()["status"], "paused")
        runner.resume()
        self.assertEqual(runner.state()["status"], "running")
        runner.stop()
        self.assertEqual(runner.state()["status"], "stopped")
        runner.shutdown()

    def test_portfolio_weight_rejected_by_advanced_risk(self) -> None:
        app, now = self.workbench(targets={"AAA": 1500}, cash=100_000)
        risk = RiskControlManager(app.store, RiskControlConfig(
            max_symbol_weight=0.1, max_portfolio_weight=0.5,
            max_order_notional=50_000,
        ))
        app.engine.risk_manager = risk

        result = app.engine.run_cycle("demo", ("AAA",))

        self.assertEqual(result.rejected_orders[0].reason, "max_symbol_weight_exceeded")

    def test_api_requires_token_when_configured_and_exposes_monitoring(self) -> None:
        app, _ = self.workbench()
        runner = StrategyRunner(app, "demo", ("AAA",), StrategyRunnerConfig("daily"))
        client = TestClient(create_app(app, runner=runner, api_key="test-secret"))

        self.assertEqual(client.get("/health").status_code, 200)
        self.assertEqual(client.get("/account").status_code, 401)
        authorized = TestClient(create_app(app, runner=runner, api_key="test-secret"),
                                headers={"Authorization": "Bearer test-secret"})
        self.assertEqual(authorized.get("/account").status_code, 200)
        self.assertIn("status", authorized.get("/strategy").json())

    def test_drawdown_circuit_breaker_uses_persisted_equity_history(self) -> None:
        app, now = self.workbench()
        app.store.save_account_snapshot(app.portfolio.snapshot(), now)
        risk = RiskControlManager(app.store, RiskControlConfig(
            max_symbol_weight=0.5, max_portfolio_weight=0.9,
            max_order_notional=50_000, max_drawdown=0.2,
        ))
        from trading_workbench.models import OrderRequest, OrderType
        order_request = OrderRequest(
            "drawdown-test", "demo", "AAA", OrderSide.BUY, 10,
            OrderType.MARKET, 10, now,
        )

        decision = risk.evaluate(order_request, app.market_data.latest_bars(("AAA",))["AAA"],
                                 Portfolio(70_000).snapshot())

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "max_drawdown_circuit_breaker")

    def test_emergency_close_requires_confirmation_and_uses_paper_fill_path(self) -> None:
        app = PersistentWorkbench(self.database, {"AAA": 0}, broker=PaperBroker())
        now = datetime.now().replace(microsecond=0)
        app.update_market_bar(MarketBar(
            symbol="AAA", timestamp=now, open=10, high=10.5,
            low=9.5, close=10, volume=10_000,
        ))
        app.portfolio.apply_fill(Fill(
            fill_id="seed", order_id="seed-order", symbol="AAA",
            side=OrderSide.BUY, quantity=10, price=10,
            commission=0, other_fees=0, timestamp=now,
        ))
        runner = StrategyRunner(app, "demo", ("AAA",), StrategyRunnerConfig("daily"))
        client = TestClient(create_app(app, runner=runner, api_key="local-test-key"),
                            headers={"Authorization": "Bearer local-test-key"})

        denied = client.post("/risk/emergency-close", json={"confirmed": False})
        accepted = client.post("/risk/emergency-close", json={"confirmed": True})

        self.assertEqual(denied.status_code, 400)
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(len(accepted.json()["orders"]), 1)
        self.assertEqual(app.portfolio.snapshot().quantity("AAA"), 10)
        runner.shutdown()

    def test_order_optimistic_version_rejects_stale_update(self) -> None:
        from dataclasses import replace
        app, _ = self.workbench()
        order = app.run_cycle(("AAA",)).submitted_orders[0]
        stale = replace(order, rejection_reason="stale", updated_at=datetime.min)

        with self.assertRaisesRegex(ValueError, "stale order update"):
            app.store.save_order(stale)

    def test_database_backup_contains_saved_state(self) -> None:
        app, _ = self.workbench()
        target = Path(self.temp.name) / "backup.db"

        result = app.store.backup(target)

        self.assertTrue(result.exists())
        from trading_workbench.database import StateStore
        self.assertEqual(StateStore(result).market_data_status()["bars"], 1)


if __name__ == "__main__":
    unittest.main()

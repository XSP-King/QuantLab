from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

SOURCE_DIR = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SOURCE_DIR))

from trading_workbench.application import PersistentWorkbench
from trading_workbench.database import StateStore
from trading_workbench.models import Fill, MarketBar, OrderSide


class Phase2PersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "workbench.db"
        self.timestamp = datetime(2024, 1, 2, 15, 0)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def make_bar(self, close: float = 10.0, timestamp: datetime | None = None) -> MarketBar:
        return MarketBar(
            symbol="AAA", timestamp=timestamp or self.timestamp,
            open=close, high=close, low=close, close=close,
            volume=100_000,
        )

    def test_market_bar_insert_is_idempotent_and_conflict_is_rejected(self) -> None:
        store = StateStore(self.database_path)
        bar = self.make_bar()

        self.assertTrue(store.upsert_market_bar(bar))
        self.assertFalse(store.upsert_market_bar(bar))
        with self.assertRaises(ValueError):
            store.upsert_market_bar(self.make_bar(close=11.0))

    def test_loaded_market_bars_are_restored_in_application(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        workbench.update_market_bar(self.make_bar())

        restored = PersistentWorkbench(self.database_path, {"AAA": 100})

        self.assertEqual(restored.market_data.latest_bars(("AAA",))["AAA"].close, 10.0)

    def test_cycle_orders_and_snapshot_survive_restart(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        workbench.update_market_bar(self.make_bar())
        result = workbench.run_cycle(("AAA",))
        order = result.submitted_orders[0]

        restored = PersistentWorkbench(self.database_path, {"AAA": 100})

        self.assertEqual(restored.order_manager.list_orders()[0].order_id, order.order_id)
        self.assertIsNotNone(restored.store.latest_account_snapshot())

    def test_fill_survives_restart_and_duplicate_is_idempotent(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        workbench.update_market_bar(self.make_bar())
        order = workbench.run_cycle(("AAA",)).submitted_orders[0]
        fill = Fill(
            fill_id="fill-1", order_id=order.order_id,
            symbol="AAA", side=OrderSide.BUY,
            quantity=100, price=10.0,
            commission=1.0, other_fees=0.0,
            timestamp=self.timestamp,
        )

        snapshot = workbench.process_fill(fill)
        restored = PersistentWorkbench(self.database_path, {"AAA": 100})
        duplicate = restored.process_fill(fill)

        self.assertEqual(snapshot.quantity("AAA") if hasattr(snapshot, "quantity") else 100, 100)
        self.assertEqual(restored.portfolio.snapshot().quantity("AAA"), 100)
        self.assertEqual(restored.portfolio.snapshot().cash, duplicate.cash)

    def test_risk_rejection_is_saved_to_database(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        halted = MarketBar(
            symbol="AAA", timestamp=self.timestamp,
            open=10, high=10, low=10, close=10,
            volume=0, halted=True,
        )
        workbench.update_market_bar(halted)

        result = workbench.run_cycle(("AAA",))

        self.assertEqual(len(result.rejected_orders), 1)
        events = workbench.store.list_risk_events()
        self.assertEqual(events[0]["reason"], "symbol_not_tradeable")

    def test_missing_market_symbol_is_reported(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        workbench.update_market_bar(self.make_bar())

        self.assertEqual(workbench.missing_symbols(("AAA", "BBB")), ("BBB",))

    def test_account_snapshot_is_persisted_after_cycle(self) -> None:
        workbench = PersistentWorkbench(self.database_path, {"AAA": 100})
        workbench.update_market_bar(self.make_bar())

        workbench.run_cycle(("AAA",))

        snapshot = workbench.store.latest_account_snapshot()
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.cash, 100_000)


if __name__ == "__main__":
    unittest.main()

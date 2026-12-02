from __future__ import annotations

import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from quantlab.backtest import BacktestConfig, BacktestEngine


class BacktestEngineTests(unittest.TestCase):
    def make_bars(
        self,
        opens: list[float],
        closes: list[float] | None = None,
        volumes: list[float] | None = None,
    ) -> pd.DataFrame:
        closes = closes or opens
        volumes = volumes or [100_000.0] * len(opens)
        index = pd.date_range("2021-01-01", periods=len(opens), freq="D")
        return pd.DataFrame(
            {
                "open": opens,
                "high": [max(open_price, close) for open_price, close in zip(opens, closes)],
                "low": [min(open_price, close) for open_price, close in zip(opens, closes)],
                "close": closes,
                "volume": volumes,
            },
            index=index,
        )

    def test_orders_execute_at_next_open_and_track_cash_and_trades(self) -> None:
        bars = self.make_bars([10, 11, 12, 10])
        signals = pd.Series([1, 0, -1, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=100_000,
            fixed_shares=100,
            commission_rate=0,
            minimum_commission=0,
            stamp_duty_rate=0,
            slippage_rate=0,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)

        self.assertEqual(result.daily["shares"].tolist(), [0, 100, 100, 0])
        self.assertEqual(result.daily["cash"].tolist(), [100_000, 98_900, 98_900, 99_900])
        self.assertEqual(result.orders.query("status == 'filled'")["attempt_date"].tolist(),
                         [bars.index[1], bars.index[3]])
        self.assertEqual(len(result.trades), 1)
        self.assertAlmostEqual(result.trades.iloc[0]["net_pnl"], -100)
        self.assertFalse(result.daily["equity"].isna().any())

    def test_minimum_commission_stamp_duty_and_slippage_are_applied(self) -> None:
        bars = self.make_bars([10, 10, 12, 12])
        signals = pd.Series([1, 0, -1, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=10_000,
            fixed_shares=100,
            commission_rate=0.001,
            minimum_commission=5,
            stamp_duty_rate=0.01,
            slippage_rate=0.01,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)
        filled = result.orders.query("status == 'filled'")

        self.assertEqual(filled.iloc[0]["fill_price"], 10.1)
        self.assertEqual(filled.iloc[0]["commission"], 5)
        self.assertAlmostEqual(filled.iloc[1]["fill_price"], 11.88)
        self.assertEqual(filled.iloc[1]["commission"], 5)
        self.assertAlmostEqual(filled.iloc[1]["stamp_duty"], 11.88)
        self.assertAlmostEqual(result.trades.iloc[0]["net_pnl"], 156.12)

    def test_fraction_sizing_invests_target_fraction_in_lots(self) -> None:
        bars = self.make_bars([10, 10, 10])
        signals = pd.Series([1, 0, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=100_000,
            sizing_mode="position_fraction",
            position_fraction=0.5,
            commission_rate=0,
            minimum_commission=0,
            slippage_rate=0,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)

        self.assertEqual(result.daily["shares"].iloc[1], 5_000)
        self.assertAlmostEqual(result.daily["cash"].iloc[1], 50_000)

    def test_zero_volume_blocks_order_then_retries_next_open(self) -> None:
        bars = self.make_bars([10, 10, 11], volumes=[1000, 0, 1000])
        signals = pd.Series([1, 0, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=100_000,
            commission_rate=0,
            minimum_commission=0,
            slippage_rate=0,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)

        self.assertEqual(result.daily["shares"].tolist(), [0, 0, 100])
        self.assertIn("suspended_or_zero_volume", result.orders["reason"].tolist())
        self.assertEqual(result.orders.query("status == 'filled'")["attempt_date"].iloc[0],
                         bars.index[2])

    def test_locked_limit_up_buy_and_limit_down_sell_are_blocked(self) -> None:
        up_bars = self.make_bars([10, 11, 11], closes=[10, 11, 11])
        up_bars.loc[up_bars.index[1], ["high", "low"]] = 11
        up_signals = pd.Series([1, 0, 0], index=up_bars.index)
        config = BacktestConfig(
            initial_cash=100_000,
            commission_rate=0,
            minimum_commission=0,
            slippage_rate=0,
            price_limit_pct=0.10,
        )

        buy_result = BacktestEngine(config).run(up_bars, up_signals)

        self.assertIn("locked_at_limit_up", buy_result.orders["reason"].tolist())
        self.assertEqual(buy_result.daily["shares"].iloc[1], 0)

        down_bars = self.make_bars([10, 10, 9, 9], closes=[10, 10, 9, 9])
        down_bars.loc[down_bars.index[2], ["high", "low"]] = 9
        down_signals = pd.Series([1, -1, 0, 0], index=down_bars.index)
        sell_result = BacktestEngine(config).run(down_bars, down_signals)

        self.assertIn("locked_at_limit_down", sell_result.orders["reason"].tolist())
        self.assertEqual(sell_result.daily["shares"].iloc[2], 100)
        self.assertEqual(sell_result.daily["shares"].iloc[3], 0)

    def test_insufficient_cash_rejects_fixed_share_order(self) -> None:
        bars = self.make_bars([10, 100, 100])
        signals = pd.Series([1, 0, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=1_000,
            fixed_shares=100,
            commission_rate=0,
            minimum_commission=0,
            slippage_rate=0,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)

        rejected = result.orders.query("status == 'rejected'").iloc[0]
        self.assertEqual(rejected["reason"], "insufficient_cash_for_one_lot")
        self.assertTrue((result.daily["shares"] == 0).all())

    def test_summary_metrics_and_csv_outputs(self) -> None:
        bars = self.make_bars([10, 11, 12, 10])
        signals = pd.Series([1, 0, -1, 0], index=bars.index)
        config = BacktestConfig(
            initial_cash=100_000,
            commission_rate=0,
            minimum_commission=0,
            stamp_duty_rate=0,
            slippage_rate=0,
            price_limit_pct=None,
        )
        result = BacktestEngine(config).run(bars, signals)

        summary = result.summary(periods_per_year=3)
        self.assertEqual(summary["trade_count"], 1)
        self.assertEqual(summary["final_equity"], 99_900)
        self.assertFalse(summary["open_position"])
        with TemporaryDirectory() as output_dir:
            result.save(output_dir)
            self.assertEqual(
                {path.name for path in Path(output_dir).iterdir()},
                {
                    "week4_5_daily.csv",
                    "week4_5_orders.csv",
                    "week4_5_trades.csv",
                    "week4_5_metrics.csv",
                },
            )

    def test_numeric_string_bars_are_normalized(self) -> None:
        bars = self.make_bars([10, 10, 11]).astype(str)
        signals = pd.Series([1, 0, 0], index=bars.index)
        config = BacktestConfig(
            commission_rate=0,
            minimum_commission=0,
            slippage_rate=0,
            price_limit_pct=None,
        )

        result = BacktestEngine(config).run(bars, signals)

        self.assertEqual(result.daily["shares"].iloc[1], 100)

    def test_zero_lot_size_has_a_clear_validation_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "lot_size must be a positive integer"):
            BacktestConfig(lot_size=0)


if __name__ == "__main__":
    unittest.main()

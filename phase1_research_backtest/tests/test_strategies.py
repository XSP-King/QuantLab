from __future__ import annotations

import unittest

import pandas as pd

from quantlab.backtest import BacktestConfig
from quantlab.indicators import macd, sma_crossover_signals
from quantlab.strategies import (
    buy_and_hold_signals,
    macd_crossover_signals,
    moving_average_signals,
)
from quantlab.strategy_report import build_strategy_report
from quantlab.week6_demo import run_strategy_suite


class StrategyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = pd.date_range("2022-01-01", periods=80, freq="D")
        self.close = pd.Series(
            [10 + position * 0.1 + (position % 9) * 0.4 for position in range(80)],
            index=self.index,
            dtype=float,
        )

    def test_buy_and_hold_enters_once_and_does_not_use_future_prices(self) -> None:
        signals = buy_and_hold_signals(self.close)
        changed_future = self.close.copy()
        changed_future.iloc[40:] *= 2
        changed_signals = buy_and_hold_signals(changed_future)

        self.assertEqual(signals.iloc[0], 1)
        self.assertEqual(signals.iloc[1:].sum(), 0)
        self.assertEqual(signals.iloc[:40].tolist(), changed_signals.iloc[:40].tolist())

    def test_moving_average_strategy_matches_indicator_crossover_events(self) -> None:
        signals = moving_average_signals(self.close, short_period=3, long_period=8)
        expected = sma_crossover_signals(
            self.close,
            short_period=3,
            long_period=8,
        )["signal"]

        pd.testing.assert_series_equal(signals, expected)

    def test_macd_signals_match_line_crossings(self) -> None:
        fast_period, slow_period, signal_period = 3, 7, 3
        lines = macd(
            self.close,
            fast_period=fast_period,
            slow_period=slow_period,
            signal_period=signal_period,
        )
        valid = lines.notna().all(axis=1)
        above = lines["macd"] > lines["macd_signal"]
        previous_above = above.shift(1, fill_value=False)
        previous_valid = valid.shift(1, fill_value=False)
        expected = pd.Series(0, index=self.index, dtype="int8", name="signal")
        expected.loc[valid & previous_valid & above & ~previous_above] = 1
        expected.loc[valid & previous_valid & ~above & previous_above] = -1

        pd.testing.assert_series_equal(
            macd_crossover_signals(
                self.close,
                fast_period=fast_period,
                slow_period=slow_period,
                signal_period=signal_period,
            ),
            expected,
        )

    def test_unified_report_contains_week_six_metrics(self) -> None:
        bars = pd.DataFrame(
            {
                "open": self.close,
                "high": self.close * 1.01,
                "low": self.close * 0.99,
                "close": self.close,
                "volume": 100_000,
            },
            index=self.index,
        )
        config = BacktestConfig(
            initial_cash=100_000,
            sizing_mode="position_fraction",
            position_fraction=1,
            commission_rate=0,
            minimum_commission=0,
            stamp_duty_rate=0,
            slippage_rate=0,
            price_limit_pct=None,
        )
        results = run_strategy_suite(
            bars,
            config,
            short_period=3,
            long_period=8,
            macd_fast_period=3,
            macd_slow_period=7,
            macd_signal_period=3,
        )
        report = build_strategy_report(results)

        self.assertEqual(
            set(report.index),
            {"buy_and_hold", "sma_crossover", "macd_crossover"},
        )
        self.assertEqual(report.loc["buy_and_hold", "excess_return"], 0)
        self.assertGreater(report.loc["buy_and_hold", "turnover"], 0)
        self.assertTrue((report["max_consecutive_losses"] >= 0).all())
        self.assertTrue((report["trade_count"] >= 0).all())
        self.assertIn("sharpe_ratio", report.columns)
        self.assertIn("max_drawdown", report.columns)


if __name__ == "__main__":
    unittest.main()

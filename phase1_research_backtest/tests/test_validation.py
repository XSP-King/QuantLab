from __future__ import annotations

import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd

from quantlab.backtest import BacktestConfig
from quantlab.strategies import moving_average_signals
from quantlab.validation import (
    evaluate_cost_sensitivity,
    evaluate_sma_grid,
    run_holdout_validation,
    run_walk_forward_validation,
    run_week7,
)


class ValidationTests(unittest.TestCase):
    def make_bars(self, count: int = 80) -> pd.DataFrame:
        index = pd.date_range("2020-01-01", periods=count, freq="B")
        close = pd.Series(
            [
                20 + position * 0.04 + ((position // 5) % 4) * 0.8
                for position in range(count)
            ],
            index=index,
        )
        return pd.DataFrame(
            {
                "open": close,
                "high": close * 1.01,
                "low": close * 0.99,
                "close": close,
                "volume": 100_000,
            },
            index=index,
        )

    def config(self) -> BacktestConfig:
        return BacktestConfig(
            initial_cash=100_000,
            sizing_mode="position_fraction",
            position_fraction=1,
            commission_rate=0.0003,
            minimum_commission=5,
            stamp_duty_rate=0.001,
            slippage_rate=0.001,
            price_limit_pct=None,
        )

    def test_grid_only_contains_valid_sma_pairs_and_ranks_candidates(self) -> None:
        grid = evaluate_sma_grid(
            self.make_bars(),
            config=self.config(),
            short_periods=(2, 4),
            long_periods=(3, 5),
        )

        self.assertEqual(len(grid), 3)
        self.assertTrue((grid["short_period"] < grid["long_period"]).all())
        self.assertEqual(
            grid.iloc[0]["sharpe_ratio"],
            grid["sharpe_ratio"].max(),
        )

    def test_holdout_parameter_choice_uses_training_slice_only(self) -> None:
        bars = self.make_bars()
        changed_test = bars.copy()
        changed_test.loc[
            changed_test.index[56:],
            ["open", "high", "low", "close"],
        ] *= 3
        args = {
            "config": self.config(),
            "train_fraction": 0.7,
            "short_periods": (2, 4),
            "long_periods": (5, 8),
        }

        grid, report, selected, _ = run_holdout_validation(bars, **args)
        changed_grid, changed_report, changed_selected, _ = run_holdout_validation(
            changed_test,
            **args,
        )

        self.assertEqual(selected, changed_selected)
        pd.testing.assert_frame_equal(grid, changed_grid)
        self.assertEqual(
            report.loc["test_selected_sma", "start_date"],
            changed_report.loc["test_selected_sma", "start_date"],
        )
        self.assertEqual(
            set(report.index),
            {"train_selected_sma", "test_selected_sma", "test_buy_and_hold"},
        )

    def test_cost_sensitivity_reuses_signals_and_costs_reduce_returns(self) -> None:
        bars = self.make_bars(30)
        signals = moving_average_signals(bars["close"], 2, 5)
        report = evaluate_cost_sensitivity(
            bars,
            signals,
            self.config(),
            cost_multipliers=(0, 1, 2),
        )

        self.assertEqual(report["cost_multiplier"].tolist(), [0, 1, 2])
        self.assertGreaterEqual(
            report.loc[0, "total_return"],
            report.loc[1, "total_return"],
        )
        self.assertGreaterEqual(
            report.loc[1, "total_return"],
            report.loc[2, "total_return"],
        )

    def test_walk_forward_emits_folds_and_combined_out_of_sample_row(self) -> None:
        report = run_walk_forward_validation(
            self.make_bars(52),
            config=self.config(),
            train_size=20,
            test_size=8,
            step_size=8,
            short_periods=(2, 4),
            long_periods=(5, 8),
        )

        self.assertEqual(report.iloc[-1]["fold"], "ALL_OOS")
        self.assertEqual(len(report), 5)
        self.assertEqual(report.iloc[-1]["test_observations"], 28)
        self.assertTrue((report.iloc[:-1]["short_period"] < report.iloc[:-1]["long_period"]).all())

    def test_walk_forward_rejects_overlapping_test_windows(self) -> None:
        with self.assertRaisesRegex(ValueError, "avoid overlap"):
            run_walk_forward_validation(
                self.make_bars(52),
                config=self.config(),
                train_size=20,
                test_size=10,
                step_size=5,
                short_periods=(2,),
                long_periods=(5,),
            )

    def test_week7_runner_writes_all_reports(self) -> None:
        with TemporaryDirectory() as output_dir:
            reports = run_week7(
                self.make_bars(52),
                output_dir,
                config=self.config(),
                train_fraction=0.65,
                short_periods=(2, 4),
                long_periods=(5, 8),
                train_size=20,
                test_size=8,
                step_size=8,
            )
            expected_files = {
                "week7_parameter_grid_train.csv",
                "week7_holdout_report.csv",
                "week7_cost_sensitivity_test.csv",
                "week7_walk_forward.csv",
            }

            self.assertEqual(
                {path.name for path in Path(output_dir).glob("week7_*.csv")},
                expected_files,
            )
            self.assertEqual(set(reports), {
                "parameter_grid_train",
                "holdout_report",
                "cost_sensitivity_test",
                "walk_forward",
            })


if __name__ == "__main__":
    unittest.main()

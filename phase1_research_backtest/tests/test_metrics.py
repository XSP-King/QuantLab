from __future__ import annotations

import math
import unittest

import pandas as pd

from quantlab.metrics import (
    annualized_return,
    annualized_volatility,
    max_drawdown,
    max_drawdown_details,
    performance_summary,
    sharpe_ratio,
    simulate_signals,
    trade_statistics,
)


class MetricsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = pd.date_range("2021-01-01", periods=8, freq="D")

    def test_annualized_return_and_volatility(self) -> None:
        equity = pd.Series([1.0, 1.1, 1.21], index=self.index[:3])
        returns = pd.Series([0.01, -0.01, 0.02], index=self.index[:3])

        self.assertAlmostEqual(annualized_return(equity, periods_per_year=2), 0.21)
        self.assertGreater(annualized_volatility(returns, periods_per_year=2), 0)

    def test_sharpe_is_undefined_for_constant_returns(self) -> None:
        returns = pd.Series([0.01, 0.01, 0.01], index=self.index[:3])

        self.assertTrue(math.isnan(sharpe_ratio(returns, periods_per_year=252)))

    def test_max_drawdown_includes_peak_trough_and_recovery(self) -> None:
        equity = pd.Series(
            [1.0, 1.1, 0.88, 1.05, 1.1],
            index=self.index[:5],
        )

        details = max_drawdown_details(equity)

        self.assertAlmostEqual(max_drawdown(equity), -0.2)
        self.assertEqual(details.peak_date, self.index[1])
        self.assertEqual(details.trough_date, self.index[2])
        self.assertEqual(details.recovery_date, self.index[4])

    def test_simulation_delays_execution_and_charges_costs(self) -> None:
        close = pd.Series(
            [10, 11, 12, 11, 10, 12, 13, 12],
            index=self.index,
            dtype=float,
        )
        signals = pd.Series([0, 1, 0, -1, 0, 1, 0, -1], index=self.index)

        result = simulate_signals(
            close,
            signals,
            buy_cost_rate=0.01,
            sell_cost_rate=0.02,
        )

        self.assertEqual(result["executed_position"].tolist(), [0, 0, 1, 1, 0, 0, 1, 1])
        self.assertEqual(
            result["position_during_return"].tolist(), [0, 0, 0, 1, 1, 0, 0, 1]
        )
        self.assertEqual(result["trading_cost"].iloc[2], 0.01)
        self.assertEqual(result["trading_cost"].iloc[4], 0.02)
        self.assertEqual(result["gross_strategy_return"].iloc[2], 0.0)
        self.assertLess(result["equity_with_cost"].iloc[-1], result["equity_without_cost"].iloc[-1])

    def test_trade_statistics_excludes_open_final_trade(self) -> None:
        close = pd.Series([10, 10, 9, 9, 12, 12, 10, 11], index=self.index, dtype=float)
        position = pd.Series([0, 0, 1, 1, 0, 0, 1, 1], index=self.index)

        stats = trade_statistics(close, position)

        self.assertEqual(stats["trade_count"], 1)
        self.assertEqual(stats["win_rate"], 1.0)
        self.assertTrue(stats["open_trade"])

    def test_performance_summary_uses_completed_trades(self) -> None:
        close = pd.Series([10, 11, 12, 11, 10, 12, 13, 12], index=self.index, dtype=float)
        signals = pd.Series([0, 1, 0, -1, 0, 1, -1, 0], index=self.index)
        simulation = simulate_signals(close, signals)

        summary = performance_summary(simulation)

        self.assertEqual(summary["trade_count"], 2)
        self.assertIn("annualized_return", summary)
        self.assertIn("max_drawdown", summary)
        self.assertTrue(simulation.columns.is_unique)


if __name__ == "__main__":
    unittest.main()

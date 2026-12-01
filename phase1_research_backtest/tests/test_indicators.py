from __future__ import annotations

import unittest

import pandas as pd

from quantlab.indicators import (
    bollinger_bands,
    ema,
    macd,
    rsi,
    signals_to_positions,
    sma,
    sma_crossover_signals,
)


class IndicatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.index = pd.date_range("2021-01-01", periods=7, freq="D")

    def test_sma_and_ema_keep_warmup_values_missing(self) -> None:
        prices = pd.Series([1, 2, 3, 4], index=self.index[:4], dtype=float)

        simple = sma(prices, 3)
        exponential = ema(prices, 3)

        self.assertTrue(simple.iloc[:2].isna().all())
        self.assertEqual(simple.iloc[2], 2.0)
        self.assertTrue(exponential.iloc[:2].isna().all())
        self.assertAlmostEqual(exponential.iloc[2], 2.25)

    def test_macd_has_expected_columns_and_warmup(self) -> None:
        prices = pd.Series(range(1, 41), index=pd.date_range("2021-01-01", periods=40))

        result = macd(prices, fast_period=3, slow_period=5, signal_period=2)

        self.assertEqual(list(result.columns), ["macd", "macd_signal", "histogram"])
        self.assertTrue(result["macd_signal"].iloc[:5].isna().all())
        self.assertAlmostEqual(
            result["histogram"].dropna().iloc[-1],
            result["macd"].dropna().iloc[-1]
            - result["macd_signal"].dropna().iloc[-1],
        )

    def test_bollinger_bands_are_symmetric_around_middle(self) -> None:
        prices = pd.Series([1, 2, 3, 4], index=self.index[:4], dtype=float)

        bands = bollinger_bands(prices, period=3, standard_deviations=2)

        self.assertTrue(bands.iloc[:2].isna().all().all())
        self.assertAlmostEqual(
            bands["upper"].iloc[-1] - bands["middle"].iloc[-1],
            bands["middle"].iloc[-1] - bands["lower"].iloc[-1],
        )

    def test_rsi_is_bounded_and_handles_no_losses(self) -> None:
        rising = pd.Series(range(1, 8), index=self.index, dtype=float)

        values = rsi(rising, period=2)

        self.assertTrue(values.iloc[:2].isna().all())
        self.assertTrue((values.dropna() >= 0).all())
        self.assertTrue((values.dropna() <= 100).all())
        self.assertEqual(values.iloc[-1], 100.0)

    def test_sma_crossovers_are_events_not_persistent_positions(self) -> None:
        prices = pd.Series([3, 2, 1, 2, 3, 2, 1], index=self.index, dtype=float)

        result = sma_crossover_signals(prices, short_period=2, long_period=3)

        self.assertEqual(result["signal"].tolist(), [0, 0, 0, 0, 1, 0, -1])
        self.assertEqual(signals_to_positions(result["signal"]).tolist(), [0, 0, 0, 0, 1, 1, 0])

    def test_invalid_periods_are_rejected(self) -> None:
        prices = pd.Series([1.0, 2.0, 3.0], index=self.index[:3])

        with self.assertRaisesRegex(ValueError, "positive integer"):
            sma(prices, 0)
        with self.assertRaisesRegex(ValueError, "fast_period"):
            macd(prices, fast_period=5, slow_period=5)

    def test_initial_valid_moving_average_alignment_is_not_a_crossover(self) -> None:
        rising = pd.Series(range(1, 8), index=self.index, dtype=float)

        result = sma_crossover_signals(rising, short_period=2, long_period=3)

        self.assertEqual(result["signal"].tolist(), [0, 0, 0, 0, 0, 0, 0])


if __name__ == "__main__":
    unittest.main()

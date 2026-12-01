from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from quantlab.analysis import run_analysis, summarize_stock
from quantlab.data_loader import load_price_data


class AnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)

    def write_stock(self, symbol: str, closes: tuple[int, int, int]) -> Path:
        rows = ["date,open,close,high,low,volume"]
        for day, close in enumerate(closes, start=1):
            rows.append(
                f"2021-01-0{day},{close},{close},{close},{close},100"
            )
        path = self.directory / f"{symbol}.csv"
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return path

    def test_single_day_summary_has_empty_daily_return_extremes(self) -> None:
        path = self.write_stock("000001.XSHE", (10, 11, 12))
        data = load_price_data(path, start_date="2021-01-02", end_date="2021-01-02")

        summary = summarize_stock("000001", data)

        self.assertIsNone(summary["max_daily_gain"])
        self.assertIsNone(summary["max_daily_gain_date"])
        self.assertIsNone(summary["max_daily_loss"])
        self.assertIsNone(summary["max_daily_loss_date"])
        self.assertEqual(summary["total_return"], 0.0)

    def test_run_analysis_writes_reports_and_chart(self) -> None:
        symbols = ("000001.XSHE", "000002.XSHE", "000004.XSHE")
        self.write_stock(symbols[0], (10, 11, 12))
        self.write_stock(symbols[1], (20, 19, 21))
        self.write_stock(symbols[2], (30, 31, 29))
        output_dir = self.directory / "outputs"

        summary, comparison = run_analysis(self.directory, symbols, output_dir)

        self.assertEqual(len(summary), 3)
        self.assertEqual(len(comparison), 3)
        self.assertTrue((output_dir / "stock_summary.csv").is_file())
        self.assertTrue((output_dir / "stock_comparison.csv").is_file())
        self.assertTrue((output_dir / "price_and_returns.png").is_file())

    def test_run_analysis_requires_three_to_five_symbols(self) -> None:
        with self.assertRaisesRegex(ValueError, "between three and five"):
            run_analysis(self.directory, ("000001.XSHE", "000002.XSHE"), self.directory)


if __name__ == "__main__":
    unittest.main()

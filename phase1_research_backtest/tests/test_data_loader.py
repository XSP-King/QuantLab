from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from quantlab.data_loader import add_returns, compare_stocks, load_price_data


class PriceDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.directory = Path(self.temp_dir.name)

    def write_csv(self, name: str, rows: str) -> Path:
        path = self.directory / name
        path.write_text(rows, encoding="utf-8")
        return path

    def test_load_sorts_dates_and_normalizes_headers(self) -> None:
        path = self.write_csv(
            "000001.XSHE.csv",
            "Date,Open,Close,High,Low,Volume\n"
            "2021-01-05,11,12,12,10,200\n"
            "2021-01-04,10,11,11,9,100\n",
        )

        data = load_price_data(path)

        self.assertEqual(data.index.name, "date")
        self.assertEqual(data.index.tolist(), list(pd.to_datetime(["2021-01-04", "2021-01-05"])))
        self.assertEqual(data["symbol"].unique().tolist(), ["000001"])

    def test_returns_use_close_to_close_change(self) -> None:
        prices = pd.DataFrame(
            {"close": [10.0, 12.0, 9.0]},
            index=pd.to_datetime(["2021-01-04", "2021-01-05", "2021-01-06"]),
        )

        result = add_returns(prices)

        self.assertTrue(pd.isna(result["daily_return"].iloc[0]))
        self.assertAlmostEqual(result["daily_return"].iloc[1], 0.2)
        self.assertAlmostEqual(result["daily_return"].iloc[2], -0.25)
        self.assertAlmostEqual(result["cumulative_return"].iloc[-1], -0.1)

    def test_duplicate_dates_are_reported(self) -> None:
        path = self.write_csv(
            "duplicate.csv",
            "date,open,close,high,low,volume\n"
            "2021-01-04,10,11,11,9,100\n"
            "2021-01-04,11,12,12,10,200\n",
        )

        with self.assertRaisesRegex(ValueError, "duplicate trading dates"):
            load_price_data(path)

    def test_invalid_ohlcv_is_reported(self) -> None:
        path = self.write_csv(
            "invalid.csv",
            "date,open,close,high,low,volume\n"
            "2021-01-04,10,11,10,9,100\n",
        )

        with self.assertRaisesRegex(ValueError, "invalid OHLCV"):
            load_price_data(path)

    def test_date_range_is_inclusive(self) -> None:
        path = self.write_csv(
            "range.csv",
            "date,open,close,high,low,volume\n"
            "2021-01-04,10,11,11,9,100\n"
            "2021-01-05,11,12,12,10,200\n"
            "2021-01-06,12,13,13,11,300\n",
        )

        data = load_price_data(path, start_date="2021-01-05", end_date="2021-01-05")

        self.assertEqual(len(data), 1)
        self.assertEqual(data.index[0], pd.Timestamp("2021-01-05"))

    def test_compare_aligns_symbols_by_date(self) -> None:
        first = self.write_csv(
            "000001.XSHE.csv",
            "date,open,close,high,low,volume\n"
            "2021-01-04,10,10,10,10,100\n"
            "2021-01-05,11,11,11,11,100\n",
        )
        second = self.write_csv(
            "000002.XSHE.csv",
            "date,open,close,high,low,volume\n"
            "2021-01-05,20,20,20,20,100\n"
            "2021-01-06,22,22,22,22,100\n",
        )

        result = compare_stocks([first, second])

        self.assertEqual(len(result), 3)
        self.assertEqual(result.index.name, "date")
        self.assertTrue(pd.isna(result.loc["2021-01-04", "000002_daily_return"]))
        self.assertAlmostEqual(result.loc["2021-01-06", "000002_daily_return"], 0.1)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from quantlab.cli import main


class ProjectCliTests(unittest.TestCase):
    def write_stock(self, directory: Path, symbol: str, offset: int) -> None:
        rows = ["date,open,close,high,low,volume"]
        for day in range(1, 6):
            close = 10 + offset + day
            rows.append(
                f"2021-01-0{day},{close},{close},{close},{close},1000"
            )
        (directory / f"{symbol}.csv").write_text(
            "\n".join(rows) + "\n",
            encoding="utf-8",
        )

    def test_analyze_command_runs_through_unified_entry_point(self) -> None:
        with TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data_dir = root / "data"
            data_dir.mkdir()
            symbols = ("000001.XSHE", "000002.XSHE", "000004.XSHE")
            for offset, symbol in enumerate(symbols):
                self.write_stock(data_dir, symbol, offset)
            output_dir = root / "reports"

            status = main(
                [
                    "analyze",
                    "--data-dir",
                    str(data_dir),
                    "--symbols",
                    *symbols,
                    "--output-dir",
                    str(output_dir),
                ]
            )

            self.assertEqual(status, 0)
            self.assertTrue((output_dir / "stock_summary.csv").is_file())
            self.assertTrue((output_dir / "stock_comparison.csv").is_file())
            self.assertTrue((output_dir / "price_and_returns.png").is_file())

    def test_unknown_command_is_rejected(self) -> None:
        with self.assertRaises(SystemExit) as error:
            main(["unknown"])

        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

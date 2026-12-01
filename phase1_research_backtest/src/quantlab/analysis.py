"""Command-line analysis for the first two weeks of QuantLab exercises."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd

from quantlab.data_loader import add_returns, compare_stocks, load_price_data


DEFAULT_SYMBOLS = ("000001.XSHE", "000002.XSHE", "000004.XSHE")


def summarize_stock(symbol: str, data: pd.DataFrame) -> dict[str, object]:
    """Build a compact summary of price range and daily return extremes."""
    enriched = add_returns(data)
    daily_returns = enriched["daily_return"].dropna()
    highest_date = enriched["close"].idxmax()
    lowest_date = enriched["close"].idxmin()
    if daily_returns.empty:
        max_daily_gain = max_daily_gain_date = None
        max_daily_loss = max_daily_loss_date = None
    else:
        best_date = daily_returns.idxmax()
        worst_date = daily_returns.idxmin()
        max_daily_gain = float(daily_returns.loc[best_date])
        max_daily_gain_date = best_date.date().isoformat()
        max_daily_loss = float(daily_returns.loc[worst_date])
        max_daily_loss_date = worst_date.date().isoformat()

    return {
        "symbol": symbol,
        "start_date": enriched.index.min().date().isoformat(),
        "end_date": enriched.index.max().date().isoformat(),
        "trading_days": len(enriched),
        "latest_close": float(enriched["close"].iloc[-1]),
        "highest_close": float(enriched.loc[highest_date, "close"]),
        "highest_close_date": highest_date.date().isoformat(),
        "lowest_close": float(enriched.loc[lowest_date, "close"]),
        "lowest_close_date": lowest_date.date().isoformat(),
        "max_daily_gain": max_daily_gain,
        "max_daily_gain_date": max_daily_gain_date,
        "max_daily_loss": max_daily_loss,
        "max_daily_loss_date": max_daily_loss_date,
        "total_return": float(enriched["cumulative_return"].iloc[-1]),
    }


def plot_comparison(comparison: pd.DataFrame, output_path: Path) -> None:
    """Save close-price and cumulative-return comparison charts."""
    close_columns = [column for column in comparison if column.endswith("_close")]
    return_columns = [
        column for column in comparison if column.endswith("_cumulative_return")
    ]

    figure, (price_axis, return_axis) = plt.subplots(
        2, 1, figsize=(12, 9), sharex=True, constrained_layout=True
    )
    for column in close_columns:
        price_axis.plot(comparison.index, comparison[column], label=column.removesuffix("_close"))
    price_axis.set_title("Daily closing prices")
    price_axis.set_ylabel("Price")
    price_axis.legend()
    price_axis.grid(True, alpha=0.3)

    for column in return_columns:
        return_axis.plot(
            comparison.index,
            comparison[column] * 100,
            label=column.removesuffix("_cumulative_return"),
        )
    return_axis.set_title("Cumulative returns")
    return_axis.set_ylabel("Return (%)")
    return_axis.set_xlabel("Date")
    return_axis.legend()
    return_axis.grid(True, alpha=0.3)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output_path, dpi=150)
    plt.close(figure)


def run_analysis(
    data_dir: Path,
    symbols: Sequence[str],
    output_dir: Path,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Analyze the selected symbols and write CSV and chart outputs."""
    if not 3 <= len(symbols) <= 5:
        raise ValueError("Select between three and five symbols for this exercise")

    csv_paths = [data_dir / f"{symbol}.csv" for symbol in symbols]
    summaries = [
        summarize_stock(
            symbol,
            load_price_data(path, start_date=start_date, end_date=end_date),
        )
        for symbol, path in zip(symbols, csv_paths)
    ]
    summary_frame = pd.DataFrame(summaries)
    comparison = compare_stocks(csv_paths, start_date=start_date, end_date=end_date)

    output_dir.mkdir(parents=True, exist_ok=True)
    summary_frame.to_csv(output_dir / "stock_summary.csv", index=False)
    comparison.to_csv(output_dir / "stock_comparison.csv", index_label="date")
    plot_comparison(comparison, output_dir / "price_and_returns.png")
    return summary_frame, comparison


def _default_data_dir() -> Path:
    """Locate the course dataset when QuantLab is inside the supplied course folder."""
    repository_root = Path(__file__).resolve().parents[3]
    return (
        repository_root.parent
        / "课程资料"
        / "DeltaTrader-master"
        / "deltatrader"
        / "data"
        / "price"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Load, clean, compare, and plot daily stock price data."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=_default_data_dir(),
        help="Directory containing SYMBOL.csv files (defaults to the course data folder).",
    )
    parser.add_argument(
        "--symbols",
        nargs="+",
        default=list(DEFAULT_SYMBOLS),
        help="Three to five file symbols, for example 000001.XSHE 000002.XSHE 000004.XSHE.",
    )
    parser.add_argument("--start-date", help="Inclusive start date, e.g. 2020-01-01.")
    parser.add_argument("--end-date", help="Inclusive end date, e.g. 2021-12-31.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs"),
        help="Directory for CSV reports and chart.",
    )
    args = parser.parse_args(argv)

    if not args.data_dir.is_dir():
        parser.error(
            f"Data directory does not exist: {args.data_dir}. "
            "Pass --data-dir with the directory containing the course CSV files."
        )

    summary, _ = run_analysis(
        data_dir=args.data_dir,
        symbols=args.symbols,
        output_dir=args.output_dir,
        start_date=args.start_date,
        end_date=args.end_date,
    )
    print(summary.to_string(index=False))
    print(f"\nReports written to: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

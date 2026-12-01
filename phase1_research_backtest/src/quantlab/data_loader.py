"""Load, validate, and transform daily stock price data."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

import pandas as pd


REQUIRED_COLUMNS = ("date", "open", "close", "high", "low", "volume")
ALIASES = {
    "trade_date": "date",
    "datetime": "date",
    "vol": "volume",
}


def load_price_data(
    csv_path: str | Path,
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Load a daily OHLCV CSV and return a date-indexed, validated DataFrame.

    Duplicate dates are treated as invalid input rather than silently removed,
    because conflicting daily bars should be investigated at the data source.
    """
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Price data file does not exist: {path}")

    raw = pd.read_csv(path)
    if raw.empty:
        raise ValueError(f"Price data file is empty: {path}")

    normalized_columns = {
        column: ALIASES.get(str(column).strip().lower(), str(column).strip().lower())
        for column in raw.columns
    }
    data = raw.rename(columns=normalized_columns)
    missing_columns = [column for column in REQUIRED_COLUMNS if column not in data.columns]
    if missing_columns:
        missing = ", ".join(missing_columns)
        raise ValueError(f"{path} is missing required columns: {missing}")

    data = data.loc[:, REQUIRED_COLUMNS].copy()
    parsed_dates = pd.to_datetime(data["date"], errors="coerce")
    if parsed_dates.isna().any():
        bad_rows = (parsed_dates[parsed_dates.isna()].index + 2).tolist()
        raise ValueError(f"{path} contains invalid dates on CSV rows: {bad_rows[:10]}")
    data["date"] = parsed_dates

    for column in REQUIRED_COLUMNS[1:]:
        data[column] = pd.to_numeric(data[column], errors="coerce")
        invalid_values = data[column].isna() | ~data[column].map(math.isfinite)
        invalid_rows = data.index[invalid_values].tolist()
        if invalid_rows:
            csv_rows = [row + 2 for row in invalid_rows[:10]]
            raise ValueError(
                f"{path} contains invalid numeric values in '{column}' "
                f"on CSV rows: {csv_rows}"
            )

    if data["date"].duplicated().any():
        duplicate_dates = (
            data.loc[data["date"].duplicated(keep=False), "date"]
            .dt.strftime("%Y-%m-%d")
            .unique()
            .tolist()
        )
        raise ValueError(f"{path} contains duplicate trading dates: {duplicate_dates[:10]}")

    invalid_ohlc = (
        (data["high"] < data[["open", "close", "low"]].max(axis=1))
        | (data["low"] > data[["open", "close", "high"]].min(axis=1))
        | (data[["open", "close", "high", "low"]] <= 0).any(axis=1)
        | (data["volume"] < 0)
    )
    if invalid_ohlc.any():
        csv_rows = [row + 2 for row in data.index[invalid_ohlc][:10]]
        raise ValueError(f"{path} contains invalid OHLCV values on CSV rows: {csv_rows}")

    data = data.sort_values("date").set_index("date")
    data.index.name = "date"

    if start_date is not None:
        data = data.loc[data.index >= pd.Timestamp(start_date)]
    if end_date is not None:
        data = data.loc[data.index <= pd.Timestamp(end_date)]
    if data.empty:
        raise ValueError(f"No price rows remain for {path} within the requested date range")

    data.insert(0, "symbol", _symbol_from_path(path))
    return data


def add_returns(price_data: pd.DataFrame) -> pd.DataFrame:
    """Add daily and cumulative close-to-close returns to a price DataFrame."""
    if "close" not in price_data.columns:
        raise ValueError("price_data must contain a 'close' column")
    if price_data.empty:
        raise ValueError("price_data cannot be empty")

    result = price_data.copy()
    result["daily_return"] = result["close"].pct_change(fill_method=None)
    result["cumulative_return"] = result["close"] / result["close"].iloc[0] - 1
    return result


def compare_stocks(
    csv_paths: Iterable[str | Path],
    start_date: str | None = None,
    end_date: str | None = None,
) -> pd.DataFrame:
    """Align multiple symbols by date with close and return columns per symbol."""
    paths = [Path(path) for path in csv_paths]
    if len(paths) < 2:
        raise ValueError("Provide at least two CSV files to compare stocks")

    symbols = [_symbol_from_path(path) for path in paths]
    if len(set(symbols)) != len(symbols):
        raise ValueError("Each input file must represent a different symbol")

    columns: list[pd.DataFrame] = []
    for path, symbol in zip(paths, symbols):
        data = add_returns(load_price_data(path, start_date, end_date))
        data = data[["close", "daily_return", "cumulative_return"]].rename(
            columns={
                "close": f"{symbol}_close",
                "daily_return": f"{symbol}_daily_return",
                "cumulative_return": f"{symbol}_cumulative_return",
            }
        )
        columns.append(data)

    return pd.concat(columns, axis=1).sort_index()


def _symbol_from_path(path: Path) -> str:
    """Extract the ticker from names such as 000001.XSHE.csv."""
    return path.name.split(".", maxsplit=1)[0]

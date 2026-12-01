"""Run a Week 3 moving-average signal and performance-metrics demonstration."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

import pandas as pd

from quantlab.data_loader import load_price_data
from quantlab.indicators import (
    bollinger_bands,
    macd,
    rsi,
    sma_crossover_signals,
)
from quantlab.metrics import (
    max_drawdown_details,
    performance_summary,
    simulate_signals,
)


def _default_data_dir() -> Path:
    project_root = Path(__file__).resolve().parents[3]
    return (
        project_root.parent
        / "课程资料"
        / "DeltaTrader-master"
        / "deltatrader"
        / "data"
        / "price"
    )


def run_demo(
    csv_path: Path,
    output_dir: Path,
    short_period: int = 20,
    long_period: int = 50,
    buy_cost_rate: float = 0.001,
    sell_cost_rate: float = 0.001,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run the indicator and simple long-only performance exercise."""
    if short_period >= long_period:
        raise ValueError("short_period must be less than long_period")

    data = load_price_data(csv_path)
    close = data["close"]
    signals = sma_crossover_signals(close, short_period, long_period)
    simulation = simulate_signals(
        close,
        signals["signal"],
        buy_cost_rate=buy_cost_rate,
        sell_cost_rate=sell_cost_rate,
    )
    indicator_frame = pd.concat(
        [
            signals,
            macd(close),
            bollinger_bands(close),
            rsi(close).rename("rsi_14"),
        ],
        axis=1,
    )
    result = pd.concat(
        [data, indicator_frame, simulation.drop(columns=["close", "signal"])],
        axis=1,
    )

    summary = performance_summary(
        simulation,
        buy_cost_rate=buy_cost_rate,
        sell_cost_rate=sell_cost_rate,
    )
    drawdown = max_drawdown_details(simulation["equity_with_cost"])
    summary.update(
        {
            "symbol": data["symbol"].iloc[0],
            "short_period": short_period,
            "long_period": long_period,
            "buy_cost_rate": buy_cost_rate,
            "sell_cost_rate": sell_cost_rate,
            "drawdown_peak_date": str(drawdown.peak_date.date()),
            "drawdown_trough_date": str(drawdown.trough_date.date()),
            "drawdown_recovery_date": (
                str(drawdown.recovery_date.date())
                if drawdown.recovery_date is not None
                else None
            ),
        }
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    result.to_csv(output_dir / "week3_indicator_backtest.csv", index_label="date")
    pd.DataFrame([summary]).to_csv(output_dir / "week3_metrics.csv", index=False)
    return result, pd.DataFrame([summary])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Demonstrate technical indicators and performance metrics."
    )
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--symbol", default="000001.XSHE")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--short-period", type=int, default=20)
    parser.add_argument("--long-period", type=int, default=50)
    parser.add_argument(
        "--buy-cost-rate",
        type=float,
        default=0.001,
        help="Illustrative one-way buy cost as a fraction; default is 0.1%%.",
    )
    parser.add_argument(
        "--sell-cost-rate",
        type=float,
        default=0.001,
        help="Illustrative one-way sell cost as a fraction; default is 0.1%%.",
    )
    args = parser.parse_args(argv)
    csv_path = args.data_dir / f"{args.symbol}.csv"
    if not csv_path.is_file():
        parser.error(f"Stock data file does not exist: {csv_path}")

    _, summary = run_demo(
        csv_path=csv_path,
        output_dir=args.output_dir,
        short_period=args.short_period,
        long_period=args.long_period,
        buy_cost_rate=args.buy_cost_rate,
        sell_cost_rate=args.sell_cost_rate,
    )
    print(summary.to_string(index=False))
    print(f"\nWeek 3 outputs written to: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

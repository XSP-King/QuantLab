"""Compare buy-and-hold, SMA crossover, and MACD crossover strategies."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

import pandas as pd

from quantlab.backtest import BacktestConfig, BacktestEngine, BacktestResult
from quantlab.data_loader import load_price_data
from quantlab.strategies import (
    buy_and_hold_signals,
    macd_crossover_signals,
    moving_average_signals,
)
from quantlab.strategy_report import build_strategy_report
from quantlab.week4_5_demo import _default_data_dir


def run_strategy_suite(
    bars: pd.DataFrame,
    config: BacktestConfig | None = None,
    short_period: int = 20,
    long_period: int = 50,
    macd_fast_period: int = 12,
    macd_slow_period: int = 26,
    macd_signal_period: int = 9,
) -> dict[str, BacktestResult]:
    """Backtest each baseline strategy with the same account and execution rules."""
    strategies = {
        "buy_and_hold": buy_and_hold_signals(bars["close"]),
        "sma_crossover": moving_average_signals(
            bars["close"],
            short_period=short_period,
            long_period=long_period,
        ),
        "macd_crossover": macd_crossover_signals(
            bars["close"],
            fast_period=macd_fast_period,
            slow_period=macd_slow_period,
            signal_period=macd_signal_period,
        ),
    }
    engine = BacktestEngine(config)
    return {
        name: engine.run(bars, signals)
        for name, signals in strategies.items()
    }


def run_demo(
    csv_path: Path,
    output_dir: Path,
    short_period: int = 20,
    long_period: int = 50,
    macd_fast_period: int = 12,
    macd_slow_period: int = 26,
    macd_signal_period: int = 9,
) -> pd.DataFrame:
    bars = load_price_data(csv_path)
    config = BacktestConfig(
        initial_cash=100_000,
        sizing_mode="position_fraction",
        position_fraction=1.0,
        commission_rate=0.0003,
        minimum_commission=5.0,
        stamp_duty_rate=0.001,
        slippage_rate=0.001,
        price_limit_pct=0.10,
    )
    results = run_strategy_suite(
        bars,
        config=config,
        short_period=short_period,
        long_period=long_period,
        macd_fast_period=macd_fast_period,
        macd_slow_period=macd_slow_period,
        macd_signal_period=macd_signal_period,
    )
    report = build_strategy_report(results)

    output_dir.mkdir(parents=True, exist_ok=True)
    report.to_csv(output_dir / "week6_strategy_comparison.csv")
    for name, result in results.items():
        strategy_dir = output_dir / name
        strategy_dir.mkdir(parents=True, exist_ok=True)
        result.daily.to_csv(strategy_dir / "daily.csv", index_label="date")
        result.orders.to_csv(strategy_dir / "orders.csv", index=False)
        result.trades.to_csv(strategy_dir / "trades.csv", index=False)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare baseline strategies using one backtest configuration."
    )
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--symbol", default="000001.XSHE")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/week6"))
    parser.add_argument("--short-period", type=int, default=20)
    parser.add_argument("--long-period", type=int, default=50)
    parser.add_argument("--macd-fast-period", type=int, default=12)
    parser.add_argument("--macd-slow-period", type=int, default=26)
    parser.add_argument("--macd-signal-period", type=int, default=9)
    args = parser.parse_args(argv)
    csv_path = args.data_dir / f"{args.symbol}.csv"
    if not csv_path.is_file():
        parser.error(f"Stock data file does not exist: {csv_path}")

    report = run_demo(
        csv_path=csv_path,
        output_dir=args.output_dir,
        short_period=args.short_period,
        long_period=args.long_period,
        macd_fast_period=args.macd_fast_period,
        macd_slow_period=args.macd_slow_period,
        macd_signal_period=args.macd_signal_period,
    )
    print(report.to_string(float_format=lambda value: f"{value:.4f}"))
    print(f"\nWeek 6 results written to: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

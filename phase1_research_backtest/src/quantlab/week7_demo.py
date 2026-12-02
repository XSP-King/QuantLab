"""Run Week 7 holdout, parameter-sensitivity, and walk-forward exercises."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence

from quantlab.backtest import BacktestConfig
from quantlab.data_loader import load_price_data
from quantlab.validation import run_week7
from quantlab.week4_5_demo import _default_data_dir


def _parse_periods(value: str) -> tuple[int, ...]:
    try:
        periods = tuple(int(part.strip()) for part in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "periods must be comma-separated positive integers"
        ) from exc
    if not periods or any(period <= 0 for period in periods):
        raise argparse.ArgumentTypeError(
            "periods must be comma-separated positive integers"
        )
    return periods


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Select SMA parameters on training data and evaluate holdout, "
            "cost sensitivity, and walk-forward results."
        )
    )
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--symbol", default="000001.XSHE")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/week7"))
    parser.add_argument("--train-fraction", type=float, default=0.7)
    parser.add_argument("--short-periods", type=_parse_periods, default=(5, 10, 20))
    parser.add_argument("--long-periods", type=_parse_periods, default=(20, 30, 50))
    parser.add_argument("--walk-forward-train-bars", type=int, default=1_260)
    parser.add_argument("--walk-forward-test-bars", type=int, default=252)
    parser.add_argument("--walk-forward-step-bars", type=int, default=252)
    args = parser.parse_args(argv)
    csv_path = args.data_dir / f"{args.symbol}.csv"
    if not csv_path.is_file():
        parser.error(f"Stock data file does not exist: {csv_path}")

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
    try:
        reports = run_week7(
            bars,
            output_dir=args.output_dir,
            config=config,
            train_fraction=args.train_fraction,
            short_periods=args.short_periods,
            long_periods=args.long_periods,
            train_size=args.walk_forward_train_bars,
            test_size=args.walk_forward_test_bars,
            step_size=args.walk_forward_step_bars,
        )
    except ValueError as exc:
        parser.error(str(exc))

    print("Training-only parameter grid (ranked by Sharpe):")
    print(reports["parameter_grid_train"].to_string(index=False))
    print("\nChronological train/holdout report:")
    print(reports["holdout_report"].to_string())
    print("\nSelected-parameter cost sensitivity on holdout:")
    print(reports["cost_sensitivity_test"].to_string(index=False))
    print("\nRolling walk-forward results:")
    print(reports["walk_forward"].to_string(index=False))
    print(f"\nWeek 7 reports written to: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

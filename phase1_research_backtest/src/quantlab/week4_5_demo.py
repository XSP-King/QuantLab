"""Run the Week 4–5 cash-account backtest exercise."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Sequence, cast

from quantlab.backtest import BacktestConfig, BacktestEngine, SizingMode
from quantlab.data_loader import load_price_data
from quantlab.indicators import sma_crossover_signals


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
    sizing_mode: SizingMode = "fixed_shares",
    fixed_shares: int = 100,
    position_fraction: float = 1.0,
    price_limit_pct: float | None = 0.10,
) -> dict[str, float | int | bool | None]:
    bars = load_price_data(csv_path)
    signals = sma_crossover_signals(
        bars["close"],
        short_period=short_period,
        long_period=long_period,
    )["signal"]
    config = BacktestConfig(
        initial_cash=100_000,
        sizing_mode=sizing_mode,
        fixed_shares=fixed_shares,
        position_fraction=position_fraction,
        commission_rate=0.0003,
        minimum_commission=5.0,
        stamp_duty_rate=0.001,
        slippage_rate=0.001,
        price_limit_pct=price_limit_pct,
    )
    result = BacktestEngine(config).run(bars, signals)
    result.save(output_dir)
    return result.summary()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Backtest a moving-average strategy with cash and execution rules."
    )
    parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    parser.add_argument("--symbol", default="000001.XSHE")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    parser.add_argument("--short-period", type=int, default=20)
    parser.add_argument("--long-period", type=int, default=50)
    parser.add_argument(
        "--sizing-mode",
        choices=("fixed_shares", "position_fraction"),
        default="fixed_shares",
    )
    parser.add_argument("--fixed-shares", type=int, default=100)
    parser.add_argument("--position-fraction", type=float, default=1.0)
    parser.add_argument(
        "--price-limit-pct",
        type=float,
        default=0.10,
        help="Approximate daily price-limit fraction; use 0 to disable.",
    )
    args = parser.parse_args(argv)
    csv_path = args.data_dir / f"{args.symbol}.csv"
    if not csv_path.is_file():
        parser.error(f"Stock data file does not exist: {csv_path}")

    summary = run_demo(
        csv_path=csv_path,
        output_dir=args.output_dir,
        short_period=args.short_period,
        long_period=args.long_period,
        sizing_mode=cast(SizingMode, args.sizing_mode),
        fixed_shares=args.fixed_shares,
        position_fraction=args.position_fraction,
        price_limit_pct=args.price_limit_pct or None,
    )
    for key, value in summary.items():
        print(f"{key}: {value}")
    print(f"\nWeek 4–5 outputs written to: {args.output_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

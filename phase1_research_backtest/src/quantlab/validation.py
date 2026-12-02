"""Chronological parameter selection and out-of-sample validation."""

from __future__ import annotations

from dataclasses import replace
import math
from pathlib import Path
from typing import Iterable

import pandas as pd

from quantlab.backtest import BacktestConfig, BacktestEngine, BacktestResult
from quantlab.indicators import signals_to_positions
from quantlab.metrics import (
    annualized_return,
    annualized_volatility,
    max_drawdown,
    sharpe_ratio,
)
from quantlab.strategies import (
    buy_and_hold_signals,
    moving_average_signals,
)


DEFAULT_SHORT_PERIODS = (5, 10, 20)
DEFAULT_LONG_PERIODS = (20, 30, 50)


def evaluate_sma_grid(
    bars: pd.DataFrame,
    config: BacktestConfig | None = None,
    short_periods: Iterable[int] = DEFAULT_SHORT_PERIODS,
    long_periods: Iterable[int] = DEFAULT_LONG_PERIODS,
    periods_per_year: int = 252,
) -> pd.DataFrame:
    """Evaluate every valid SMA pair on the supplied data only."""
    shorts = _positive_periods(short_periods, "short_periods")
    longs = _positive_periods(long_periods, "long_periods")
    candidates = [(short, long) for short in shorts for long in longs if short < long]
    if not candidates:
        raise ValueError("the period grid must contain at least one short < long pair")
    if len(bars) < 3:
        raise ValueError("bars must contain at least three rows")

    engine = BacktestEngine(config)
    rows: list[dict[str, float | int]] = []
    for short_period, long_period in candidates:
        signals = moving_average_signals(
            bars["close"],
            short_period=short_period,
            long_period=long_period,
        )
        result = engine.run(bars, signals)
        summary = result.summary(periods_per_year=periods_per_year)
        rows.append(
            {
                "short_period": short_period,
                "long_period": long_period,
                "total_return": float(summary["total_return"]),
                "annualized_return": float(summary["annualized_return"]),
                "sharpe_ratio": float(summary["sharpe_ratio"]),
                "max_drawdown": float(summary["max_drawdown"]),
                "trade_count": int(summary["trade_count"]),
            }
        )
    return pd.DataFrame(rows).sort_values(
        ["sharpe_ratio", "total_return", "max_drawdown"],
        ascending=[False, False, False],
        na_position="last",
        ignore_index=True,
    )


def select_sma_parameters(
    training_bars: pd.DataFrame,
    config: BacktestConfig | None = None,
    short_periods: Iterable[int] = DEFAULT_SHORT_PERIODS,
    long_periods: Iterable[int] = DEFAULT_LONG_PERIODS,
    periods_per_year: int = 252,
) -> tuple[int, int, pd.DataFrame]:
    """Select the top training Sharpe candidate; never inspects test data."""
    grid = evaluate_sma_grid(
        training_bars,
        config=config,
        short_periods=short_periods,
        long_periods=long_periods,
        periods_per_year=periods_per_year,
    )
    selected = grid.iloc[0]
    return int(selected["short_period"]), int(selected["long_period"]), grid


def _signals_for_fresh_test_period(
    context_bars: pd.DataFrame,
    test_bars: pd.DataFrame,
    short_period: int,
    long_period: int,
) -> pd.Series:
    """Use prior history for indicators but reset account state at test start."""
    context_signals = moving_average_signals(
        context_bars["close"],
        short_period=short_period,
        long_period=long_period,
    )
    target = signals_to_positions(context_signals)
    signals = context_signals.loc[test_bars.index].copy()
    signals.iloc[0] = int(target.loc[test_bars.index[0]])
    return signals


def run_holdout_validation(
    bars: pd.DataFrame,
    config: BacktestConfig | None = None,
    train_fraction: float = 0.7,
    short_periods: Iterable[int] = DEFAULT_SHORT_PERIODS,
    long_periods: Iterable[int] = DEFAULT_LONG_PERIODS,
    periods_per_year: int = 252,
) -> tuple[pd.DataFrame, pd.DataFrame, tuple[int, int], dict[str, BacktestResult]]:
    """Choose parameters on the early training segment and score the later test."""
    if not math.isfinite(train_fraction) or not 0 < train_fraction < 1:
        raise ValueError("train_fraction must be between 0 and 1")
    split = int(len(bars) * train_fraction)
    if split < 3 or len(bars) - split < 3:
        raise ValueError("training and test segments must each contain at least three rows")

    train_bars = bars.iloc[:split]
    test_bars = bars.iloc[split:]
    short_period, long_period, grid = select_sma_parameters(
        train_bars,
        config=config,
        short_periods=short_periods,
        long_periods=long_periods,
        periods_per_year=periods_per_year,
    )

    train_signals = moving_average_signals(
        train_bars["close"],
        short_period=short_period,
        long_period=long_period,
    )
    test_signals = _signals_for_fresh_test_period(
        bars.iloc[: split + len(test_bars)],
        test_bars,
        short_period,
        long_period,
    )
    engine = BacktestEngine(config)
    results = {
        "train_selected_sma": engine.run(train_bars, train_signals),
        "test_selected_sma": engine.run(test_bars, test_signals),
        "test_buy_and_hold": engine.run(
            test_bars,
            buy_and_hold_signals(test_bars["close"]),
        ),
    }
    report_rows: list[dict[str, float | int | str | None]] = []
    for label, result in results.items():
        report_rows.append(
            {
                "period": label,
                "start_date": str(result.daily.index[0].date()),
                "end_date": str(result.daily.index[-1].date()),
                **result.summary(periods_per_year=periods_per_year),
            }
        )
    report = pd.DataFrame(report_rows).set_index("period")
    report["selected_short_period"] = short_period
    report["selected_long_period"] = long_period
    return grid, report, (short_period, long_period), results


def evaluate_cost_sensitivity(
    bars: pd.DataFrame,
    signals: pd.Series,
    config: BacktestConfig,
    cost_multipliers: Sequence[float] = (0.0, 1.0, 2.0, 3.0),
    periods_per_year: int = 252,
) -> pd.DataFrame:
    """Re-run fixed signals under cost scenarios; costs are not re-optimized."""
    if not cost_multipliers:
        raise ValueError("cost_multipliers cannot be empty")
    rows: list[dict[str, float | int]] = []
    for multiplier in cost_multipliers:
        if not math.isfinite(multiplier) or multiplier < 0:
            raise ValueError("cost multipliers must be finite and non-negative")
        commission_rate = config.commission_rate * multiplier
        stamp_duty_rate = config.stamp_duty_rate * multiplier
        slippage_rate = config.slippage_rate * multiplier
        if max(commission_rate, stamp_duty_rate, slippage_rate) >= 1:
            raise ValueError("cost multiplier makes a rate greater than or equal to one")
        stressed_config = replace(
            config,
            commission_rate=commission_rate,
            minimum_commission=config.minimum_commission * multiplier,
            stamp_duty_rate=stamp_duty_rate,
            slippage_rate=slippage_rate,
        )
        result = BacktestEngine(stressed_config).run(bars, signals)
        summary = result.summary(periods_per_year=periods_per_year)
        rows.append(
            {
                "cost_multiplier": multiplier,
                "total_return": float(summary["total_return"]),
                "annualized_return": float(summary["annualized_return"]),
                "max_drawdown": float(summary["max_drawdown"]),
                "sharpe_ratio": float(summary["sharpe_ratio"]),
                "trade_count": int(summary["trade_count"]),
            }
        )
    return pd.DataFrame(rows)


def run_walk_forward_validation(
    bars: pd.DataFrame,
    config: BacktestConfig | None = None,
    train_size: int = 1_260,
    test_size: int = 252,
    step_size: int = 252,
    short_periods: Iterable[int] = DEFAULT_SHORT_PERIODS,
    long_periods: Iterable[int] = DEFAULT_LONG_PERIODS,
    periods_per_year: int = 252,
) -> pd.DataFrame:
    """Use a rolling training window to select parameters for each next test."""
    for name, value in (
        ("train_size", train_size),
        ("test_size", test_size),
        ("step_size", step_size),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")
    if train_size < 3 or test_size < 3:
        raise ValueError("train_size and test_size must each be at least three")
    if step_size < test_size:
        raise ValueError("step_size must be greater than or equal to test_size to avoid overlap")
    short_periods = _positive_periods(short_periods, "short_periods")
    long_periods = _positive_periods(long_periods, "long_periods")

    rows: list[dict[str, float | int | str | None]] = []
    all_test_returns: list[pd.Series] = []
    all_test_trades = []
    fold = 1
    for test_start in range(train_size, len(bars) - test_size + 1, step_size):
        train_start = test_start - train_size
        train_bars = bars.iloc[train_start:test_start]
        test_bars = bars.iloc[test_start : test_start + test_size]
        short_period, long_period, grid = select_sma_parameters(
            train_bars,
            config=config,
            short_periods=short_periods,
            long_periods=long_periods,
            periods_per_year=periods_per_year,
        )
        del grid
        context_bars = bars.iloc[train_start : test_start + test_size]
        test_signals = _signals_for_fresh_test_period(
            context_bars,
            test_bars,
            short_period,
            long_period,
        )
        result = BacktestEngine(config).run(test_bars, test_signals)
        summary = result.summary(periods_per_year=periods_per_year)
        all_test_returns.append(result.daily["daily_return"].iloc[1:])
        all_test_trades.append(result.trades)
        rows.append(
            {
                "fold": fold,
                "train_start": str(train_bars.index[0].date()),
                "train_end": str(train_bars.index[-1].date()),
                "test_start": str(test_bars.index[0].date()),
                "test_end": str(test_bars.index[-1].date()),
                "short_period": short_period,
                "long_period": long_period,
                "test_observations": len(test_bars) - 1,
                "total_return": summary["total_return"],
                "annualized_return": summary["annualized_return"],
                "max_drawdown": summary["max_drawdown"],
                "sharpe_ratio": summary["sharpe_ratio"],
                "trade_count": summary["trade_count"],
                "win_rate": summary["win_rate"],
            }
        )
        fold += 1

    if not rows:
        raise ValueError(
            "not enough rows for one walk-forward fold; reduce window sizes"
        )
    out_of_sample_returns = pd.concat(all_test_returns, ignore_index=True)
    out_of_sample_equity = pd.concat(
        [
            pd.Series([1.0]),
            (1 + out_of_sample_returns).cumprod().reset_index(drop=True),
        ],
        ignore_index=True,
    )
    total_return = float(out_of_sample_equity.iloc[-1] - 1)
    aggregate = {
        "fold": "ALL_OOS",
        "train_start": None,
        "train_end": None,
        "test_start": rows[0]["test_start"],
        "test_end": rows[-1]["test_end"],
        "short_period": None,
        "long_period": None,
        "test_observations": len(out_of_sample_returns),
        "total_return": total_return,
        "annualized_return": annualized_return(
            out_of_sample_equity,
            periods_per_year,
        ),
        "max_drawdown": max_drawdown(out_of_sample_equity),
        "sharpe_ratio": sharpe_ratio(
            out_of_sample_returns,
            periods_per_year=periods_per_year,
        ),
        "trade_count": sum(int(trades.shape[0]) for trades in all_test_trades),
        "win_rate": (
            float(
                pd.concat(all_test_trades, ignore_index=True)["net_return"]
                .gt(0)
                .mean()
            )
            if any(not trades.empty for trades in all_test_trades)
            else None
        ),
    }
    rows.append(aggregate)
    return pd.DataFrame(rows)


def run_week7(
    bars: pd.DataFrame,
    output_dir: str | Path,
    config: BacktestConfig | None = None,
    train_fraction: float = 0.7,
    short_periods: Iterable[int] = DEFAULT_SHORT_PERIODS,
    long_periods: Iterable[int] = DEFAULT_LONG_PERIODS,
    train_size: int = 1_260,
    test_size: int = 252,
    step_size: int = 252,
    periods_per_year: int = 252,
) -> dict[str, pd.DataFrame]:
    """Run holdout, parameter/cost sensitivity, and walk-forward analyses."""
    config = config or BacktestConfig(
        initial_cash=100_000,
        sizing_mode="position_fraction",
        position_fraction=1.0,
        commission_rate=0.0003,
        minimum_commission=5.0,
        stamp_duty_rate=0.001,
        slippage_rate=0.001,
        price_limit_pct=0.10,
    )
    short_periods = _positive_periods(short_periods, "short_periods")
    long_periods = _positive_periods(long_periods, "long_periods")
    grid, holdout_report, selected, results = run_holdout_validation(
        bars,
        config=config,
        train_fraction=train_fraction,
        short_periods=short_periods,
        long_periods=long_periods,
        periods_per_year=periods_per_year,
    )
    split = int(len(bars) * train_fraction)
    test_bars = bars.iloc[split:]
    selected_test_signals = _signals_for_fresh_test_period(
        bars,
        test_bars,
        selected[0],
        selected[1],
    )
    cost_report = evaluate_cost_sensitivity(
        test_bars,
        selected_test_signals,
        config,
        periods_per_year=periods_per_year,
    )
    walk_forward = run_walk_forward_validation(
        bars,
        config=config,
        train_size=train_size,
        test_size=test_size,
        step_size=step_size,
        short_periods=short_periods,
        long_periods=long_periods,
        periods_per_year=periods_per_year,
    )
    report = {
        "parameter_grid_train": grid,
        "holdout_report": holdout_report,
        "cost_sensitivity_test": cost_report,
        "walk_forward": walk_forward,
    }
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    for name, frame in report.items():
        frame.to_csv(output_path / f"week7_{name}.csv")

    for name, result in results.items():
        strategy_path = output_path / name
        strategy_path.mkdir(parents=True, exist_ok=True)
        result.daily.to_csv(strategy_path / "daily.csv", index_label="date")
        result.orders.to_csv(strategy_path / "orders.csv", index=False)
        result.trades.to_csv(strategy_path / "trades.csv", index=False)
    return report


def _positive_periods(values: Iterable[int], name: str) -> tuple[int, ...]:
    periods = tuple(values)
    if not periods:
        raise ValueError(f"{name} cannot be empty")
    for period in periods:
        if not isinstance(period, int) or isinstance(period, bool) or period <= 0:
            raise ValueError(f"{name} must contain positive integers")
    if len(set(periods)) != len(periods):
        raise ValueError(f"{name} cannot contain duplicates")
    return periods

"""Comparable metrics for a set of backtest strategies."""

from __future__ import annotations

import math
from typing import Mapping

import pandas as pd

from quantlab.backtest import BacktestResult


def build_strategy_report(
    results: Mapping[str, BacktestResult],
    benchmark_name: str = "buy_and_hold",
    periods_per_year: int = 252,
    risk_free_rate: float = 0.0,
) -> pd.DataFrame:
    """Build a unified report with a buy-and-hold-relative excess return."""
    if not results:
        raise ValueError("results cannot be empty")
    if benchmark_name not in results:
        raise ValueError(f"benchmark strategy '{benchmark_name}' is missing")

    summaries = {
        name: result.summary(
            periods_per_year=periods_per_year,
            risk_free_rate=risk_free_rate,
        )
        for name, result in results.items()
    }
    benchmark_return = float(summaries[benchmark_name]["total_return"])
    rows: list[dict[str, float | int | str | None]] = []
    for name, result in results.items():
        summary = summaries[name]
        filled = result.orders.loc[result.orders["status"] == "filled"]
        traded_notional = (
            filled["quantity"].astype(float) * filled["fill_price"].astype(float)
        ).sum()
        average_equity = float(result.daily["equity"].mean())
        turnover = float(traded_notional / average_equity)
        rows.append(
            {
                "strategy": name,
                "initial_cash": summary["initial_cash"],
                "final_equity": summary["final_equity"],
                "total_return": summary["total_return"],
                "annualized_return": summary["annualized_return"],
                "excess_return": float(summary["total_return"]) - benchmark_return,
                "max_drawdown": summary["max_drawdown"],
                "sharpe_ratio": summary["sharpe_ratio"],
                "win_rate": summary["win_rate"],
                "trade_count": summary["trade_count"],
                "max_consecutive_losses": _max_consecutive_losses(result.trades),
                "turnover": turnover,
                "turnover_definition": (
                    "filled buy+sell notional / average daily equity"
                ),
                "open_position": summary["open_position"],
            }
        )
    report = pd.DataFrame(rows).set_index("strategy")
    report.index.name = "strategy"
    return report


def _max_consecutive_losses(trades: pd.DataFrame) -> int:
    if "net_pnl" not in trades.columns:
        raise ValueError("trades must contain a 'net_pnl' column")
    longest = 0
    current = 0
    for pnl in trades["net_pnl"]:
        if not math.isfinite(float(pnl)):
            raise ValueError("trade net_pnl values must be finite")
        if pnl < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest

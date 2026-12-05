"""Portfolio research, model validation, and reproducible paper backtesting."""

from quantlab_phase3.backtest import BacktestConfig, BacktestResult, CostModel, OHLCVBar, run_backtest
from quantlab_phase3.factors import build_factor_scores, point_in_time_fundamentals
from quantlab_phase3.optimization import optimize_weights
from quantlab_phase3.portfolio import analyze_portfolio, target_weights

__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "CostModel",
    "OHLCVBar",
    "analyze_portfolio",
    "build_factor_scores",
    "optimize_weights",
    "point_in_time_fundamentals",
    "run_backtest",
    "target_weights",
]

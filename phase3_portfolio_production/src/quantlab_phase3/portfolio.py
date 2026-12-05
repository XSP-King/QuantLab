from __future__ import annotations

from collections.abc import Mapping

import numpy as np
import pandas as pd


def target_weights(
    scores: pd.Series,
    method: str = "equal",
    market_caps: pd.Series | None = None,
    max_weight: float = 1.0,
) -> pd.Series:
    """Build long-only weights from one cross-section without exceeding max_weight."""
    if scores.empty or scores.index.has_duplicates:
        raise ValueError("scores must be a non-empty Series with unique symbols")
    if not 0 < max_weight <= 1:
        raise ValueError("max_weight must be in (0, 1]")
    if len(scores) * max_weight < 1 - 1e-12:
        raise ValueError("max_weight is too small for the number of symbols")
    if method == "equal":
        raw = pd.Series(1.0, index=scores.index)
    elif method == "factor":
        raw = scores.astype(float).clip(lower=0)
        if raw.sum() <= 0:
            raise ValueError("factor weights require at least one positive score")
    elif method == "market_cap":
        if market_caps is None:
            raise ValueError("market_caps are required for market-cap weighting")
        raw = market_caps.reindex(scores.index).astype(float)
        if raw.isna().any() or (raw <= 0).any():
            raise ValueError("market caps must be present and positive for every symbol")
    else:
        raise ValueError("method must be equal, factor, or market_cap")

    weights = raw / raw.sum()
    for _ in range(len(weights) + 1):
        excess = (weights - max_weight).clip(lower=0).sum()
        if excess <= 1e-12:
            break
        weights = weights.clip(upper=max_weight)
        free = weights < max_weight - 1e-12
        if not free.any():
            raise ValueError("weight cap makes a fully invested portfolio infeasible")
        weights.loc[free] += excess * raw.loc[free] / raw.loc[free].sum()
    return weights / weights.sum()


def analyze_portfolio(
    weights: pd.DataFrame,
    asset_returns: pd.DataFrame,
    benchmark_returns: pd.Series | None = None,
    sectors: Mapping[str, str] | None = None,
    periods_per_year: int = 252,
) -> dict[str, object]:
    """Calculate portfolio, benchmark-relative, turnover, and exposure statistics."""
    if periods_per_year <= 0:
        raise ValueError("periods_per_year must be positive")
    if not weights.index.is_unique or not asset_returns.index.is_unique:
        raise ValueError("dates must be unique")
    common_dates = weights.index.intersection(asset_returns.index)
    common_symbols = weights.columns.intersection(asset_returns.columns)
    if len(common_dates) == 0 or len(common_symbols) == 0:
        raise ValueError("weights and asset_returns have no overlapping data")
    aligned_weights = weights.loc[common_dates, common_symbols].astype(float)
    aligned_returns = asset_returns.loc[common_dates, common_symbols].astype(float)
    if aligned_weights.isna().any().any() or aligned_returns.isna().any().any():
        raise ValueError("weights and returns cannot contain missing values")
    if not np.isfinite(aligned_weights.to_numpy()).all() or not np.isfinite(aligned_returns.to_numpy()).all():
        raise ValueError("weights and returns must be finite")
    daily = (aligned_weights * aligned_returns).sum(axis=1)
    if (1 + daily <= 0).any():
        raise ValueError("portfolio return implies zero or negative equity")
    equity = (1 + daily).cumprod()
    drawdown = equity / equity.cummax() - 1
    volatility = float(daily.std(ddof=1) * np.sqrt(periods_per_year)) if len(daily) > 1 else 0.0
    annual_return = float(equity.iloc[-1] ** (periods_per_year / len(daily)) - 1)
    result: dict[str, object] = {
        "periods": int(len(daily)),
        "total_return": float(equity.iloc[-1] - 1),
        "annualized_return": annual_return,
        "annualized_volatility": volatility,
        "sharpe_ratio": float(daily.mean() / daily.std(ddof=1) * np.sqrt(periods_per_year))
        if len(daily) > 1 and daily.std(ddof=1) > 0 else 0.0,
        "max_drawdown": float(drawdown.min()),
        "turnover": float(aligned_weights.diff().abs().sum(axis=1).fillna(aligned_weights.iloc[0].abs().sum()).sum() / 2),
        "concentration_hhi": float((aligned_weights.mean(axis=0) ** 2).sum()),
        "portfolio_returns": daily,
        "equity_curve": equity,
    }
    if benchmark_returns is not None:
        aligned_benchmark = benchmark_returns.reindex(common_dates)
        if aligned_benchmark.isna().any():
            raise ValueError("benchmark_returns are missing portfolio dates")
        active = daily - aligned_benchmark.astype(float)
        result["benchmark_total_return"] = float((1 + aligned_benchmark).prod() - 1)
        result["excess_return"] = float((1 + daily).prod() - (1 + aligned_benchmark).prod())
        result["tracking_error"] = float(active.std(ddof=1) * np.sqrt(periods_per_year)) if len(active) > 1 else 0.0
        result["information_ratio"] = float(active.mean() / active.std(ddof=1) * np.sqrt(periods_per_year)) if len(active) > 1 and active.std(ddof=1) > 0 else 0.0
    if sectors is not None:
        result["sector_exposure"] = {
            sector: float(aligned_weights[[symbol for symbol in common_symbols if sectors.get(symbol) == sector]].mean(axis=1).mean())
            for sector in sorted({sectors.get(symbol, "Unknown") for symbol in common_symbols})
        }
    return result

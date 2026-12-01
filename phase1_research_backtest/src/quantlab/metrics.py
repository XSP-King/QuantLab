"""Performance metrics and a small, close-price signal simulator."""

from __future__ import annotations

from dataclasses import dataclass
import math

import pandas as pd

from quantlab.indicators import signals_to_positions


@dataclass(frozen=True)
class DrawdownDetails:
    """Peak, trough, and optional recovery date of the maximum drawdown."""

    drawdown: float
    peak_date: object
    trough_date: object
    recovery_date: object | None


def _validate_periods_per_year(periods_per_year: int) -> None:
    if (
        not isinstance(periods_per_year, int)
        or isinstance(periods_per_year, bool)
        or periods_per_year <= 0
    ):
        raise ValueError("periods_per_year must be a positive integer")


def _numeric_series(values: pd.Series, name: str) -> pd.Series:
    if not isinstance(values, pd.Series):
        raise TypeError(f"{name} must be a pandas Series")
    if values.empty:
        raise ValueError(f"{name} cannot be empty")
    if not pd.api.types.is_numeric_dtype(values):
        raise TypeError(f"{name} must contain numeric values")
    cleaned = values.dropna().astype(float)
    if cleaned.empty:
        raise ValueError(f"{name} must contain at least one valid value")
    if not cleaned.map(math.isfinite).all():
        raise ValueError(f"{name} must contain only finite values")
    return cleaned


def annualized_return(
    equity: pd.Series,
    periods_per_year: int = 252,
) -> float:
    """Annualize compounded equity growth over observed intervals."""
    _validate_periods_per_year(periods_per_year)
    values = _numeric_series(equity, "equity")
    if len(values) < 2:
        raise ValueError("equity must contain at least two observations")
    if (values <= 0).any():
        raise ValueError("equity values must be positive")

    intervals = len(values) - 1
    return float((values.iloc[-1] / values.iloc[0]) ** (periods_per_year / intervals) - 1)


def annualized_volatility(
    returns: pd.Series,
    periods_per_year: int = 252,
) -> float:
    """Annualize sample standard deviation of periodic returns."""
    _validate_periods_per_year(periods_per_year)
    values = _numeric_series(returns, "returns")
    if len(values) < 2:
        raise ValueError("returns must contain at least two valid observations")
    return float(values.std(ddof=1) * math.sqrt(periods_per_year))


def sharpe_ratio(
    returns: pd.Series,
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
) -> float:
    """Calculate an annualized Sharpe ratio from periodic simple returns.

    Returns NaN when the excess returns have zero variance, where the ratio is
    mathematically undefined.
    """
    _validate_periods_per_year(periods_per_year)
    if not math.isfinite(risk_free_rate) or risk_free_rate <= -1:
        raise ValueError("risk_free_rate must be finite and greater than -1")
    values = _numeric_series(returns, "returns")
    if len(values) < 2:
        raise ValueError("returns must contain at least two valid observations")

    periodic_risk_free_rate = (1 + risk_free_rate) ** (1 / periods_per_year) - 1
    excess_returns = values - periodic_risk_free_rate
    deviation = excess_returns.std(ddof=1)
    if deviation == 0:
        return math.nan
    return float(excess_returns.mean() / deviation * math.sqrt(periods_per_year))


def max_drawdown_details(equity: pd.Series) -> DrawdownDetails:
    """Find the largest peak-to-trough loss and its peak/trough/recovery dates."""
    values = _numeric_series(equity, "equity")
    if (values <= 0).any():
        raise ValueError("equity values must be positive")

    running_peak = values.cummax()
    drawdowns = values / running_peak - 1
    trough_position = int(drawdowns.argmin())
    peak_value = running_peak.iloc[trough_position]
    prior_values = values.iloc[: trough_position + 1]
    peak_position = int((prior_values == peak_value).to_numpy().nonzero()[0][-1])
    recovery_positions = (
        values.iloc[trough_position + 1 :][
            values.iloc[trough_position + 1 :] >= peak_value
        ].index
    )
    recovery_date = recovery_positions[0] if len(recovery_positions) else None

    return DrawdownDetails(
        drawdown=float(drawdowns.iloc[trough_position]),
        peak_date=values.index[peak_position],
        trough_date=values.index[trough_position],
        recovery_date=recovery_date,
    )


def max_drawdown(equity: pd.Series) -> float:
    """Return maximum drawdown as a negative fraction (for example, -0.2)."""
    return max_drawdown_details(equity).drawdown


def simulate_signals(
    close: pd.Series,
    signals: pd.Series,
    buy_cost_rate: float = 0.0,
    sell_cost_rate: float = 0.0,
) -> pd.DataFrame:
    """Simulate long-only signal events with next-close execution.

    Signals are assumed to be calculated after a day's close. Orders execute
    at the next available close. The price return ending on that execution
    close is therefore earned by the pre-existing position; the new position
    earns returns only after execution. Costs are charged on the execution row.
    Cost rates are one-way fractions applied to traded notional.
    """
    if not isinstance(close, pd.Series) or not isinstance(signals, pd.Series):
        raise TypeError("close and signals must be pandas Series")
    if close.empty:
        raise ValueError("close cannot be empty")
    if not close.index.equals(signals.index):
        raise ValueError("close and signals must have identical indexes")
    if not close.index.is_monotonic_increasing or close.index.has_duplicates:
        raise ValueError("close index must be sorted and contain no duplicates")
    if close.isna().any() or not pd.api.types.is_numeric_dtype(close):
        raise ValueError("close must contain non-missing numeric values")
    if not close.map(math.isfinite).all() or (close <= 0).any():
        raise ValueError("close values must be finite and positive")
    for name, rate in (
        ("buy_cost_rate", buy_cost_rate),
        ("sell_cost_rate", sell_cost_rate),
    ):
        if not math.isfinite(rate) or not 0 <= rate < 1:
            raise ValueError(f"{name} must be finite and in the range [0, 1)")

    target_position = signals_to_positions(signals)
    executed_position = target_position.shift(1, fill_value=0).astype("int8")
    position_during_return = executed_position.shift(1, fill_value=0).astype("int8")
    asset_return = close.pct_change(fill_method=None).fillna(0.0)

    position_change = executed_position.diff().fillna(executed_position.iloc[0])
    buy_turnover = position_change.clip(lower=0)
    sell_turnover = -position_change.clip(upper=0)
    trading_cost = buy_turnover * buy_cost_rate + sell_turnover * sell_cost_rate
    gross_return = position_during_return * asset_return
    net_return = (1 + gross_return) * (1 - trading_cost) - 1
    equity_without_cost = (1 + gross_return).cumprod()
    equity_with_cost = (1 + net_return).cumprod()

    return pd.DataFrame(
        {
            "close": close,
            "signal": signals.astype("int8"),
            "target_position": target_position,
            "executed_position": executed_position,
            "position_during_return": position_during_return,
            "asset_return": asset_return,
            "gross_strategy_return": gross_return,
            "trading_cost": trading_cost,
            "net_strategy_return": net_return,
            "equity_without_cost": equity_without_cost,
            "equity_with_cost": equity_with_cost,
        },
        index=close.index,
    )


def trade_statistics(
    close: pd.Series,
    executed_position: pd.Series,
    buy_cost_rate: float = 0.0,
    sell_cost_rate: float = 0.0,
) -> dict[str, float | int | None]:
    """Summarize completed long-only trades; an open final trade is excluded."""
    if not isinstance(close, pd.Series) or not isinstance(executed_position, pd.Series):
        raise TypeError("close and executed_position must be pandas Series")
    if close.empty or not close.index.equals(executed_position.index):
        raise ValueError("close and executed_position must have matching non-empty indexes")
    if close.isna().any() or (close <= 0).any() or not close.map(math.isfinite).all():
        raise ValueError("close must contain finite positive values")
    if not executed_position.isin((0, 1)).all():
        raise ValueError("executed_position may only contain 0 and 1")
    for name, rate in (
        ("buy_cost_rate", buy_cost_rate),
        ("sell_cost_rate", sell_cost_rate),
    ):
        if not math.isfinite(rate) or not 0 <= rate < 1:
            raise ValueError(f"{name} must be finite and in the range [0, 1)")

    completed_returns: list[float] = []
    entry_price: float | None = None
    previous_position = 0
    for price, position in zip(close.astype(float), executed_position.astype(int)):
        if previous_position == 0 and position == 1:
            entry_price = price
        elif previous_position == 1 and position == 0 and entry_price is not None:
            gross_return = price / entry_price - 1
            net_return = (1 + gross_return) * (1 - buy_cost_rate) * (
                1 - sell_cost_rate
            ) - 1
            completed_returns.append(net_return)
            entry_price = None
        previous_position = position

    count = len(completed_returns)
    return {
        "trade_count": count,
        "win_rate": (
            sum(value > 0 for value in completed_returns) / count if count else None
        ),
        "average_trade_return": (
            sum(completed_returns) / count if count else None
        ),
        "open_trade": entry_price is not None,
    }


def performance_summary(
    simulation: pd.DataFrame,
    periods_per_year: int = 252,
    risk_free_rate: float = 0.0,
    buy_cost_rate: float = 0.0,
    sell_cost_rate: float = 0.0,
) -> dict[str, float | int | bool | None]:
    """Calculate common portfolio and completed-trade metrics for a simulation."""
    required = {"net_strategy_return", "equity_with_cost", "executed_position", "close"}
    missing = required.difference(simulation.columns)
    if missing:
        raise ValueError(f"simulation is missing columns: {', '.join(sorted(missing))}")

    trades = trade_statistics(
        simulation["close"],
        simulation["executed_position"],
        buy_cost_rate=buy_cost_rate,
        sell_cost_rate=sell_cost_rate,
    )
    return {
        "total_return": float(simulation["equity_with_cost"].iloc[-1] - 1),
        "annualized_return": annualized_return(
            simulation["equity_with_cost"], periods_per_year
        ),
        "annualized_volatility": annualized_volatility(
            simulation["net_strategy_return"], periods_per_year
        ),
        "sharpe_ratio": sharpe_ratio(
            simulation["net_strategy_return"], risk_free_rate, periods_per_year
        ),
        "max_drawdown": max_drawdown(simulation["equity_with_cost"]),
        **trades,
    }

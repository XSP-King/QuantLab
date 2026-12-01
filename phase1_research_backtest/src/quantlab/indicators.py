"""Technical indicators and long-only trading signal helpers."""

from __future__ import annotations

import math

import pandas as pd


def _validate_period(period: int, name: str = "period") -> None:
    if not isinstance(period, int) or isinstance(period, bool) or period <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _validate_price_series(prices: pd.Series, name: str = "prices") -> None:
    if not isinstance(prices, pd.Series):
        raise TypeError(f"{name} must be a pandas Series")
    if prices.empty:
        raise ValueError(f"{name} cannot be empty")
    if not prices.index.is_monotonic_increasing:
        raise ValueError(f"{name} index must be sorted in ascending order")
    if prices.index.has_duplicates:
        raise ValueError(f"{name} index must not contain duplicates")
    if prices.isna().any():
        raise ValueError(f"{name} cannot contain missing values")
    if not pd.api.types.is_numeric_dtype(prices):
        raise TypeError(f"{name} must contain numeric values")
    if not prices.map(math.isfinite).all():
        raise ValueError(f"{name} must contain only finite values")
    if (prices <= 0).any():
        raise ValueError(f"{name} must contain positive prices")


def sma(prices: pd.Series, period: int) -> pd.Series:
    """Calculate a simple moving average; warm-up values remain NaN."""
    _validate_price_series(prices)
    _validate_period(period)
    return prices.rolling(window=period, min_periods=period).mean().rename(
        f"sma_{period}"
    )


def ema(prices: pd.Series, period: int) -> pd.Series:
    """Calculate an exponentially weighted average with a full warm-up window."""
    _validate_price_series(prices)
    _validate_period(period)
    return prices.ewm(span=period, adjust=False, min_periods=period).mean().rename(
        f"ema_{period}"
    )


def macd(
    prices: pd.Series,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> pd.DataFrame:
    """Return MACD, signal, and histogram series."""
    _validate_price_series(prices)
    _validate_period(fast_period, "fast_period")
    _validate_period(slow_period, "slow_period")
    _validate_period(signal_period, "signal_period")
    if fast_period >= slow_period:
        raise ValueError("fast_period must be less than slow_period")

    macd_line = ema(prices, fast_period) - ema(prices, slow_period)
    macd_signal_line = macd_line.ewm(
        span=signal_period, adjust=False, min_periods=signal_period
    ).mean()
    return pd.DataFrame(
        {
            "macd": macd_line,
            "macd_signal": macd_signal_line,
            "histogram": macd_line - macd_signal_line,
        },
        index=prices.index,
    )


def bollinger_bands(
    prices: pd.Series,
    period: int = 20,
    standard_deviations: float = 2.0,
) -> pd.DataFrame:
    """Return the rolling mean and bands using the sample standard deviation."""
    _validate_price_series(prices)
    _validate_period(period)
    if not math.isfinite(standard_deviations) or standard_deviations <= 0:
        raise ValueError("standard_deviations must be positive")

    middle = prices.rolling(window=period, min_periods=period).mean()
    deviation = prices.rolling(window=period, min_periods=period).std(ddof=1)
    return pd.DataFrame(
        {
            "middle": middle,
            "upper": middle + standard_deviations * deviation,
            "lower": middle - standard_deviations * deviation,
        },
        index=prices.index,
    )


def rsi(prices: pd.Series, period: int = 14) -> pd.Series:
    """Calculate RSI with Wilder-style exponentially smoothed gains and losses."""
    _validate_price_series(prices)
    _validate_period(period)

    changes = prices.diff()
    gains = changes.clip(lower=0)
    losses = -changes.clip(upper=0)
    average_gain = gains.ewm(
        alpha=1 / period, adjust=False, min_periods=period
    ).mean()
    average_loss = losses.ewm(
        alpha=1 / period, adjust=False, min_periods=period
    ).mean()

    relative_strength = average_gain / average_loss
    result = 100 - 100 / (1 + relative_strength)
    result = result.mask((average_loss == 0) & (average_gain > 0), 100.0)
    result = result.mask((average_loss == 0) & (average_gain == 0), 50.0)
    return result.rename(f"rsi_{period}")


def sma_crossover_signals(
    prices: pd.Series,
    short_period: int,
    long_period: int,
) -> pd.DataFrame:
    """Create event signals: 1 on an upward cross, -1 on a downward cross."""
    if short_period >= long_period:
        raise ValueError("short_period must be less than long_period")

    short_average = sma(prices, short_period)
    long_average = sma(prices, long_period)
    valid = short_average.notna() & long_average.notna()
    above = short_average > long_average
    previous_above = above.shift(1, fill_value=False)
    previous_valid = valid.shift(1, fill_value=False)

    signals = pd.Series(0, index=prices.index, dtype="int8", name="signal")
    signals.loc[valid & previous_valid & above & ~previous_above] = 1
    signals.loc[valid & previous_valid & ~above & previous_above] = -1
    return pd.DataFrame(
        {
            f"sma_{short_period}": short_average,
            f"sma_{long_period}": long_average,
            "signal": signals,
        },
        index=prices.index,
    )


def signals_to_positions(signals: pd.Series) -> pd.Series:
    """Convert entry/exit events into a persistent long-only target position.

    A value of 1 enters or remains long, -1 exits or remains flat, and 0
    leaves the current target unchanged. This represents a target state, not
    an executed position; execution timing is handled by the simulator.
    """
    if not isinstance(signals, pd.Series):
        raise TypeError("signals must be a pandas Series")
    if signals.empty:
        raise ValueError("signals cannot be empty")
    if signals.isna().any():
        raise ValueError("signals cannot contain missing values")
    if not signals.isin((-1, 0, 1)).all():
        raise ValueError("signals may only contain -1, 0, and 1")

    target = signals.astype(float).replace(0, float("nan"))
    target = target.mask(signals == -1, 0).ffill().fillna(0).astype("int8")
    target.name = "target_position"
    return target

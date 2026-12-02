"""Event-signal generators for the Week 6 baseline strategies."""

from __future__ import annotations

import math

import pandas as pd

from quantlab.indicators import macd, sma_crossover_signals


def buy_and_hold_signals(close: pd.Series) -> pd.Series:
    """Enter on the first observation and remain invested for the full sample."""
    if not isinstance(close, pd.Series):
        raise TypeError("close must be a pandas Series")
    if close.empty:
        raise ValueError("close cannot be empty")
    if close.isna().any() or not pd.api.types.is_numeric_dtype(close):
        raise ValueError("close must contain non-missing numeric values")
    if not close.index.is_monotonic_increasing or close.index.has_duplicates:
        raise ValueError("close index must be sorted and contain no duplicates")
    if not close.map(math.isfinite).all() or (close <= 0).any():
        raise ValueError("close values must be finite and positive")

    signals = pd.Series(0, index=close.index, dtype="int8", name="signal")
    signals.iloc[0] = 1
    return signals


def moving_average_signals(
    close: pd.Series,
    short_period: int = 20,
    long_period: int = 50,
) -> pd.Series:
    """Return long-entry and exit events from a short/long SMA crossover."""
    return sma_crossover_signals(
        close,
        short_period=short_period,
        long_period=long_period,
    )["signal"]


def macd_crossover_signals(
    close: pd.Series,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> pd.Series:
    """Enter when MACD crosses above its signal line; exit on a cross below."""
    lines = macd(
        close,
        fast_period=fast_period,
        slow_period=slow_period,
        signal_period=signal_period,
    )
    valid = lines["macd"].notna() & lines["macd_signal"].notna()
    above = lines["macd"] > lines["macd_signal"]
    previous_above = above.shift(1, fill_value=False)
    previous_valid = valid.shift(1, fill_value=False)

    signals = pd.Series(0, index=close.index, dtype="int8", name="signal")
    signals.loc[valid & previous_valid & above & ~previous_above] = 1
    signals.loc[valid & previous_valid & ~above & previous_above] = -1
    return signals

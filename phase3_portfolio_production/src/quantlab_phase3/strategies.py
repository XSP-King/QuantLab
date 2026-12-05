from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from quantlab_phase3.ml import make_model
from quantlab_phase3.portfolio import target_weights


def _close_matrix(history: pd.DataFrame) -> pd.DataFrame:
    if not {"timestamp", "symbol", "close"}.issubset(history.columns):
        raise ValueError("strategy history requires timestamp, symbol, and close")
    return history.pivot(index="timestamp", columns="symbol", values="close").sort_index()


@dataclass(frozen=True)
class MomentumStrategy:
    lookback: int = 20
    top_n: int = 3

    def __call__(self, history: pd.DataFrame) -> dict[str, float]:
        closes = _close_matrix(history)
        if len(closes) <= self.lookback:
            return {}
        scores = closes.iloc[-1] / closes.iloc[-self.lookback - 1] - 1
        selected = scores.nlargest(min(self.top_n, len(scores)))
        return target_weights(selected, "equal").to_dict()


@dataclass(frozen=True)
class MeanReversionStrategy:
    lookback: int = 5
    top_n: int = 3

    def __call__(self, history: pd.DataFrame) -> dict[str, float]:
        closes = _close_matrix(history)
        if len(closes) <= self.lookback:
            return {}
        recent_returns = closes.iloc[-1] / closes.iloc[-self.lookback - 1] - 1
        selected = recent_returns.nsmallest(min(self.top_n, len(recent_returns)))
        return target_weights(-selected, "equal").to_dict()


@dataclass(frozen=True)
class MultiFactorStrategy:
    momentum_window: int = 20
    volatility_window: int = 20
    top_n: int = 3

    def __call__(self, history: pd.DataFrame) -> dict[str, float]:
        closes = _close_matrix(history)
        if len(closes) <= max(self.momentum_window, self.volatility_window):
            return {}
        returns = closes.pct_change()
        momentum = closes.iloc[-1] / closes.iloc[-self.momentum_window - 1] - 1
        volatility = returns.iloc[-self.volatility_window:].std()
        liquidity = pd.Series(1.0, index=closes.columns)
        if "volume" in history:
            latest_volume = history.loc[history["timestamp"] == history["timestamp"].max()].set_index("symbol")["volume"]
            liquidity = latest_volume.reindex(closes.columns).fillna(0).clip(lower=0)
        factor = (
            momentum.rank(pct=True)
            + liquidity.rank(pct=True)
            + (1 - volatility.rank(pct=True))
        ) / 3
        selected = factor.nlargest(min(self.top_n, len(factor)))
        return target_weights(selected, "factor").to_dict()


class ModelRankingStrategy:
    """Out-of-sample ranking model using only labels that ended before the decision."""

    def __init__(self, lookback: int = 60, top_n: int = 3, random_state: int = 17):
        if lookback <= 0 or top_n <= 0:
            raise ValueError("lookback and top_n must be positive")
        self.lookback = lookback
        self.top_n = top_n
        self.random_state = random_state

    @staticmethod
    def _dataset(history: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
        frame = history.sort_values(["symbol", "timestamp"]).copy()
        frame["momentum_5"] = frame.groupby("symbol")["close"].pct_change(5)
        frame["momentum_20"] = frame.groupby("symbol")["close"].pct_change(20)
        frame["volatility_20"] = frame.groupby("symbol")["close"].transform(
            lambda series: series.pct_change().rolling(20, min_periods=20).std()
        )
        frame["forward_return_5"] = frame.groupby("symbol")["close"].shift(-5) / frame["close"] - 1
        features = ["momentum_5", "momentum_20", "volatility_20"]
        dataset = frame.dropna(subset=features)
        return dataset, pd.Series(dataset["forward_return_5"].to_numpy(), index=dataset.index)

    def __call__(self, history: pd.DataFrame) -> dict[str, float]:
        latest_date = pd.to_datetime(history["timestamp"], utc=True).max()
        frame, labels = self._dataset(history)
        # A forward label is usable only when its five future bars are already in the input.
        eligible = frame.groupby("symbol").tail(1).index
        train = frame.drop(index=eligible, errors="ignore")
        usable = labels.reindex(train.index).dropna()
        if len(usable) < max(30, self.lookback):
            return {}
        train = train.loc[usable.index].tail(self.lookback * max(1, train["symbol"].nunique()))
        feature_columns = ["momentum_5", "momentum_20", "volatility_20"]
        model = make_model("random_forest", random_state=self.random_state, n_estimators=100, min_samples_leaf=3)
        model.fit(train[feature_columns], usable.loc[train.index])
        current = frame.loc[frame["timestamp"] == frame["timestamp"].max()]
        if current.empty or pd.to_datetime(current["timestamp"], utc=True).max() != latest_date:
            return {}
        scores = pd.Series(model.predict(current[feature_columns]), index=current["symbol"])
        return target_weights(scores.nlargest(min(self.top_n, len(scores))), "equal").to_dict()

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np
import pandas as pd


class _RidgeFallback:
    """Small deterministic fallback for environments without the optional sklearn extra."""

    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha

    def fit(self, features, labels):
        matrix = np.asarray(features, dtype=float)
        target = np.asarray(labels, dtype=float)
        self.mean_ = matrix.mean(axis=0)
        self.scale_ = matrix.std(axis=0)
        self.scale_[self.scale_ == 0] = 1
        standardized = (matrix - self.mean_) / self.scale_
        self.target_mean_ = float(target.mean())
        centered = target - self.target_mean_
        self.coef_ = np.linalg.solve(
            standardized.T @ standardized + self.alpha * np.eye(standardized.shape[1]),
            standardized.T @ centered,
        )
        return self

    def predict(self, features):
        matrix = np.asarray(features, dtype=float)
        return self.target_mean_ + ((matrix - self.mean_) / self.scale_) @ self.coef_


@dataclass(frozen=True)
class TimeSplit:
    train: np.ndarray
    test: np.ndarray


def walk_forward_splits(
    timestamps: pd.Series,
    n_splits: int = 5,
    test_size: int | None = None,
    label_end: pd.Series | None = None,
    embargo: pd.Timedelta | str = "0D",
) -> Iterator[TimeSplit]:
    """Yield expanding-window splits, purging labels that overlap the test window."""
    dates = pd.to_datetime(timestamps, utc=True, errors="raise").reset_index(drop=True)
    if len(dates) < 3 or n_splits < 1:
        raise ValueError("timestamps and n_splits do not provide enough samples")
    order = np.argsort(dates.to_numpy(), kind="stable")
    dates = dates.iloc[order].reset_index(drop=True)
    ends = pd.to_datetime(label_end, utc=True, errors="raise").reset_index(drop=True) if label_end is not None else dates
    if len(ends) != len(dates):
        raise ValueError("label_end must match timestamps")
    ends = ends.iloc[order].reset_index(drop=True)
    unique_dates = pd.DatetimeIndex(dates.unique())
    size = test_size or max(1, len(unique_dates) // (n_splits + 1))
    first_test = len(unique_dates) - n_splits * size
    if first_test < 1:
        raise ValueError("not enough initial training samples for requested splits")
    embargo_delta = pd.Timedelta(embargo)
    for split_number in range(n_splits):
        start = first_test + split_number * size
        stop = min(start + size, len(unique_dates))
        if start >= len(unique_dates):
            break
        test_dates = unique_dates[start:stop]
        test_start = test_dates[0]
        test = np.flatnonzero(dates.isin(test_dates).to_numpy())
        train = np.flatnonzero((dates < test_start).to_numpy())
        keep = (
            ends.iloc[train].reset_index(drop=True) < test_start - embargo_delta
        ).to_numpy()
        train = train[keep]
        if len(train) == 0:
            raise ValueError("purging removed every training sample")
        yield TimeSplit(order[train], order[test])


def purged_kfold_splits(
    timestamps: pd.Series,
    n_splits: int = 5,
    label_end: pd.Series | None = None,
    embargo: pd.Timedelta | str = "0D",
) -> Iterator[TimeSplit]:
    """Purged chronological K-fold with an embargo after each contiguous test block."""
    dates = pd.to_datetime(timestamps, utc=True, errors="raise").reset_index(drop=True)
    if len(dates) < n_splits or n_splits < 2:
        raise ValueError("n_splits must be at least two and no greater than sample count")
    ends = pd.to_datetime(label_end, utc=True, errors="raise").reset_index(drop=True) if label_end is not None else dates
    if len(ends) != len(dates):
        raise ValueError("label_end must match timestamps")
    order = np.argsort(dates.to_numpy(), kind="stable")
    dates = dates.iloc[order].reset_index(drop=True)
    ends = ends.iloc[order].reset_index(drop=True)
    embargo_delta = pd.Timedelta(embargo)
    unique_dates = pd.DatetimeIndex(dates.unique())
    for test_dates in np.array_split(unique_dates, n_splits):
        if len(test_dates) == 0:
            continue
        test_start, test_end = test_dates[0], test_dates[-1]
        embargo_end = test_end + embargo_delta
        test = np.flatnonzero(dates.isin(test_dates).to_numpy())
        train_candidates = np.flatnonzero(~dates.isin(test_dates).to_numpy())
        prior = (dates.iloc[train_candidates] < test_start).to_numpy()
        prior_is_purged = (
            ends.iloc[train_candidates].reset_index(drop=True) < test_start
        ).to_numpy()
        future_is_embargoed = (
            dates.iloc[train_candidates].reset_index(drop=True) > embargo_end
        ).to_numpy()
        keep = np.where(prior, prior_is_purged, future_is_embargoed)
        train = train_candidates[keep]
        if len(train) == 0:
            continue
        yield TimeSplit(order[train], order[test])


def make_model(kind: str = "random_forest", random_state: int = 17, **parameters):
    """Create sklearn estimators when installed, otherwise a deterministic NumPy ridge fallback."""
    try:
        import sklearn  # noqa: F401
    except ImportError:
        if kind not in {"random_forest", "gradient_boosting"}:
            raise ValueError("kind must be random_forest or gradient_boosting")
        return _RidgeFallback(alpha=float(parameters.get("alpha", 1.0)))
    if kind == "random_forest":
        from sklearn.ensemble import RandomForestRegressor

        defaults = {"n_estimators": 200, "min_samples_leaf": 5, "n_jobs": -1}
        defaults.update(parameters)
        return RandomForestRegressor(random_state=random_state, **defaults)
    if kind == "gradient_boosting":
        from sklearn.ensemble import HistGradientBoostingRegressor

        defaults = {"max_iter": 150, "l2_regularization": 1.0}
        defaults.update(parameters)
        return HistGradientBoostingRegressor(random_state=random_state, **defaults)
    raise ValueError("kind must be random_forest or gradient_boosting")


def population_stability_index(
    reference: np.ndarray,
    current: np.ndarray,
    bins: int = 10,
    epsilon: float = 1e-6,
) -> float:
    """Measure numeric feature drift using reference-quantile bins."""
    reference = np.asarray(reference, dtype=float)
    current = np.asarray(current, dtype=float)
    reference = reference[np.isfinite(reference)]
    current = current[np.isfinite(current)]
    if len(reference) == 0 or len(current) == 0 or bins < 2:
        raise ValueError("PSI needs non-empty finite samples and at least two bins")
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    if len(edges) < 2:
        return 0.0 if np.all(current == reference[0]) else float("inf")
    edges[0], edges[-1] = -np.inf, np.inf
    ref_share = np.histogram(reference, bins=edges)[0] / len(reference)
    cur_share = np.histogram(current, bins=edges)[0] / len(current)
    ref_share = np.clip(ref_share, epsilon, None)
    cur_share = np.clip(cur_share, epsilon, None)
    return float(np.sum((cur_share - ref_share) * np.log(cur_share / ref_share)))

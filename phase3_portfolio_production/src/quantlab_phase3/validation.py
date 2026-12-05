from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from quantlab_phase3.backtest import BacktestConfig, run_backtest

@dataclass(frozen=True)
class ValidationReport:
    folds: tuple[dict[str, Any], ...]
    parameter_sensitivity: Mapping[str, tuple[dict[str, float], ...]]
    cost_sensitivity: tuple[dict[str, float], ...]
    stress_scenarios: tuple[dict[str, float | str], ...]


def walk_forward_evaluate(
    features: pd.DataFrame,
    labels: pd.Series,
    splits,
    estimator_factory: Callable[[], Any],
) -> tuple[dict[str, float], ...]:
    """Fit independently on each chronological fold and report out-of-sample metrics."""
    if not features.index.equals(labels.index):
        raise ValueError("features and labels must have identical indexes")
    results = []
    for number, split in enumerate(splits, start=1):
        model = estimator_factory()
        model.fit(features.iloc[split.train], labels.iloc[split.train])
        predicted = np.asarray(model.predict(features.iloc[split.test]), dtype=float)
        actual = labels.iloc[split.test].to_numpy(dtype=float)
        if not np.isfinite(predicted).all() or not np.isfinite(actual).all():
            raise ValueError("model predictions and labels must be finite")
        correlation = float(np.corrcoef(predicted, actual)[0, 1]) if len(actual) > 1 and np.std(predicted) > 0 and np.std(actual) > 0 else 0.0
        results.append({
            "fold": float(number),
            "train_samples": float(len(split.train)),
            "test_samples": float(len(split.test)),
            "mae": float(np.mean(np.abs(predicted - actual))),
            "rank_correlation": correlation,
        })
    if not results:
        raise ValueError("at least one split is required")
    return tuple(results)


def parameter_sensitivity(
    evaluator: Callable[[Mapping[str, float]], Mapping[str, float]],
    parameters: Mapping[str, tuple[float, ...]],
) -> dict[str, tuple[dict[str, float], ...]]:
    """Perturb one parameter around a baseline to reveal fragile configurations."""
    if not parameters:
        raise ValueError("at least one parameter range is required")
    report = {}
    for name, values in parameters.items():
        if not values or any(not np.isfinite(value) for value in values):
            raise ValueError(f"parameter {name} needs finite test values")
        rows = []
        for value in values:
            metrics = evaluator({name: float(value)})
            rows.append({"value": float(value), **{key: float(item) for key, item in metrics.items()}})
        report[name] = tuple(rows)
    return report


def cost_sensitivity(
    evaluator: Callable[[float], Mapping[str, float]],
    cost_multipliers: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0),
) -> tuple[dict[str, float], ...]:
    if not cost_multipliers or any(not np.isfinite(value) or value < 0 for value in cost_multipliers):
        raise ValueError("cost multipliers must be finite and non-negative")
    return tuple(
        {"cost_multiplier": float(value), **{key: float(item) for key, item in evaluator(value).items()}}
        for value in cost_multipliers
    )


def random_parameter_perturbations(
    evaluator: Callable[[Mapping[str, float]], Mapping[str, float]],
    baseline: Mapping[str, float],
    relative_scale: float = 0.1,
    trials: int = 100,
    seed: int = 17,
) -> tuple[dict[str, float], ...]:
    """Re-run an evaluator with seeded parameter noise to expose fragile results."""
    if not baseline or not np.isfinite(list(baseline.values())).all():
        raise ValueError("baseline parameters must be non-empty and finite")
    if not 0 <= relative_scale <= 1 or trials <= 0:
        raise ValueError("relative_scale must be in [0, 1] and trials positive")
    rng = np.random.default_rng(seed)
    reports = []
    for trial in range(trials):
        parameters = {
            name: float(value * (1 + rng.uniform(-relative_scale, relative_scale)))
            for name, value in baseline.items()
        }
        metrics = evaluator(parameters)
        reports.append({
            "trial": float(trial + 1), **{f"parameter_{name}": value for name, value in parameters.items()},
            **{key: float(item) for key, item in metrics.items()},
        })
    return tuple(reports)


def segmented_backtest(
    bars: pd.DataFrame,
    strategy_factory: Callable[[], Callable],
    config: BacktestConfig | None = None,
    segments: int = 3,
    seed: int = 17,
) -> tuple[dict[str, float | str], ...]:
    """Run isolated consecutive date segments with independent initial capital."""
    if segments < 2:
        raise ValueError("segments must be at least two")
    dates = pd.DatetimeIndex(pd.to_datetime(bars["timestamp"], utc=True).drop_duplicates()).sort_values()
    if len(dates) < segments:
        raise ValueError("not enough sessions for requested segments")
    outputs = []
    for number, date_indices in enumerate(np.array_split(np.arange(len(dates)), segments), start=1):
        start, stop = dates[date_indices[0]], dates[date_indices[-1]]
        segment_bars = bars.loc[
            (pd.to_datetime(bars["timestamp"], utc=True) >= start)
            & (pd.to_datetime(bars["timestamp"], utc=True) <= stop)
        ]
        result = run_backtest(segment_bars, strategy_factory(), config, seed=seed + number)
        outputs.append({"segment": f"{start.date()}..{stop.date()}", **result.metrics})
    return tuple(outputs)


def stress_scenarios(
    returns: pd.DataFrame,
    weights: pd.Series,
    scenarios: Mapping[str, Mapping[str, float]],
) -> tuple[dict[str, float | str], ...]:
    """Apply deterministic asset shocks and report portfolio losses per scenario."""
    if not scenarios:
        raise ValueError("at least one stress scenario is required")
    aligned_weights = weights.reindex(returns.columns).fillna(0.0).astype(float)
    if (aligned_weights < 0).any() or aligned_weights.sum() > 1 + 1e-8:
        raise ValueError("stress weights must be long-only and sum to at most one")
    reports = []
    for name, shocks in scenarios.items():
        shock_vector = pd.Series(shocks, dtype=float).reindex(returns.columns).fillna(0.0)
        if not np.isfinite(shock_vector).all() or (shock_vector < -1).any():
            raise ValueError("scenario returns must be finite and no less than -100%")
        portfolio_return = float(aligned_weights @ shock_vector)
        reports.append({"scenario": name, "portfolio_return": portfolio_return,
                        "loss": max(0.0, -portfolio_return)})
    return tuple(reports)


def build_validation_report(
    folds: tuple[dict[str, Any], ...],
    parameters: Mapping[str, tuple[dict[str, float], ...]],
    costs: tuple[dict[str, float], ...],
    stresses: tuple[dict[str, float | str], ...],
) -> ValidationReport:
    if not folds or not costs or not stresses:
        raise ValueError("report requires fold, cost, and stress results")
    return ValidationReport(folds, parameters, costs, stresses)

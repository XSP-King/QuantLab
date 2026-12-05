from __future__ import annotations

import numpy as np


def shrink_covariance(returns: np.ndarray, shrinkage: float = 0.2) -> np.ndarray:
    """Shrink sample covariance toward its diagonal to reduce estimation noise."""
    observations = np.asarray(returns, dtype=float)
    if observations.ndim != 2 or observations.shape[0] < 2:
        raise ValueError("returns must be a 2D array with at least two observations")
    if not 0 <= shrinkage <= 1:
        raise ValueError("shrinkage must be in [0, 1]")
    sample = np.atleast_2d(np.cov(observations, rowvar=False, ddof=1))
    diagonal = np.diag(np.diag(sample))
    return (1 - shrinkage) * sample + shrinkage * diagonal


def _project_capped_simplex(weights: np.ndarray, cap: float) -> np.ndarray:
    if len(weights) * cap < 1 - 1e-12:
        raise ValueError("max_weight makes a fully invested portfolio infeasible")
    low, high = float(np.min(weights) - cap), float(np.max(weights))
    for _ in range(100):
        midpoint = (low + high) / 2
        projected = np.clip(weights - midpoint, 0, cap)
        if projected.sum() > 1:
            low = midpoint
        else:
            high = midpoint
    projected = np.clip(weights - (low + high) / 2, 0, cap)
    return projected / projected.sum()


def _project_group_bounds(
    weights: np.ndarray,
    max_weight: float,
    group_by: tuple[str, ...] | None,
    group_min: dict[str, float] | None,
    group_max: dict[str, float] | None,
) -> np.ndarray:
    projected = _project_capped_simplex(weights, max_weight)
    if group_by is None:
        if group_min or group_max:
            raise ValueError("group_by is required for group exposure constraints")
        return projected
    if len(group_by) != len(projected):
        raise ValueError("group_by must provide one group for each asset")
    group_min, group_max = group_min or {}, group_max or {}
    groups = sorted(set(group_by))
    if set(group_min) - set(groups) or set(group_max) - set(groups):
        raise ValueError("group exposure constraints contain unknown groups")
    lows = {group: float(group_min.get(group, 0.0)) for group in groups}
    highs = {group: float(group_max.get(group, 1.0)) for group in groups}
    if any(not 0 <= lows[group] <= highs[group] <= 1 for group in groups):
        raise ValueError("group exposure bounds must satisfy 0 <= min <= max <= 1")
    if sum(lows.values()) > 1 + 1e-10 or sum(highs.values()) < 1 - 1e-10:
        raise ValueError("group exposure bounds make a fully invested portfolio infeasible")

    def transfer(indices: np.ndarray, recipient_indices: np.ndarray, amount: float) -> None:
        remaining = amount
        while remaining > 1e-11:
            capacity = max_weight - projected[recipient_indices]
            free = capacity > 1e-12
            if not free.any():
                raise ValueError("group and single-asset constraints are infeasible")
            active = recipient_indices[free]
            capacity = capacity[free]
            basis = np.maximum(projected[active], 1e-6)
            allocation = np.minimum(capacity, remaining * basis / basis.sum())
            if allocation.sum() <= 1e-12:
                allocation = np.minimum(capacity, remaining / len(active))
            projected[active] += allocation
            remaining -= float(allocation.sum())
        projected[indices] *= 0.0

    for _ in range(100):
        before = projected.copy()
        for group in groups:
            indices = np.array([i for i, value in enumerate(group_by) if value == group], dtype=int)
            others = np.array([i for i, value in enumerate(group_by) if value != group], dtype=int)
            exposure = float(projected[indices].sum())
            target = min(highs[group], max(lows[group], exposure))
            difference = exposure - target
            if difference > 1e-10:
                # Move excess out of the constrained group, respecting all single-asset caps.
                moved = difference
                weights_in_group = projected[indices]
                total = float(weights_in_group.sum())
                projected[indices] *= target / total if total else 0
                remaining = moved
                while remaining > 1e-10:
                    capacity = max_weight - projected[others]
                    free = capacity > 1e-12
                    if not free.any():
                        raise ValueError("group and single-asset constraints are infeasible")
                    active = others[free]
                    cap = capacity[free]
                    add = np.minimum(cap, remaining * np.maximum(projected[active], 1e-6) /
                                     np.maximum(np.maximum(projected[active], 1e-6).sum(), 1e-12))
                    if add.sum() <= 1e-12:
                        add = np.minimum(cap, remaining / len(active))
                    projected[active] += add
                    remaining -= float(add.sum())
            elif difference < -1e-10:
                need = -difference
                if len(others) == 0:
                    raise ValueError("group lower bound is infeasible")
                capacity = projected[others]
                available = float(capacity.sum())
                if available < need - 1e-9:
                    raise ValueError("group lower bound is infeasible")
                projected[others] *= max(0.0, (available - need) / available) if available else 0.0
                remaining = need
                while remaining > 1e-10:
                    capacity = max_weight - projected[indices]
                    free = capacity > 1e-12
                    if not free.any():
                        raise ValueError("group and single-asset constraints are infeasible")
                    active = indices[free]
                    cap = capacity[free]
                    add = np.minimum(cap, remaining / len(active))
                    projected[active] += add
                    remaining -= float(add.sum())
        if abs(projected.sum() - 1.0) > 1e-8:
            projected = _project_capped_simplex(projected, max_weight)
        if np.linalg.norm(projected - before) < 1e-10:
            break
    else:
        raise ValueError("group constraints did not converge; they may be infeasible")
    for group in groups:
        exposure = sum(projected[i] for i, value in enumerate(group_by) if value == group)
        if exposure < lows[group] - 1e-7 or exposure > highs[group] + 1e-7:
            raise ValueError("group constraints are infeasible with the requested single-asset cap")
    return projected


def optimize_weights(
    expected_returns: np.ndarray,
    covariance: np.ndarray,
    method: str = "min_variance",
    max_weight: float = 1.0,
    previous_weights: np.ndarray | None = None,
    max_turnover: float | None = None,
    smoothing: float = 0.0,
    iterations: int = 4000,
    group_by: tuple[str, ...] | None = None,
    group_min: dict[str, float] | None = None,
    group_max: dict[str, float] | None = None,
) -> np.ndarray:
    """Optimize long-only fully invested weights with caps and optional turnover limits."""
    mu = np.asarray(expected_returns, dtype=float).reshape(-1)
    cov = np.asarray(covariance, dtype=float)
    n = len(mu)
    if n == 0 or cov.shape != (n, n) or not np.isfinite(mu).all() or not np.isfinite(cov).all():
        raise ValueError("expected_returns and covariance dimensions/values are invalid")
    if not 0 < max_weight <= 1 or iterations <= 0 or not 0 <= smoothing <= 1:
        raise ValueError("invalid max_weight, iterations, or smoothing")
    if (group_min or group_max) and group_by is None:
        raise ValueError("group_by is required for group exposure constraints")
    cov = (cov + cov.T) / 2
    eigen_min = np.linalg.eigvalsh(cov).min()
    if eigen_min < -1e-8:
        cov += np.eye(n) * (-eigen_min + 1e-8)
    if method == "equal":
        weights = np.full(n, 1 / n)
    elif method == "min_variance":
        weights = np.full(n, 1 / n)
        step = 1 / (2 * np.linalg.eigvalsh(cov).max() + 1e-12)
        for _ in range(iterations):
            updated = _project_group_bounds(
                weights - step * (2 * cov @ weights), max_weight, group_by, group_min, group_max
            )
            if np.linalg.norm(updated - weights) < 1e-11:
                weights = updated
                break
            weights = updated
    elif method == "risk_parity":
        weights = np.full(n, 1 / n)
        for _ in range(iterations):
            marginal = cov @ weights
            contributions = weights * marginal
            target = max(float(contributions.sum()), 1e-12) / n
            updated = _project_group_bounds(
                weights * np.sqrt(target / np.maximum(contributions, 1e-12)),
                max_weight, group_by, group_min, group_max,
            )
            if np.linalg.norm(updated - weights) < 1e-10:
                weights = updated
                break
            weights = updated
    elif method == "max_sharpe":
        weights = np.full(n, 1 / n)
        step = 0.02 / (np.linalg.norm(cov, ord=2) + np.linalg.norm(mu) + 1e-12)
        for _ in range(iterations):
            variance = max(float(weights @ cov @ weights), 1e-12)
            excess = float(weights @ mu)
            gradient = mu / np.sqrt(variance) - excess * (cov @ weights) / variance ** 1.5
            updated = _project_group_bounds(weights + step * gradient, max_weight, group_by, group_min, group_max)
            if np.linalg.norm(updated - weights) < 1e-10:
                weights = updated
                break
            weights = updated
    else:
        raise ValueError("method must be equal, min_variance, risk_parity, or max_sharpe")

    if previous_weights is not None:
        previous = np.asarray(previous_weights, dtype=float).reshape(-1)
        if previous.shape != (n,) or not np.isfinite(previous).all():
            raise ValueError("previous_weights must match assets and be finite")
        if smoothing:
            weights = _project_group_bounds(
                (1 - smoothing) * weights + smoothing * previous, max_weight,
                group_by, group_min, group_max,
            )
        if max_turnover is not None:
            if max_turnover < 0:
                raise ValueError("max_turnover must be non-negative")
            turnover = np.abs(weights - previous).sum() / 2
            if turnover > max_turnover:
                weights = _project_group_bounds(
                    previous + (weights - previous) * max_turnover / turnover,
                    max_weight, group_by, group_min, group_max,
                )
    elif max_turnover is not None:
        raise ValueError("previous_weights are required when max_turnover is set")
    return weights

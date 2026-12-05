from __future__ import annotations

import numpy as np
import pandas as pd


def point_in_time_fundamentals(
    fundamentals: pd.DataFrame,
    as_of: str | pd.Timestamp,
    publish_column: str = "published_at",
) -> pd.DataFrame:
    """Select the latest financial record actually public by the decision timestamp."""
    required = {"symbol", publish_column}
    if not required.issubset(fundamentals.columns):
        raise ValueError(f"fundamentals must contain {sorted(required)}")
    frame = fundamentals.copy()
    frame[publish_column] = pd.to_datetime(frame[publish_column], utc=True, errors="raise")
    cutoff = pd.Timestamp(as_of)
    cutoff = cutoff.tz_localize("UTC") if cutoff.tzinfo is None else cutoff.tz_convert("UTC")
    visible = frame.loc[frame[publish_column] <= cutoff]
    return (
        visible.sort_values([publish_column], kind="stable")
        .drop_duplicates("symbol", keep="last")
        .set_index("symbol")
        .sort_index()
    )


def cross_sectional_normalize(
    values: pd.DataFrame,
    sectors: pd.Series | None = None,
    winsor_quantile: float = 0.025,
    neutralize_sector: bool = False,
) -> pd.DataFrame:
    """Winsorize and z-score each date's cross-section, optionally sector neutral."""
    if not 0 <= winsor_quantile < 0.5:
        raise ValueError("winsor_quantile must be in [0, 0.5)")
    output = pd.DataFrame(index=values.index, columns=values.columns, dtype=float)
    for date, row in values.astype(float).iterrows():
        valid = row.dropna()
        if valid.empty:
            continue
        low, high = valid.quantile(winsor_quantile), valid.quantile(1 - winsor_quantile)
        clipped = valid.clip(low, high)
        if neutralize_sector:
            if sectors is None:
                raise ValueError("sectors are required for sector neutralization")
            if sectors.reindex(clipped.index).isna().any():
                raise ValueError("sector labels must be available for every valid factor symbol")
            grouped = clipped.groupby(sectors.reindex(clipped.index)).transform("mean")
            clipped = clipped - grouped
        std = clipped.std(ddof=0)
        normalized = clipped - clipped.mean()
        if std > 0 and np.isfinite(std):
            normalized = normalized / std
        else:
            normalized[:] = 0.0
        output.loc[date, normalized.index] = normalized
    return output


def build_factor_scores(
    factors: dict[str, pd.DataFrame],
    factor_weights: dict[str, float] | None = None,
    sectors: pd.Series | None = None,
    neutralize_sector: bool = False,
    winsor_quantile: float = 0.025,
) -> pd.DataFrame:
    """Combine normalized momentum, value, quality, volatility, and liquidity factors."""
    if not factors:
        raise ValueError("at least one factor is required")
    names = tuple(factors)
    weights = factor_weights or {name: 1.0 for name in names}
    if set(weights) != set(names) or not np.isfinite(list(weights.values())).all():
        raise ValueError("factor_weights must define a finite weight for each factor")
    total = sum(abs(weight) for weight in weights.values())
    if total <= 0:
        raise ValueError("factor weights cannot all be zero")
    normalized = {
        name: cross_sectional_normalize(
            frame, sectors=sectors, winsor_quantile=winsor_quantile,
            neutralize_sector=neutralize_sector,
        ) * weights[name]
        for name, frame in factors.items()
    }
    combined = sum(normalized.values()) / total
    return combined.where(combined.notna().any(axis=1), np.nan)

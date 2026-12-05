from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Callable, Mapping

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class OHLCVBar:
    timestamp: pd.Timestamp
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    halted: bool = False
    delisted: bool = False
    upper_limit: float | None = None
    lower_limit: float | None = None

    def __post_init__(self):
        if not self.symbol.strip() or not all(math.isfinite(x) and x > 0 for x in (self.open, self.high, self.low, self.close)):
            raise ValueError("bar symbol and OHLC prices must be valid")
        if self.high < max(self.open, self.low, self.close) or self.low > min(self.open, self.high, self.close):
            raise ValueError("invalid OHLC relationship")
        if not math.isfinite(self.volume) or self.volume < 0:
            raise ValueError("volume must be finite and non-negative")


@dataclass(frozen=True)
class CostModel:
    commission_bps: float = 2.5
    minimum_commission: float = 5.0
    stamp_duty_bps: float = 5.0
    half_spread_bps: float = 2.0
    impact_coefficient_bps: float = 10.0
    max_impact_bps: float = 100.0

    def __post_init__(self):
        if any(not math.isfinite(value) or value < 0 for value in (
            self.commission_bps, self.minimum_commission, self.stamp_duty_bps,
            self.half_spread_bps, self.impact_coefficient_bps, self.max_impact_bps,
        )):
            raise ValueError("cost assumptions must be finite and non-negative")


@dataclass(frozen=True)
class BacktestConfig:
    initial_cash: float = 1_000_000.0
    lot_size: int = 100
    max_participation: float = 0.1
    max_pending_sessions: int = 3
    decision_delay_sessions: int = 1
    annualization_periods: int = 252
    cost_model: CostModel = field(default_factory=CostModel)

    def __post_init__(self):
        if self.initial_cash <= 0 or self.lot_size <= 0 or self.max_pending_sessions <= 0:
            raise ValueError("initial_cash, lot_size, and max_pending_sessions must be positive")
        if not 0 < self.max_participation <= 1 or self.decision_delay_sessions < 1:
            raise ValueError("invalid participation or decision delay")


@dataclass
class _Order:
    symbol: str
    side: str
    remaining: int
    created_index: int
    execute_index: int
    limit_price: float | None = None
    reserved_cash: float = 0.0


@dataclass(frozen=True)
class BacktestResult:
    equity_curve: pd.Series
    trades: pd.DataFrame
    order_log: pd.DataFrame
    final_cash: float
    final_positions: Mapping[str, int]
    final_reserved_cash: float
    metrics: Mapping[str, float]
    reproducibility: Mapping[str, object]


def _validate_bars(bars: pd.DataFrame) -> pd.DataFrame:
    required = {"timestamp", "symbol", "open", "high", "low", "close", "volume"}
    if not required.issubset(bars.columns):
        raise ValueError(f"bars must contain {sorted(required)}")
    frame = bars.copy()
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="raise")
    if frame.duplicated(["timestamp", "symbol"]).any():
        raise ValueError("bars contain duplicate timestamp/symbol rows")
    if frame.empty:
        raise ValueError("bars cannot be empty")
    if frame["symbol"].isna().any() or (frame["symbol"].astype(str).str.strip() == "").any():
        raise ValueError("bar symbols must be non-empty")
    for column in ("halted", "delisted"):
        if column not in frame:
            frame[column] = False
        else:
            def parse_flag(value):
                if pd.isna(value):
                    return False
                if isinstance(value, str):
                    normalized = value.strip().lower()
                    if normalized in {"true", "1", "yes"}:
                        return True
                    if normalized in {"false", "0", "no", ""}:
                        return False
                    raise ValueError(f"{column} values must be boolean")
                if value not in (True, False, 0, 1):
                    raise ValueError(f"{column} values must be boolean")
                return bool(value)
            frame[column] = frame[column].map(parse_flag)
    for column in ("upper_limit", "lower_limit"):
        if column not in frame:
            frame[column] = np.nan
        else:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
            if (frame[column].dropna() <= 0).any():
                raise ValueError(f"{column} values must be positive when supplied")
    for column in ("open", "high", "low", "close", "volume"):
        frame[column] = pd.to_numeric(frame[column], errors="raise")
    values = frame[["open", "high", "low", "close", "volume"]].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (frame[["open", "high", "low", "close"]] <= 0).any().any() or (frame["volume"] < 0).any():
        raise ValueError("OHLC prices must be positive and all prices/volume finite")
    invalid_ohlc = (
        (frame["high"] < frame[["open", "low", "close"]].max(axis=1))
        | (frame["low"] > frame[["open", "high", "close"]].min(axis=1))
    )
    if invalid_ohlc.any():
        raise ValueError("bars contain invalid OHLC relationships")
    return frame.sort_values(["timestamp", "symbol"], kind="stable").reset_index(drop=True)


def run_backtest(
    bars: pd.DataFrame,
    strategy: Callable[[pd.DataFrame], Mapping[str, float]],
    config: BacktestConfig | None = None,
    benchmark_returns: pd.Series | None = None,
    corporate_actions: pd.DataFrame | None = None,
    seed: int = 17,
) -> BacktestResult:
    """Run close-to-next-open backtesting with costs, limits, halts and partial fills."""
    config = config or BacktestConfig()
    frame = _validate_bars(bars)
    if corporate_actions is not None:
        required_actions = {"timestamp", "symbol", "split_ratio", "cash_dividend"}
        if not required_actions.issubset(corporate_actions.columns):
            raise ValueError(f"corporate_actions must contain {sorted(required_actions)}")
        actions = corporate_actions.copy()
        actions["timestamp"] = pd.to_datetime(actions["timestamp"], utc=True, errors="raise")
        if actions.duplicated(["timestamp", "symbol"]).any():
            raise ValueError("corporate_actions contain duplicate timestamp/symbol rows")
    else:
        actions = pd.DataFrame(columns=["timestamp", "symbol", "split_ratio", "cash_dividend"])
    rng = np.random.default_rng(seed)
    del rng  # Seed is part of the reproducibility contract for future stochastic extensions.
    dates = sorted(frame["timestamp"].unique())
    by_day = {date: group.set_index("symbol") for date, group in frame.groupby("timestamp", sort=True)}
    action_lookup = {(row.timestamp, row.symbol): row for row in actions.itertuples(index=False)}
    cash, positions, last_prices = config.initial_cash, {}, {}
    pending: list[_Order] = []
    trades, order_log, equity_rows = [], [], []

    for day_index, timestamp in enumerate(dates):
        today = by_day[timestamp]
        for symbol in list(positions):
            action = action_lookup.get((timestamp, symbol))
            if action is not None:
                ratio = float(action.split_ratio)
                dividend = float(action.cash_dividend)
                if ratio <= 0 or dividend < 0:
                    raise ValueError("corporate-action split_ratio must be positive and dividend non-negative")
                positions[symbol] = int(round(positions[symbol] * ratio))
                cash += positions[symbol] * dividend

        remaining_orders: list[_Order] = []
        for order in pending:
            if day_index < order.execute_index:
                remaining_orders.append(order)
                continue
            row = today.loc[order.symbol] if order.symbol in today.index else None
            reason = None
            if row is None:
                reason = "missing_bar"
            elif bool(row.get("delisted", False)):
                if order.symbol in positions:
                    positions.pop(order.symbol)
                reason = "delisted_writeoff"
            elif bool(row.get("halted", False)) or float(row.volume) <= 0:
                reason = "halted_or_no_volume"
            elif order.side == "buy" and row.get("upper_limit") is not None and pd.notna(row.get("upper_limit")) and row.open >= row.upper_limit:
                reason = "locked_at_upper_limit"
            elif order.side == "sell" and row.get("lower_limit") is not None and pd.notna(row.get("lower_limit")) and row.open <= row.lower_limit:
                reason = "locked_at_lower_limit"

            if reason:
                order_log.append({"timestamp": timestamp, "symbol": order.symbol, "side": order.side,
                                  "remaining": order.remaining, "status": reason})
            else:
                base_price = float(row.open)
                if order.limit_price is not None and (
                    (order.side == "buy" and base_price > order.limit_price)
                    or (order.side == "sell" and base_price < order.limit_price)
                ):
                    reason = "limit_not_marketable"
                    order_log.append({"timestamp": timestamp, "symbol": order.symbol, "side": order.side,
                                      "remaining": order.remaining, "status": reason})
                    remaining_orders.append(order)
                    continue
                volume_cap = int(float(row.volume) * config.max_participation)
                quantity = min(order.remaining, volume_cap)
                if order.side == "sell":
                    quantity = min(quantity, positions.get(order.symbol, 0))
                quantity = quantity // config.lot_size * config.lot_size
                if quantity > 0:
                    participation = quantity / max(float(row.volume), 1.0)
                    impact = min(config.cost_model.max_impact_bps,
                                 config.cost_model.impact_coefficient_bps * math.sqrt(participation))
                    cost_bps = config.cost_model.half_spread_bps + impact
                    price = base_price * (1 + cost_bps / 10_000 * (1 if order.side == "buy" else -1))
                    if order.limit_price is not None:
                        price = min(price, order.limit_price) if order.side == "buy" else max(price, order.limit_price)
                    notional = quantity * price
                    commission = max(config.cost_model.minimum_commission, notional * config.cost_model.commission_bps / 10_000)
                    stamp = notional * config.cost_model.stamp_duty_bps / 10_000 if order.side == "sell" else 0.0
                    fees = commission + stamp
                    if order.side == "buy":
                        other_reservations = sum(
                            item.reserved_cash for item in pending if item is not order
                        )
                        available = max(0.0, cash - other_reservations)
                        affordable = int(max(0.0, available - config.cost_model.minimum_commission) /
                                         (price * (1 + config.cost_model.commission_bps / 10_000))) // config.lot_size * config.lot_size
                        quantity = min(quantity, affordable)
                        notional = quantity * price
                        commission = max(config.cost_model.minimum_commission, notional * config.cost_model.commission_bps / 10_000) if quantity else 0.0
                        fees = commission
                        if notional + fees > available + 1e-8:
                            raise RuntimeError("paper backtest would spend cash reserved for another order")
                        cash -= notional + fees
                        order.reserved_cash = max(0.0, order.reserved_cash - notional - fees)
                        positions[order.symbol] = positions.get(order.symbol, 0) + quantity
                    else:
                        cash += notional - fees
                        positions[order.symbol] = positions.get(order.symbol, 0) - quantity
                        if positions[order.symbol] == 0:
                            positions.pop(order.symbol)
                    if quantity > 0:
                        trades.append({"timestamp": timestamp, "symbol": order.symbol, "side": order.side,
                                       "quantity": quantity, "price": price, "commission": commission,
                                       "stamp_duty": stamp, "market_impact_bps": impact})
                        order.remaining -= quantity
                if order.remaining > 0 and day_index - order.created_index < config.max_pending_sessions:
                    remaining_orders.append(order)
                else:
                    order_log.append({"timestamp": timestamp, "symbol": order.symbol, "side": order.side,
                                      "remaining": order.remaining,
                                      "reserved_cash_released": order.reserved_cash,
                                      "status": "filled" if order.remaining == 0 else "expired"})
                    order.reserved_cash = 0.0
        pending = remaining_orders

        close_values = {}
        for symbol, row in today.iterrows():
            if bool(row.get("delisted", False)):
                positions.pop(symbol, None)
                continue
            close_values[symbol] = float(row.close)
            last_prices[symbol] = float(row.close)
        for symbol in list(positions):
            if symbol not in close_values and symbol in last_prices:
                close_values[symbol] = last_prices[symbol]
        equity = cash + sum(quantity * close_values.get(symbol, 0.0) for symbol, quantity in positions.items())
        equity_rows.append((pd.Timestamp(timestamp), equity))

        history = frame.loc[frame["timestamp"] <= timestamp]
        targets = strategy(history.copy())
        if not isinstance(targets, Mapping):
            raise TypeError("strategy must return a mapping of symbols to target portfolio weights")
        normalized_targets: dict[str, tuple[float, float | None]] = {}
        for symbol, target in targets.items():
            if isinstance(target, Mapping):
                weight = float(target.get("weight", 0.0))
                limit = target.get("limit_price")
                limit_price = float(limit) if limit is not None else None
            else:
                weight, limit_price = float(target), None
            if not math.isfinite(weight) or weight < 0:
                raise ValueError("strategy target weights must be finite and long-only")
            if limit_price is not None and (not math.isfinite(limit_price) or limit_price <= 0):
                raise ValueError("limit prices must be finite and positive")
            normalized_targets[symbol] = (weight, limit_price)
        if sum(weight for weight, _ in normalized_targets.values()) > 1 + 1e-8:
            raise ValueError("strategy target weights cannot exceed fully invested long-only capital")
        if day_index + config.decision_delay_sessions >= len(dates):
            continue
        for symbol, (weight, limit_price) in normalized_targets.items():
            row = today.loc[symbol] if symbol in today.index else None
            if row is None or bool(row.get("delisted", False)):
                continue
            target_quantity = int(equity * float(weight) / float(row.close)) // config.lot_size * config.lot_size
            delta = target_quantity - positions.get(symbol, 0)
            if delta == 0 or any(item.symbol == symbol for item in pending):
                continue
            side = "buy" if delta > 0 else "sell"
            quantity = abs(delta)
            reserve = 0.0
            if side == "buy":
                available_cash = max(0.0, cash - sum(item.reserved_cash for item in pending))
                reserve_price = float(row.close) * (
                    1 + (config.cost_model.half_spread_bps + config.cost_model.max_impact_bps) / 10_000
                )
                estimated_commission = max(
                    config.cost_model.minimum_commission,
                    quantity * reserve_price * config.cost_model.commission_bps / 10_000,
                )
                reserve_need = quantity * reserve_price + estimated_commission
                if reserve_need > available_cash:
                    quantity = int(max(0.0, available_cash - config.cost_model.minimum_commission) /
                                   (reserve_price * (1 + config.cost_model.commission_bps / 10_000))) // config.lot_size * config.lot_size
                    if quantity <= 0:
                        order_log.append({"timestamp": timestamp, "symbol": symbol, "side": side,
                                          "remaining": abs(delta), "status": "insufficient_available_cash"})
                        continue
                    reserve_need = quantity * reserve_price + max(
                        config.cost_model.minimum_commission,
                        quantity * reserve_price * config.cost_model.commission_bps / 10_000,
                    )
                reserve = reserve_need
            pending.append(_Order(symbol, side, quantity, day_index,
                                  day_index + config.decision_delay_sessions, limit_price, reserve))
    equity_curve = pd.Series(
        [value for _, value in equity_rows],
        index=pd.DatetimeIndex([date for date, _ in equity_rows], name="timestamp"),
        name="equity",
    )
    daily_returns = equity_curve.pct_change().dropna()
    high_watermark = equity_curve.cummax()
    max_drawdown = float((equity_curve / high_watermark - 1).min()) if len(equity_curve) else 0.0
    metrics = {
        "total_return": float(equity_curve.iloc[-1] / equity_curve.iloc[0] - 1),
        "max_drawdown": max_drawdown,
        "annualized_volatility": float(daily_returns.std(ddof=1) * np.sqrt(config.annualization_periods)) if len(daily_returns) > 1 else 0.0,
        "trade_count": float(len(trades)),
        "turnover": float(sum(row["quantity"] * row["price"] for row in trades) / config.initial_cash),
        "ending_equity": float(equity_curve.iloc[-1]),
    }
    if benchmark_returns is not None:
        benchmark = benchmark_returns.reindex(equity_curve.index)
        if benchmark.isna().any():
            raise ValueError("benchmark_returns must cover every backtest session")
        metrics["benchmark_total_return"] = float((1 + benchmark).prod() - 1)
        metrics["excess_return"] = metrics["total_return"] - metrics["benchmark_total_return"]
    return BacktestResult(
        equity_curve=equity_curve,
        trades=pd.DataFrame(trades),
        order_log=pd.DataFrame(order_log),
        final_cash=float(cash),
        final_positions=dict(positions),
        final_reserved_cash=float(sum(order.reserved_cash for order in pending)),
        metrics=metrics,
        reproducibility={"seed": seed, "initial_cash": config.initial_cash,
                         "sessions": len(dates), "strategy": getattr(strategy, "__qualname__", type(strategy).__name__)},
    )

"""A small, long-only daily-bar backtesting engine for Week 4–5."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
from typing import Literal

import pandas as pd

from quantlab.indicators import signals_to_positions
from quantlab.metrics import (
    annualized_return,
    annualized_volatility,
    max_drawdown_details,
    sharpe_ratio,
)


SizingMode = Literal["fixed_shares", "position_fraction"]

ORDER_COLUMNS = (
    "order_id",
    "signal_date",
    "attempt_date",
    "side",
    "quantity",
    "reference_price",
    "fill_price",
    "commission",
    "stamp_duty",
    "status",
    "reason",
)

TRADE_COLUMNS = (
    "entry_date",
    "exit_date",
    "quantity",
    "entry_price",
    "exit_price",
    "entry_cost",
    "exit_cost",
    "net_pnl",
    "net_return",
)


@dataclass(frozen=True)
class BacktestConfig:
    """Capital, sizing, cost, and simplified A-share execution assumptions."""

    initial_cash: float = 100_000.0
    sizing_mode: SizingMode = "fixed_shares"
    fixed_shares: int = 100
    position_fraction: float = 1.0
    lot_size: int = 100
    commission_rate: float = 0.0003
    minimum_commission: float = 5.0
    stamp_duty_rate: float = 0.001
    slippage_rate: float = 0.001
    price_limit_pct: float | None = 0.10

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_cash) or self.initial_cash <= 0:
            raise ValueError("initial_cash must be finite and positive")
        if self.sizing_mode not in ("fixed_shares", "position_fraction"):
            raise ValueError("sizing_mode must be fixed_shares or position_fraction")
        if (
            not isinstance(self.lot_size, int)
            or isinstance(self.lot_size, bool)
            or self.lot_size <= 0
        ):
            raise ValueError("lot_size must be a positive integer")
        if (
            not isinstance(self.fixed_shares, int)
            or isinstance(self.fixed_shares, bool)
            or self.fixed_shares <= 0
            or self.fixed_shares % self.lot_size != 0
        ):
            raise ValueError("fixed_shares must be a positive multiple of lot_size")
        if not math.isfinite(self.position_fraction) or not 0 < self.position_fraction <= 1:
            raise ValueError("position_fraction must be in the range (0, 1]")
        for name, value in (
            ("commission_rate", self.commission_rate),
            ("stamp_duty_rate", self.stamp_duty_rate),
            ("slippage_rate", self.slippage_rate),
        ):
            if not math.isfinite(value) or not 0 <= value < 1:
                raise ValueError(f"{name} must be finite and in the range [0, 1)")
        if not math.isfinite(self.minimum_commission) or self.minimum_commission < 0:
            raise ValueError("minimum_commission must be finite and non-negative")
        if self.price_limit_pct is not None and (
            not math.isfinite(self.price_limit_pct)
            or not 0 < self.price_limit_pct < 1
        ):
            raise ValueError("price_limit_pct must be None or in the range (0, 1)")


@dataclass(frozen=True)
class BacktestResult:
    """Daily account ledger, order attempts, and completed round trips."""

    daily: pd.DataFrame
    orders: pd.DataFrame
    trades: pd.DataFrame
    initial_cash: float

    def summary(
        self,
        periods_per_year: int = 252,
        risk_free_rate: float = 0.0,
    ) -> dict[str, float | int | bool | None]:
        if len(self.daily) < 2:
            raise ValueError("At least two daily bars are required for a summary")

        equity = self.daily["equity"]
        returns = self.daily["daily_return"].iloc[1:]
        drawdown = max_drawdown_details(equity)
        trade_count = len(self.trades)
        return {
            "initial_cash": self.initial_cash,
            "final_equity": float(equity.iloc[-1]),
            "total_return": float(equity.iloc[-1] / self.initial_cash - 1),
            "annualized_return": annualized_return(equity, periods_per_year),
            "annualized_volatility": annualized_volatility(
                returns, periods_per_year
            ),
            "sharpe_ratio": sharpe_ratio(
                returns, risk_free_rate, periods_per_year
            ),
            "max_drawdown": drawdown.drawdown,
            "drawdown_peak_date": str(drawdown.peak_date.date()),
            "drawdown_trough_date": str(drawdown.trough_date.date()),
            "drawdown_recovery_date": (
                str(drawdown.recovery_date.date())
                if drawdown.recovery_date is not None
                else None
            ),
            "trade_count": trade_count,
            "win_rate": (
                float((self.trades["net_return"] > 0).mean())
                if trade_count
                else None
            ),
            "average_trade_return": (
                float(self.trades["net_return"].mean()) if trade_count else None
            ),
            "open_position": bool(self.daily["shares"].iloc[-1] > 0),
        }

    def save(self, output_dir: str | Path) -> None:
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        self.daily.to_csv(output_path / "week4_5_daily.csv", index_label="date")
        self.orders.to_csv(output_path / "week4_5_orders.csv", index=False)
        self.trades.to_csv(output_path / "week4_5_trades.csv", index=False)
        pd.DataFrame([self.summary()]).to_csv(
            output_path / "week4_5_metrics.csv", index=False
        )


class BacktestEngine:
    """Run a single-symbol, long-only backtest on daily OHLCV bars.

    Signals are observed after each close. The resulting market order is
    attempted at the next bar's open. A suspended or locked-limit order stays
    pending and is retried at later opens; a buy rejected for insufficient
    cash is not retried. Price-limit checks are approximate and configurable.
    """

    def __init__(self, config: BacktestConfig | None = None) -> None:
        self.config = config or BacktestConfig()

    def run(self, bars: pd.DataFrame, signals: pd.Series) -> BacktestResult:
        _validate_bars(bars, signals)
        bars = bars.copy()
        for column in ("open", "high", "low", "close", "volume"):
            bars[column] = pd.to_numeric(bars[column], errors="raise")
        targets = signals_to_positions(signals)
        cash = float(self.config.initial_cash)
        shares = 0
        pending: dict[str, object] | None = None
        next_order_id = 1
        order_rows: list[dict[str, object]] = []
        trade_rows: list[dict[str, object]] = []
        daily_rows: list[dict[str, object]] = []
        active_trade: dict[str, object] | None = None

        for index, (date, bar) in enumerate(bars.iterrows()):
            open_price = float(bar["open"])
            close_price = float(bar["close"])

            if pending is not None:
                side = "buy" if int(pending["target"]) == 1 else "sell"
                block_reason = self._execution_block_reason(
                    bars, index, side, bar
                )
                if block_reason is not None:
                    order_rows.append(
                        _order_row(
                            pending,
                            date,
                            side,
                            None,
                            open_price,
                            None,
                            0.0,
                            0.0,
                            "blocked",
                            block_reason,
                        )
                    )
                elif side == "buy":
                    quantity = self._buy_quantity(cash, open_price, close_price, shares)
                    if quantity <= 0:
                        order_rows.append(
                            _order_row(
                                pending,
                                date,
                                side,
                                quantity,
                                open_price,
                                None,
                                0.0,
                                0.0,
                                "rejected",
                                "insufficient_cash_for_one_lot",
                            )
                        )
                        pending = None
                    else:
                        fill_price = open_price * (1 + self.config.slippage_rate)
                        notional = quantity * fill_price
                        commission = self._commission(notional)
                        total_cost = notional + commission
                        if total_cost > cash + 1e-8:
                            order_rows.append(
                                _order_row(
                                    pending,
                                    date,
                                    side,
                                    quantity,
                                    open_price,
                                    None,
                                    0.0,
                                    0.0,
                                    "rejected",
                                    "insufficient_cash",
                                )
                            )
                            pending = None
                        else:
                            cash -= total_cost
                            shares += quantity
                            active_trade = {
                                "entry_date": date,
                                "quantity": quantity,
                                "entry_price": fill_price,
                                "entry_cost": commission,
                                "entry_total": total_cost,
                            }
                            order_rows.append(
                                _order_row(
                                    pending,
                                    date,
                                    side,
                                    quantity,
                                    open_price,
                                    fill_price,
                                    commission,
                                    0.0,
                                    "filled",
                                    None,
                                )
                            )
                            pending = None
                else:
                    quantity = shares
                    if quantity <= 0 or active_trade is None:
                        order_rows.append(
                            _order_row(
                                pending,
                                date,
                                side,
                                0,
                                open_price,
                                None,
                                0.0,
                                0.0,
                                "rejected",
                                "no_position_to_sell",
                            )
                        )
                        pending = None
                    else:
                        fill_price = open_price * (1 - self.config.slippage_rate)
                        notional = quantity * fill_price
                        commission = self._commission(notional)
                        stamp_duty = notional * self.config.stamp_duty_rate
                        proceeds = notional - commission - stamp_duty
                        cash += proceeds
                        shares = 0
                        entry_total = float(active_trade["entry_total"])
                        net_pnl = proceeds - entry_total
                        trade_rows.append(
                            {
                                "entry_date": active_trade["entry_date"],
                                "exit_date": date,
                                "quantity": quantity,
                                "entry_price": active_trade["entry_price"],
                                "exit_price": fill_price,
                                "entry_cost": active_trade["entry_cost"],
                                "exit_cost": commission + stamp_duty,
                                "net_pnl": net_pnl,
                                "net_return": net_pnl / entry_total,
                            }
                        )
                        order_rows.append(
                            _order_row(
                                pending,
                                date,
                                side,
                                quantity,
                                open_price,
                                fill_price,
                                commission,
                                stamp_duty,
                                "filled",
                                None,
                            )
                        )
                        active_trade = None
                        pending = None

            desired_target = int(targets.loc[date])
            actual_target = 1 if shares > 0 else 0
            if desired_target != actual_target:
                if pending is not None and int(pending["target"]) != desired_target:
                    old_side = "buy" if int(pending["target"]) == 1 else "sell"
                    order_rows.append(
                        _order_row(
                            pending,
                            date,
                            old_side,
                            None,
                            None,
                            None,
                            0.0,
                            0.0,
                            "cancelled",
                            "superseded_by_new_signal",
                        )
                    )
                    pending = None
                if pending is None:
                    pending = {
                        "order_id": next_order_id,
                        "signal_date": date,
                        "target": desired_target,
                    }
                    side = "buy" if desired_target == 1 else "sell"
                    order_rows.append(
                        _order_row(
                            pending,
                            date,
                            side,
                            None,
                            None,
                            None,
                            0.0,
                            0.0,
                            "pending",
                            "awaiting_next_open",
                        )
                    )
                    next_order_id += 1
            elif pending is not None:
                side = "buy" if int(pending["target"]) == 1 else "sell"
                order_rows.append(
                    _order_row(
                        pending,
                        date,
                        side,
                        None,
                        None,
                        None,
                        0.0,
                        0.0,
                        "cancelled",
                        "target_already_reached",
                    )
                )
                pending = None

            equity = cash + shares * close_price
            daily_rows.append(
                {
                    "open": open_price,
                    "high": float(bar["high"]),
                    "low": float(bar["low"]),
                    "close": close_price,
                    "volume": float(bar["volume"]),
                    "signal": int(signals.loc[date]),
                    "target_position": int(targets.loc[date]),
                    "cash": cash,
                    "shares": shares,
                    "position_value": shares * close_price,
                    "equity": equity,
                    "pending_target": (
                        int(pending["target"]) if pending is not None else None
                    ),
                }
            )

        daily = pd.DataFrame(daily_rows, index=bars.index)
        daily.index.name = bars.index.name or "date"
        daily.insert(
            daily.columns.get_loc("cash"),
            "daily_return",
            daily["equity"].pct_change(fill_method=None).fillna(0.0),
        )
        return BacktestResult(
            daily=daily,
            orders=pd.DataFrame(order_rows, columns=ORDER_COLUMNS),
            trades=pd.DataFrame(trade_rows, columns=TRADE_COLUMNS),
            initial_cash=self.config.initial_cash,
        )

    def _buy_quantity(
        self,
        cash: float,
        open_price: float,
        close_price: float,
        current_shares: int,
    ) -> int:
        if current_shares:
            return 0
        reference_fill_price = open_price * (1 + self.config.slippage_rate)
        if self.config.sizing_mode == "fixed_shares":
            quantity = self.config.fixed_shares
        else:
            equity_at_open = cash
            budget = equity_at_open * self.config.position_fraction
            quantity = int(budget / reference_fill_price)
            quantity = quantity // self.config.lot_size * self.config.lot_size

        while quantity > 0:
            notional = quantity * reference_fill_price
            total_cost = notional + self._commission(notional)
            if total_cost <= cash + 1e-8:
                break
            quantity -= self.config.lot_size
        return quantity

    def _commission(self, notional: float) -> float:
        if notional <= 0:
            return 0.0
        return max(
            notional * self.config.commission_rate,
            self.config.minimum_commission,
        )

    def _execution_block_reason(
        self,
        bars: pd.DataFrame,
        index: int,
        side: str,
        bar: pd.Series,
    ) -> str | None:
        if float(bar["volume"]) <= 0:
            return "suspended_or_zero_volume"
        limit_pct = self.config.price_limit_pct
        if limit_pct is None or index == 0:
            return None

        previous_close = float(bars["close"].iloc[index - 1])
        limit_price = previous_close * (1 + limit_pct if side == "buy" else 1 - limit_pct)
        ohlc = [float(bar[column]) for column in ("open", "high", "low", "close")]
        tolerance = max(0.01, abs(limit_price) * 1e-6)
        locked = all(abs(price - limit_price) <= tolerance for price in ohlc)
        if locked and side == "buy":
            return "locked_at_limit_up"
        if locked and side == "sell":
            return "locked_at_limit_down"
        return None


def _validate_bars(bars: pd.DataFrame, signals: pd.Series) -> None:
    required = {"open", "high", "low", "close", "volume"}
    if not isinstance(bars, pd.DataFrame):
        raise TypeError("bars must be a pandas DataFrame")
    if bars.empty:
        raise ValueError("bars cannot be empty")
    missing = required.difference(bars.columns)
    if missing:
        raise ValueError(f"bars are missing required columns: {', '.join(sorted(missing))}")
    if not isinstance(signals, pd.Series):
        raise TypeError("signals must be a pandas Series")
    if not isinstance(bars.index, pd.DatetimeIndex):
        raise TypeError("bars must use a DatetimeIndex")
    if not bars.index.equals(signals.index):
        raise ValueError("bars and signals must have identical indexes")
    if not bars.index.is_monotonic_increasing or bars.index.has_duplicates:
        raise ValueError("bars index must be sorted and contain no duplicates")
    numeric_bars = bars.copy()
    for column in required:
        values = pd.to_numeric(bars[column], errors="coerce")
        if values.isna().any() or not values.map(math.isfinite).all():
            raise ValueError(f"bars column '{column}' must contain finite numeric values")
        numeric_bars[column] = values
    if (numeric_bars[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("OHLC prices must be positive")
    if (numeric_bars["volume"] < 0).any():
        raise ValueError("volume cannot be negative")
    invalid_ohlc = (
        (
            numeric_bars["high"]
            < numeric_bars[["open", "close", "low"]].max(axis=1)
        )
        | (
            numeric_bars["low"]
            > numeric_bars[["open", "close", "high"]].min(axis=1)
        )
    )
    if invalid_ohlc.any():
        raise ValueError("bars contain inconsistent OHLC values")
    if signals.isna().any() or not signals.isin((-1, 0, 1)).all():
        raise ValueError("signals may only contain -1, 0, and 1 without missing values")


def _order_row(
    order: dict[str, object],
    attempt_date: object,
    side: str,
    quantity: int | None,
    reference_price: float | None,
    fill_price: float | None,
    commission: float,
    stamp_duty: float,
    status: str,
    reason: str | None,
) -> dict[str, object]:
    return {
        "order_id": order["order_id"],
        "signal_date": order["signal_date"],
        "attempt_date": attempt_date,
        "side": side,
        "quantity": quantity,
        "reference_price": reference_price,
        "fill_price": fill_price,
        "commission": commission,
        "stamp_duty": stamp_duty,
        "status": status,
        "reason": reason,
    }

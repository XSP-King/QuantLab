"""Portfolio-level and circuit-breaker risk controls for the persistent demo."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
from datetime import datetime
from collections import defaultdict
from typing import AbstractSet

from trading_workbench.database import StateStore
from trading_workbench.interfaces import RiskManager as RiskManagerPort
from trading_workbench.models import AccountSnapshot, MarketBar, OrderRequest, OrderSide, RiskDecision


@dataclass(frozen=True)
class RiskControlConfig:
    max_symbol_weight: float = 0.30
    max_portfolio_weight: float = 0.90
    max_order_notional: float = 20_000.0
    max_daily_orders: int = 20
    max_drawdown: float = 0.20
    max_consecutive_losses: int = 5
    limit_move_pct: float = 0.10
    blacklisted_symbols: AbstractSet[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        for name in ("max_symbol_weight", "max_portfolio_weight", "max_drawdown", "limit_move_pct"):
            value = getattr(self, name)
            if not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError(f"{name} must be in the range (0, 1]")
        if self.max_symbol_weight > self.max_portfolio_weight:
            raise ValueError("max_symbol_weight cannot exceed max_portfolio_weight")
        if not math.isfinite(self.max_order_notional) or self.max_order_notional <= 0:
            raise ValueError("max_order_notional must be finite and positive")
        if self.max_daily_orders <= 0 or self.max_consecutive_losses <= 0:
            raise ValueError("daily order and loss limits must be positive")
        if any(not isinstance(symbol, str) or not symbol.strip() for symbol in self.blacklisted_symbols):
            raise ValueError("blacklisted_symbols must contain non-empty strings")
        object.__setattr__(self, "blacklisted_symbols", frozenset(self.blacklisted_symbols))


class RiskControlManager(RiskManagerPort):
    """Reject unsafe orders and persist distinct circuit-breaker explanations."""

    def __init__(self, store: StateStore, config: RiskControlConfig | None = None) -> None:
        self.store = store
        self.config = config or RiskControlConfig()
        self._accepted_today: dict[str, int] = defaultdict(int)

    def evaluate(self, request: OrderRequest, bar: MarketBar,
                 portfolio: AccountSnapshot) -> RiskDecision:
        reason = self._reason(request, bar, portfolio)
        if reason is None:
            day = request.created_at.date().isoformat()
            self._accepted_today[day] = max(
                self._accepted_today[day], self._orders_today(request.created_at)
            ) + 1
            return RiskDecision(True)
        return RiskDecision(False, reason)

    def _reason(self, request: OrderRequest, bar: MarketBar,
                portfolio: AccountSnapshot) -> str | None:
        if request.symbol != bar.symbol:
            return "market_data_symbol_mismatch"
        if request.symbol in self.config.blacklisted_symbols:
            return "symbol_blacklisted"
        if bar.halted or bar.volume <= 0:
            return "symbol_not_tradeable"
        notional = request.quantity * request.reference_price
        if notional > self.config.max_order_notional:
            return "max_order_notional_exceeded"
        if self._at_price_limit(request, bar):
            return "price_limit_blocked"
        if request.side == OrderSide.SELL:
            position = portfolio.positions.get(request.symbol)
            if position is None or request.quantity > position.quantity:
                return "insufficient_position"
        else:
            if notional > portfolio.cash + 1e-8:
                return "insufficient_cash"
            current = portfolio.positions.get(request.symbol)
            symbol_value = (current.market_value if current else 0.0) + notional
            if portfolio.equity <= 0:
                return "non_positive_equity"
            if symbol_value / portfolio.equity > self.config.max_symbol_weight + 1e-12:
                return "max_symbol_weight_exceeded"
            total_value = portfolio.market_value + notional
            if total_value / portfolio.equity > self.config.max_portfolio_weight + 1e-12:
                return "max_portfolio_weight_exceeded"

        day = request.created_at.date().isoformat()
        order_count = max(self._orders_today(request.created_at), self._accepted_today[day])
        if order_count >= self.config.max_daily_orders:
            return "daily_order_limit_exceeded"
        if self._drawdown(portfolio.equity) >= self.config.max_drawdown:
            return "max_drawdown_circuit_breaker"
        if self._loss_streak() >= self.config.max_consecutive_losses:
            return "consecutive_loss_circuit_breaker"
        return None

    def _orders_today(self, now: datetime) -> int:
        day = now.date().isoformat()
        with self.store.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM orders WHERE substr(updated_at,1,10)=?",
                (day,),
            ).fetchone()
        return int(row["n"])

    def _drawdown(self, current_equity: float) -> float:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM account_snapshots ORDER BY id"
            ).fetchall()
        equities = []
        for row in rows:
            payload = json.loads(row["payload"])
            value = payload["cash"] + sum(
                position["quantity"] * position["last_price"]
                for position in payload["positions"].values()
            )
            equities.append(value)
        peak = max([current_equity, *equities]) if equities else current_equity
        return max(0.0, (peak - current_equity) / peak) if peak > 0 else 0.0

    def _loss_streak(self) -> int:
        with self.store.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM account_snapshots ORDER BY id"
            ).fetchall()
        previous_realized = 0.0
        streak = 0
        for row in rows:
            realized = float(json.loads(row["payload"]).get("realized_pnl", 0.0))
            change = realized - previous_realized
            if change < -1e-8:
                streak += 1
            elif change > 1e-8:
                streak = 0
            previous_realized = realized
        return streak

    def _at_price_limit(self, request: OrderRequest, bar: MarketBar) -> bool:
        upper = bar.open * (1.0 + self.config.limit_move_pct)
        lower = bar.open * (1.0 - self.config.limit_move_pct)
        if request.side == OrderSide.BUY:
            return bar.close >= upper and math.isclose(bar.close, bar.high, rel_tol=1e-8)
        return bar.close <= lower and math.isclose(bar.close, bar.low, rel_tol=1e-8)

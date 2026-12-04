"""Pre-trade risk checks for a small long-only cash account."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import AbstractSet

from trading_workbench.interfaces import RiskManager as RiskManagerPort
from trading_workbench.models import (
    AccountSnapshot,
    MarketBar,
    OrderRequest,
    OrderSide,
    RiskDecision,
)


@dataclass(frozen=True)
class BasicRiskConfig:
    max_order_notional: float = 25_000.0
    max_symbol_weight: float = 0.5
    blacklisted_symbols: AbstractSet[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_order_notional) or self.max_order_notional <= 0:
            raise ValueError("max_order_notional must be finite and positive")
        if (
            not math.isfinite(self.max_symbol_weight)
            or not 0 < self.max_symbol_weight <= 1
        ):
            raise ValueError("max_symbol_weight must be in the range (0, 1]")
        if any(not isinstance(symbol, str) or not symbol for symbol in self.blacklisted_symbols):
            raise ValueError("blacklisted_symbols must contain non-empty strings")
        object.__setattr__(
            self,
            "blacklisted_symbols",
            frozenset(self.blacklisted_symbols),
        )


class BasicRiskManager(RiskManagerPort):
    def __init__(self, config: BasicRiskConfig | None = None) -> None:
        self.config = config or BasicRiskConfig()

    def evaluate(
        self,
        request: OrderRequest,
        bar: MarketBar,
        portfolio: AccountSnapshot,
    ) -> RiskDecision:
        if request.symbol != bar.symbol:
            return RiskDecision(False, "market_data_symbol_mismatch")
        if request.symbol in self.config.blacklisted_symbols:
            return RiskDecision(False, "symbol_blacklisted")
        if bar.halted or bar.volume <= 0:
            return RiskDecision(False, "symbol_not_tradeable")
        notional = request.quantity * request.reference_price
        if notional > self.config.max_order_notional:
            return RiskDecision(False, "max_order_notional_exceeded")

        current_position = portfolio.positions.get(request.symbol)
        current_quantity = current_position.quantity if current_position else 0
        if request.side == OrderSide.SELL:
            if request.quantity > current_quantity:
                return RiskDecision(False, "insufficient_position")
            return RiskDecision(True)

        estimated_cost = notional
        if estimated_cost > portfolio.cash + 1e-8:
            return RiskDecision(False, "insufficient_cash")
        projected_market_value = (
            current_position.market_value if current_position else 0.0
        ) + notional
        if portfolio.equity <= 0:
            return RiskDecision(False, "non_positive_equity")
        projected_weight = projected_market_value / portfolio.equity
        if projected_weight > self.config.max_symbol_weight + 1e-12:
            return RiskDecision(False, "max_symbol_weight_exceeded")
        return RiskDecision(True)

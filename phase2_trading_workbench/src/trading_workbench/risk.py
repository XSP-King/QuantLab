'''Pre-trade risk checks for local paper-trading accounts.'''

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import AbstractSet

from trading_workbench.interfaces import RiskManager as RiskManagerPort
from trading_workbench.models import AccountSnapshot, MarketBar, OrderRequest, OrderSide, RiskDecision


@dataclass(frozen=True)
class BasicRiskConfig:
    max_order_notional: float = 25_000.0
    max_symbol_weight: float = 0.5
    blacklisted_symbols: AbstractSet[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not math.isfinite(self.max_order_notional) or self.max_order_notional <= 0:
            raise ValueError('max_order_notional must be finite and positive')
        if not math.isfinite(self.max_symbol_weight) or not 0 < self.max_symbol_weight <= 1:
            raise ValueError('max_symbol_weight must be in the range (0, 1]')
        if any(not isinstance(symbol, str) or not symbol for symbol in self.blacklisted_symbols):
            raise ValueError('blacklisted_symbols must contain non-empty strings')
        object.__setattr__(self, 'blacklisted_symbols', frozenset(self.blacklisted_symbols))


@dataclass(frozen=True)
class EnhancedRiskConfig(BasicRiskConfig):
    max_portfolio_weight: float = 1.0
    max_daily_orders: int = 20
    max_drawdown: float = 0.20
    max_consecutive_losses: int = 5

    def __post_init__(self) -> None:
        super().__post_init__()
        if not math.isfinite(self.max_portfolio_weight) or not 0 < self.max_portfolio_weight <= 1:
            raise ValueError('max_portfolio_weight must be in the range (0, 1]')
        if not isinstance(self.max_daily_orders, int) or isinstance(self.max_daily_orders, bool) or self.max_daily_orders < 1:
            raise ValueError('max_daily_orders must be a positive integer')
        if not math.isfinite(self.max_drawdown) or not 0 < self.max_drawdown <= 1:
            raise ValueError('max_drawdown must be in the range (0, 1]')
        if not isinstance(self.max_consecutive_losses, int) or isinstance(self.max_consecutive_losses, bool) or self.max_consecutive_losses < 1:
            raise ValueError('max_consecutive_losses must be a positive integer')


class BasicRiskManager(RiskManagerPort):
    def __init__(self, config: BasicRiskConfig | None = None) -> None:
        self.config = config or BasicRiskConfig()

    def evaluate(self, request: OrderRequest, bar: MarketBar, portfolio: AccountSnapshot) -> RiskDecision:
        if request.symbol != bar.symbol:
            return RiskDecision(False, 'market_data_symbol_mismatch')
        if request.symbol in self.config.blacklisted_symbols:
            return RiskDecision(False, 'symbol_blacklisted')
        if bar.halted or bar.volume <= 0:
            return RiskDecision(False, 'symbol_not_tradeable')
        notional = request.quantity * request.reference_price
        if notional > self.config.max_order_notional:
            return RiskDecision(False, 'max_order_notional_exceeded')

        current_position = portfolio.positions.get(request.symbol)
        current_quantity = current_position.quantity if current_position else 0
        if request.side == OrderSide.SELL:
            if request.quantity > current_quantity:
                return RiskDecision(False, 'insufficient_position')
            return RiskDecision(True)

        if notional > portfolio.cash + 1e-8:
            return RiskDecision(False, 'insufficient_cash')
        if portfolio.equity <= 0:
            return RiskDecision(False, 'non_positive_equity')
        projected_market_value = (current_position.market_value if current_position else 0.0) + notional
        if projected_market_value / portfolio.equity > self.config.max_symbol_weight + 1e-12:
            return RiskDecision(False, 'max_symbol_weight_exceeded')
        return RiskDecision(True)


class EnhancedRiskManager(BasicRiskManager):
    '''Local paper-trading risk limits with circuit-breaker state.'''

    def __init__(self, config: EnhancedRiskConfig | None = None) -> None:
        super().__init__(config or EnhancedRiskConfig())
        self.config = config or EnhancedRiskConfig()
        self._tripped = False
        self._trip_reason: str | None = None
        self._peak_equity: float | None = None
        self._trading_date: object | None = None
        self._daily_orders = 0
        self._consecutive_losses = 0

    @property
    def tripped(self) -> bool:
        return self._tripped

    @property
    def trip_reason(self) -> str | None:
        return self._trip_reason

    def reset_circuit_breaker(self) -> None:
        self._tripped = False
        self._trip_reason = None

    def record_trade_result(self, realized_pnl: float) -> None:
        if not math.isfinite(realized_pnl):
            raise ValueError('realized_pnl must be finite')
        self._consecutive_losses = self._consecutive_losses + 1 if realized_pnl < 0 else 0
        if self._consecutive_losses >= self.config.max_consecutive_losses:
            self._trip('consecutive_loss_limit_breached')

    def record_fill(self, fill: object) -> None:
        pnl = getattr(fill, 'realized_pnl', None)
        if pnl is not None:
            self.record_trade_result(float(pnl))

    def evaluate(self, request: OrderRequest, bar: MarketBar, portfolio: AccountSnapshot) -> RiskDecision:
        if self._tripped:
            return RiskDecision(False, self._trip_reason or 'risk_circuit_breaker_tripped')
        decision = super().evaluate(request, bar, portfolio)
        if not decision.allowed:
            return decision

        trade_date = bar.timestamp.date()
        if trade_date != self._trading_date:
            self._trading_date = trade_date
            self._daily_orders = 0
        if self._daily_orders >= self.config.max_daily_orders:
            return RiskDecision(False, 'max_daily_orders_exceeded')

        projected_market_value = portfolio.market_value
        if request.side == OrderSide.BUY:
            projected_market_value += request.quantity * request.reference_price
        if portfolio.equity <= 0:
            return RiskDecision(False, 'non_positive_equity')
        if projected_market_value / portfolio.equity > self.config.max_portfolio_weight + 1e-12:
            return RiskDecision(False, 'max_portfolio_weight_exceeded')

        self._peak_equity = max(self._peak_equity or portfolio.equity, portfolio.equity)
        drawdown = (self._peak_equity - portfolio.equity) / self._peak_equity
        if drawdown > self.config.max_drawdown + 1e-12:
            self._trip('max_drawdown_breached')
            return RiskDecision(False, self._trip_reason)

        self._daily_orders += 1
        return RiskDecision(True)

    def _trip(self, reason: str) -> None:
        self._tripped = True
        self._trip_reason = reason


AdvancedRiskConfig = EnhancedRiskConfig
AdvancedRiskManager = EnhancedRiskManager

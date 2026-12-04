"""In-memory cash and position ledger with atomic fill validation."""

from __future__ import annotations

import math
from threading import RLock
from typing import Mapping

from trading_workbench.models import (
    AccountSnapshot,
    Fill,
    OrderSide,
    Position,
)


class Portfolio:
    def __init__(self, initial_cash: float) -> None:
        if not math.isfinite(initial_cash) or initial_cash < 0:
            raise ValueError("initial_cash must be finite and non-negative")
        self._cash = float(initial_cash)
        self._positions: dict[str, Position] = {}
        self._realized_pnl = 0.0
        self._total_fees = 0.0
        self._applied_fills: dict[str, Fill] = {}
        self._lock = RLock()

    @classmethod
    def restore(cls, snapshot: AccountSnapshot) -> "Portfolio":
        portfolio = cls(snapshot.cash)
        portfolio._positions = {
            symbol: Position(
                symbol=position.symbol,
                quantity=position.quantity,
                average_cost=position.average_cost,
                last_price=position.last_price,
            )
            for symbol, position in snapshot.positions.items()
        }
        portfolio._realized_pnl = snapshot.realized_pnl
        portfolio._total_fees = snapshot.total_fees
        return portfolio

    def mark_to_market(self, prices: Mapping[str, float]) -> AccountSnapshot:
        with self._lock:
            for symbol, price in prices.items():
                if not math.isfinite(price) or price <= 0:
                    raise ValueError(f"mark price for {symbol} must be finite and positive")
                position = self._positions.get(symbol)
                if position is not None:
                    self._positions[symbol] = Position(
                        symbol=position.symbol,
                        quantity=position.quantity,
                        average_cost=position.average_cost,
                        last_price=float(price),
                    )
            return self.snapshot()

    def snapshot(self) -> AccountSnapshot:
        with self._lock:
            return AccountSnapshot(
                cash=self._cash,
                positions=self._positions.copy(),
                realized_pnl=self._realized_pnl,
                total_fees=self._total_fees,
            )

    def restore_fill(self, fill: Fill) -> None:
        with self._lock:
            self._applied_fills[fill.fill_id] = fill

    def validate_fill(self, fill: Fill) -> None:
        with self._lock:
            previous = self._applied_fills.get(fill.fill_id)
            if previous is not None:
                if previous != fill:
                    raise ValueError("fill_id was already applied with different data")
                return
            fees = fill.commission + fill.other_fees
            notional = fill.quantity * fill.price
            if fill.side == OrderSide.BUY:
                if notional + fees > self._cash + 1e-8:
                    raise ValueError("fill would make account cash negative")
                return
            position = self._positions.get(fill.symbol)
            if position is None or fill.quantity > position.quantity:
                raise ValueError("sell fill exceeds available position")
            if self._cash + notional - fees < -1e-8:
                raise ValueError("sell fees would make account cash negative")

    def apply_fill(self, fill: Fill) -> AccountSnapshot:
        with self._lock:
            self.validate_fill(fill)
            previous = self._applied_fills.get(fill.fill_id)
            if previous is not None:
                return self.snapshot()

            fees = fill.commission + fill.other_fees
            notional = fill.quantity * fill.price
            position = self._positions.get(fill.symbol)
            if fill.side == OrderSide.BUY:
                self._cash -= notional + fees
                old_quantity = position.quantity if position else 0
                old_cost = position.average_cost * old_quantity if position else 0.0
                new_quantity = old_quantity + fill.quantity
                average_cost = (old_cost + notional + fees) / new_quantity
                self._positions[fill.symbol] = Position(
                    symbol=fill.symbol,
                    quantity=new_quantity,
                    average_cost=average_cost,
                    last_price=fill.price,
                )
            else:
                if position is None:
                    raise ValueError("cannot sell a position that does not exist")
                self._cash += notional - fees
                self._realized_pnl += (
                    notional - fees - position.average_cost * fill.quantity
                )
                remaining = position.quantity - fill.quantity
                if remaining == 0:
                    del self._positions[fill.symbol]
                else:
                    self._positions[fill.symbol] = Position(
                        symbol=fill.symbol,
                        quantity=remaining,
                        average_cost=position.average_cost,
                        last_price=fill.price,
                    )
            if -1e-8 < self._cash < 0:
                self._cash = 0.0
            self._total_fees += fees
            self._applied_fills[fill.fill_id] = fill
            return self.snapshot()

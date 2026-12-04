"""Example decision-only strategy implementations."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Sequence

from trading_workbench.models import AccountSnapshot, MarketBar, TargetPosition


@dataclass(frozen=True)
class FixedTargetStrategy:
    """Return configured absolute share targets without touching account state."""

    targets: Mapping[str, int]

    def __post_init__(self) -> None:
        copied = dict(self.targets)
        if any(not isinstance(symbol, str) or not symbol for symbol in copied):
            raise ValueError("target symbols must be non-empty strings")
        if any(
            not isinstance(quantity, int)
            or isinstance(quantity, bool)
            or quantity < 0
            for quantity in copied.values()
        ):
            raise ValueError("target quantities must be non-negative integers")
        object.__setattr__(self, "targets", MappingProxyType(copied))

    def generate_targets(
        self,
        bars: Mapping[str, MarketBar],
        portfolio: AccountSnapshot,
    ) -> Sequence[TargetPosition]:
        del portfolio
        missing = set(self.targets).difference(bars)
        if missing:
            raise ValueError(
                f"strategy received no bars for: {', '.join(sorted(missing))}"
            )
        return tuple(
            TargetPosition(symbol=symbol, quantity=quantity)
            for symbol, quantity in self.targets.items()
        )

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from threading import RLock
import sqlite3

from apscheduler.schedulers.background import BackgroundScheduler
from typing import Mapping, Sequence

from trading_workbench.application import PersistentWorkbench


@dataclass(frozen=True)
class StrategyRunnerConfig:
    frequency: str = "daily"
    parameters: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        if self.frequency not in {"daily", "monthly"}:
            raise ValueError("frequency must be 'daily' or 'monthly'")


class StrategyRunner:
    """Local-paper strategy lifecycle and duplicate-safe execution runner."""

    def __init__(
        self,
        workbench: PersistentWorkbench,
        strategy_id: str | None = None,
        symbols: Sequence[str] = (),
        config: StrategyRunnerConfig | None = None,
    ) -> None:
        if not strategy_id:
            strategy_id = workbench.strategy_id
        if not strategy_id or not strategy_id.strip():
            raise ValueError("strategy_id must be non-empty")
        symbols = tuple(symbols)
        if any(not isinstance(symbol, str) or not symbol.strip() for symbol in symbols):
            raise ValueError("symbols must be unique non-empty strings")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be unique non-empty strings")
        self.workbench = workbench
        self.strategy_id = strategy_id
        self.symbols = tuple(symbol.strip() for symbol in symbols)
        self.config = config or StrategyRunnerConfig()
        self.status = "stopped"
        self.last_run_at: datetime | None = None
        self.last_signal: dict[str, object] = {}
        self._lock = RLock()
        self.scheduler = BackgroundScheduler(timezone="Asia/Shanghai")
        self.last_processed_period: str | None = None
        self._restore()
        with self.workbench.store.connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS strategy_period_runs (
                    strategy_id TEXT NOT NULL,
                    period TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(strategy_id, period)
                )
            """)

    def _restore(self) -> None:
        state = self.workbench.store.load_runner_state(self.strategy_id)
        if state:
            self.status = state["status"]
            self.symbols = tuple(state["symbols"])
            self.last_signal = dict(state["last_signal"])
            self.config = StrategyRunnerConfig(
                str(state.get("parameters", {}).get("_frequency", self.config.frequency)),
                {key: value for key, value in state.get("parameters", {}).items() if key != "_frequency"},
            )
            persisted = self.workbench.store.load_strategy_state(self.strategy_id)
            if persisted:
                self.last_processed_period = persisted.get("last_processed_date")
            if state["last_run_at"]:
                self.last_run_at = datetime.fromisoformat(state["last_run_at"])

    def start(self) -> dict[str, object]:
        with self._lock:
            if not self.symbols:
                raise ValueError("configure at least one symbol before starting")
            if self.config.frequency == "daily":
                trigger_options = {"hour": 15, "minute": 5}
            else:
                trigger_options = {"day": "last", "hour": 15, "minute": 5}
            if not self.scheduler.running:
                self.scheduler.start()
            self.scheduler.add_job(
                self._scheduled_run, "cron", id=self.strategy_id,
                replace_existing=True, coalesce=True, max_instances=1,
                **trigger_options,
            )
            self.status = "running"
            self._save()
            self.workbench.store.audit("runner_start", f"started strategy {self.strategy_id}", {"frequency": self.config.frequency})
            return self.snapshot()

    def stop(self) -> dict[str, object]:
        with self._lock:
            if self.scheduler.get_job(self.strategy_id) is not None:
                self.scheduler.remove_job(self.strategy_id)
            self.status = "stopped"
            self._save()
            self.workbench.store.audit("runner_stop", f"stopped strategy {self.strategy_id}", {})
            return self.snapshot()

    def pause(self) -> dict[str, object]:
        with self._lock:
            if self.scheduler.get_job(self.strategy_id) is not None:
                self.scheduler.pause_job(self.strategy_id)
            self.status = "paused"
            self._save()
            self.workbench.store.audit("runner_pause", f"paused strategy {self.strategy_id}", {})
            return self.snapshot()

    def resume(self) -> dict[str, object]:
        with self._lock:
            if self.scheduler.get_job(self.strategy_id) is None:
                return self.start()
            self.scheduler.resume_job(self.strategy_id)
            self.status = "running"
            self._save()
            self.workbench.store.audit("runner_resume", f"resumed strategy {self.strategy_id}", {})
            return self.snapshot()

    def _scheduled_run(self):
        if self.status != "running":
            return None
        now = datetime.now()
        period = now.strftime("%Y-%m" if self.config.frequency == "monthly" else "%Y-%m-%d")
        if self.last_processed_period == period:
            return None
        try:
            with self.workbench.store.connect() as connection:
                connection.execute(
                    "INSERT INTO strategy_period_runs(strategy_id,period,status,updated_at) "
                    "VALUES (?,?,?,?)",
                    (self.strategy_id, period, "running", now.isoformat()),
                )
        except sqlite3.IntegrityError:
            return None
        try:
            result = self.run_once()
        except Exception as exc:
            with self.workbench.store.connect() as connection:
                connection.execute(
                    "DELETE FROM strategy_period_runs WHERE strategy_id=? AND period=?",
                    (self.strategy_id, period),
                )
            self.workbench.store.save_strategy_state(
                self.strategy_id, self.status, self.config.parameters or {},
                self.symbols, self.config.frequency, period, self.last_run_at,
                self.last_signal, str(exc),
            )
            raise
        with self.workbench.store.connect() as connection:
            connection.execute(
                "UPDATE strategy_period_runs SET status=?,updated_at=? "
                "WHERE strategy_id=? AND period=?",
                ("complete", now.isoformat(), self.strategy_id, period),
            )
        self.last_processed_period = period
        self._save()
        return result

    def run_once(self) -> object:
        with self._lock:
            if not self.symbols:
                raise RuntimeError("strategy runner has no symbols configured")
            if self.status == "stopped":
                raise RuntimeError("strategy runner is stopped")
            if self.status == "paused":
                raise RuntimeError("strategy runner is paused")
            try:
                result = self.workbench.run_cycle(tuple(self.symbols))
            except Exception as exc:
                self.workbench.store.audit("runner_error", str(exc), {"strategy_id": self.strategy_id})
                raise
            self.last_run_at = datetime.now()
            self.last_signal = {
                "timestamp": getattr(result, "timestamp", self.last_run_at).isoformat(),
                "targets": [
                    {"symbol": symbol, "quantity": quantity}
                    for symbol, quantity in getattr(self.workbench.strategy, "targets", {}).items()
                ],
                "submitted": len(result.submitted_orders),
                "rejected": len(result.rejected_orders),
                "rejections": [
                    {"symbol": item.request.symbol, "reason": item.reason}
                    for item in result.rejected_orders
                ],
            }
            self._save()
            self.workbench.store.audit("runner_decision", "strategy run completed", {
                "strategy_id": self.strategy_id, **self.last_signal,
            })
            if any("circuit_breaker" in item.reason or "drawdown_breached" in item.reason
                   or "loss_limit_breached" in item.reason for item in result.rejected_orders):
                self.stop()
            return result

    def run_now(self) -> object:
        """Manual paper-trading supplement; allowed even when scheduled execution is paused."""
        with self._lock:
            if not self.symbols:
                raise RuntimeError("strategy runner has no symbols configured")
            try:
                result = self.workbench.run_cycle(tuple(self.symbols))
            except Exception as exc:
                self.workbench.store.audit("runner_error", str(exc), {"strategy_id": self.strategy_id})
                raise
            self.last_run_at = datetime.now()
            self.last_signal = {
                "timestamp": getattr(result, "timestamp", self.last_run_at).isoformat(),
                "targets": [
                    {"symbol": symbol, "quantity": quantity}
                    for symbol, quantity in getattr(self.workbench.strategy, "targets", {}).items()
                ],
                "submitted": len(result.submitted_orders),
                "rejected": len(result.rejected_orders),
                "rejections": [
                    {"symbol": item.request.symbol, "reason": item.reason}
                    for item in result.rejected_orders
                ],
            }
            self._save()
            self.workbench.store.audit("runner_decision", "strategy run completed", {
                "strategy_id": self.strategy_id, **self.last_signal,
            })
            if any("circuit_breaker" in item.reason or "drawdown_breached" in item.reason
                   or "loss_limit_breached" in item.reason for item in result.rejected_orders):
                self.stop()
            return result

    def backfill(self, dates: Sequence[object]) -> tuple[object, ...]:
        """Historical replay requires a dated market-data source, not latest-bar mode."""
        if not dates:
            raise ValueError("backfill dates cannot be empty")
        raise NotImplementedError("historical backfill requires a dated market-data provider")

    def snapshot(self) -> dict[str, object]:
        return {
            "strategy_id": self.strategy_id,
            "status": self.status,
            "frequency": self.config.frequency,
            "parameters": dict(self.config.parameters or {}),
            "symbols": list(self.symbols),
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_signal": dict(self.last_signal),
            "last_processed_period": self.last_processed_period,
        }

    def state(self) -> dict[str, object]:
        return self.snapshot()

    def _save(self) -> None:
        parameters = dict(self.config.parameters or {})
        parameters["_frequency"] = self.config.frequency
        self.workbench.store.save_runner_state(
            self.strategy_id,
            self.status,
            parameters,
            self.symbols,
            self.last_run_at,
            self.last_signal,
        )
        self.workbench.store.save_strategy_state(
            self.strategy_id, self.status, dict(self.config.parameters or {}),
            self.symbols, self.config.frequency, self.last_processed_period,
            self.last_run_at, self.last_signal,
        )

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)


Runner = StrategyRunner

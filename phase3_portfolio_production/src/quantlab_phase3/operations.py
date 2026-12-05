from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import math
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Callable

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest

from quantlab_phase3.events import EventStore


EVENTS_PUBLISHED = Counter("quantlab_phase3_events_published_total", "Persisted domain events")
EVENTS_DUPLICATE = Counter("quantlab_phase3_events_duplicate_total", "Duplicate idempotency events")
EVENT_LAG_SECONDS = Gauge("quantlab_phase3_event_lag_seconds", "Delay from event occurrence to processing")
STRATEGIES_ACTIVE = Gauge("quantlab_phase3_active_strategies", "Strategies currently enabled")
RISK_HALTS = Counter("quantlab_phase3_risk_halts_total", "Risk-triggered strategy halts")


class JsonAuditFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("event_id", "strategy_id", "data_version", "strategy_version", "action", "detail"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, sort_keys=True, default=str)


def configure_audit_logging(path: str | Path) -> logging.Logger:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("quantlab_phase3.audit")
    logger.setLevel(logging.INFO)
    if not any(getattr(handler, "baseFilename", None) == str(target.resolve()) for handler in logger.handlers):
        handler = logging.FileHandler(target, encoding="utf-8")
        handler.setFormatter(JsonAuditFormatter())
        logger.addHandler(handler)
    return logger


@dataclass
class SafetyController:
    """Local operational guard for strategy stops, order cancellation, and loss limits."""

    max_daily_loss: float
    max_drawdown: float | None = 0.25
    stop_callbacks: list[Callable[[], None]] = field(default_factory=list)
    cancel_callbacks: list[Callable[[], int]] = field(default_factory=list)
    running: bool = True
    halted_reason: str | None = None
    day_start_equity: float | None = None
    peak_equity: float | None = None
    max_drawdown: float | None = None
    _lock: RLock = field(default_factory=RLock, repr=False)

    def __post_init__(self):
        if not math.isfinite(self.max_daily_loss) or self.max_daily_loss <= 0:
            raise ValueError("max_daily_loss must be finite and positive")
        if self.max_drawdown is not None and (
            not math.isfinite(self.max_drawdown) or self.max_drawdown <= 0 or self.max_drawdown >= 1
        ):
            raise ValueError("max_drawdown must be in (0, 1)")
        STRATEGIES_ACTIVE.set(1 if self.running else 0)

    def register_strategy(self, stop: Callable[[], None]) -> None:
        self.stop_callbacks.append(stop)

    def register_cancel_all(self, cancel: Callable[[], int]) -> None:
        self.cancel_callbacks.append(cancel)

    def cancel_open_orders(self) -> int:
        with self._lock:
            errors = []
            cancelled = 0
            for callback in self.cancel_callbacks:
                try:
                    cancelled += int(callback())
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise RuntimeError(f"order cancellation had {len(errors)} callback failure(s)") from errors[0]
            return cancelled

    def emergency_stop(self, reason: str) -> dict[str, object]:
        if not reason.strip():
            raise ValueError("stop reason must be non-empty")
        with self._lock:
            if not self.running:
                return {"stopped": False, "reason": self.halted_reason, "cancelled": 0}
            self.running = False
            self.halted_reason = reason
            STRATEGIES_ACTIVE.set(0)
            RISK_HALTS.inc()
            errors = []
            for callback in self.stop_callbacks:
                try:
                    callback()
                except Exception as exc:
                    errors.append(exc)
            cancelled = 0
            for callback in self.cancel_callbacks:
                try:
                    cancelled += int(callback())
                except Exception as exc:
                    errors.append(exc)
            if errors:
                raise RuntimeError(f"emergency stop completed with {len(errors)} callback failure(s)") from errors[0]
            return {"stopped": True, "reason": reason, "cancelled": cancelled}

    def resume(self, explicit_confirmation: bool = False) -> None:
        if not explicit_confirmation:
            raise PermissionError("resuming a halted system requires explicit confirmation")
        with self._lock:
            if self.halted_reason is None:
                return
            self.running = True
            self.halted_reason = None
            STRATEGIES_ACTIVE.set(1)

    def check_equity(self, equity: float, peak_equity: float | None = None) -> dict[str, object]:
        if not math.isfinite(equity) or equity <= 0:
            raise ValueError("equity must be positive")
        with self._lock:
            if self.day_start_equity is None:
                self.day_start_equity = equity
            self.peak_equity = max(self.peak_equity or equity, equity, peak_equity or equity)
            daily_loss = (self.day_start_equity - equity) / self.day_start_equity
            drawdown = (self.peak_equity - equity) / self.peak_equity
            if self.max_drawdown is not None and drawdown >= self.max_drawdown:
                return self.emergency_stop(f"maximum drawdown exceeded: {drawdown:.2%}")
            if daily_loss >= self.max_daily_loss:
                return self.emergency_stop(f"daily loss limit exceeded: {daily_loss:.2%}")
            return {"stopped": not self.running, "daily_loss": daily_loss, "drawdown": drawdown}

    def new_trading_day(self, opening_equity: float) -> None:
        if opening_equity <= 0:
            raise ValueError("opening_equity must be positive")
        with self._lock:
            self.day_start_equity = opening_equity


class SQLiteDisasterRecovery:
    """Create and verify consistent SQLite backups for event and audit state."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)

    def backup(self, destination: str | Path) -> Path:
        target = Path(destination).resolve()
        source_path = Path(self.database_path).resolve()
        if target == source_path:
            raise ValueError("backup destination must differ from source")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        source = sqlite3.connect(self.database_path, timeout=30)
        output = sqlite3.connect(str(temporary))
        try:
            source.backup(output)
            output.commit()
        finally:
            output.close()
            source.close()
        verify = sqlite3.connect(str(temporary))
        try:
            result = verify.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                temporary.unlink(missing_ok=True)
                raise RuntimeError(f"database backup integrity check failed: {result}")
        finally:
            verify.close()
        temporary.replace(target)
        return target

    @staticmethod
    def verify(path: str | Path) -> bool:
        connection = sqlite3.connect(str(path))
        try:
            return connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            connection.close()


def metrics_payload() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST

from __future__ import annotations

import math
import shutil
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    backoff_seconds: float = 0.1

    def __post_init__(self) -> None:
        if not isinstance(self.attempts, int) or isinstance(self.attempts, bool) or self.attempts < 1:
            raise ValueError("attempts must be a positive integer")
        if not isinstance(self.backoff_seconds, (int, float)):
            raise TypeError("backoff_seconds must be a number")
        if not math.isfinite(float(self.backoff_seconds)) or self.backoff_seconds < 0:
            raise ValueError("backoff_seconds must be finite and non-negative")


def retry(operation: Callable[[], T], policy: RetryPolicy | None = None) -> T:
    """Retry a local operation with bounded exponential backoff."""
    policy = policy or RetryPolicy()
    last_error: Exception | None = None
    for attempt in range(policy.attempts):
        try:
            return operation()
        except (sqlite3.OperationalError, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt + 1 < policy.attempts:
                time.sleep(policy.backoff_seconds * (2 ** attempt))
    assert last_error is not None
    raise last_error


def backup_database(database_path: str | Path, backup_path: str | Path) -> Path:
    source = Path(database_path).resolve()
    destination = Path(backup_path).resolve()
    if not source.is_file():
        raise FileNotFoundError(str(source))
    if source == destination:
        raise ValueError("backup destination must differ from the live database")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    source_connection = sqlite3.connect(str(source), timeout=30)
    backup_connection = sqlite3.connect(str(temporary), timeout=30)
    try:
        source_connection.backup(backup_connection)
        backup_connection.commit()
    finally:
        backup_connection.close()
        source_connection.close()
    temporary.replace(destination)
    return destination


class TimeoutExceeded(TimeoutError):
    pass


def with_timeout(operation: Callable[[], T], timeout_seconds: float) -> T:
    """Raise a clear timeout for callable operations in local-process use."""
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be positive")
    import concurrent.futures

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(operation)
    try:
        return future.result(timeout=timeout_seconds)
    except concurrent.futures.TimeoutError as exc:
        future.cancel()
        raise TimeoutExceeded("operation exceeded timeout; worker may still be running") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

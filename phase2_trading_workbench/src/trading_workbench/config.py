"""Environment-based configuration; credentials are never stored in source files."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class AppConfig:
    database_path: Path
    api_host: str
    api_port: int
    api_key: str | None
    log_path: Path
    dashboard_api_url: str

    @classmethod
    def from_env(cls) -> "AppConfig":
        port = int(os.getenv("QUANTLAB_API_PORT", "8000"))
        if not 1 <= port <= 65535:
            raise ValueError("QUANTLAB_API_PORT must be between 1 and 65535")
        return cls(
            database_path=Path(os.getenv("QUANTLAB_DATABASE", "quantlab_phase2.db")),
            api_host=os.getenv("QUANTLAB_API_HOST", "127.0.0.1"),
            api_port=port,
            api_key=os.getenv("QUANTLAB_API_KEY") or None,
            log_path=Path(os.getenv("QUANTLAB_LOG_PATH", "logs/quantlab.log")),
            dashboard_api_url=os.getenv("QUANTLAB_API_URL", "http://127.0.0.1:8000"),
        )

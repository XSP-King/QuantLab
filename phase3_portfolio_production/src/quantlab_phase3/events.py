from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from pathlib import Path
from threading import RLock
from typing import Callable, Iterable
from uuid import uuid4


@dataclass(frozen=True)
class Event:
    event_type: str
    aggregate_id: str
    payload: dict[str, object]
    event_id: str
    occurred_at: str
    schema_version: int = 1
    idempotency_key: str = ""

    @classmethod
    def create(
        cls,
        event_type: str,
        aggregate_id: str,
        payload: dict[str, object],
        idempotency_key: str,
        occurred_at: datetime | None = None,
        schema_version: int = 1,
    ) -> "Event":
        if not event_type.strip() or not aggregate_id.strip() or not idempotency_key.strip():
            raise ValueError("event_type, aggregate_id, and idempotency_key must be non-empty")
        if not isinstance(schema_version, int) or schema_version < 1:
            raise ValueError("schema_version must be a positive integer")
        if not isinstance(payload, dict):
            raise TypeError("event payload must be a dictionary")
        json.dumps(payload, sort_keys=True, allow_nan=False)
        occurred = occurred_at or datetime.now(timezone.utc)
        occurred = occurred.replace(tzinfo=timezone.utc) if occurred.tzinfo is None else occurred.astimezone(timezone.utc)
        return cls(
            event_type=event_type,
            aggregate_id=aggregate_id,
            payload=payload,
            event_id=str(uuid4()),
            occurred_at=occurred.isoformat(),
            schema_version=schema_version,
            idempotency_key=idempotency_key,
        )


class EventStore:
    """SQLite event log with duplicate-safe append, sequence numbers and snapshots."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        with self._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    occurred_at TEXT NOT NULL,
                    schema_version INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_aggregate ON events(aggregate_id, sequence);
                CREATE TABLE IF NOT EXISTS snapshots (
                    aggregate_id TEXT PRIMARY KEY,
                    sequence INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
            """)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def append(self, event: Event) -> tuple[int, bool]:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT sequence,event_type,aggregate_id,payload FROM events WHERE idempotency_key=?",
                (event.idempotency_key,),
            ).fetchone()
            payload = json.dumps(event.payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
            if existing:
                if (existing["event_type"], existing["aggregate_id"], existing["payload"]) != (
                    event.event_type, event.aggregate_id, payload
                ):
                    raise ValueError("idempotency key already exists with different event content")
                return int(existing["sequence"]), False
            previous_times = connection.execute(
                "SELECT occurred_at FROM events WHERE aggregate_id=?", (event.aggregate_id,)
            ).fetchall()
            occurred = datetime.fromisoformat(event.occurred_at.replace("Z", "+00:00"))
            is_late = any(
                datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00")) > occurred
                for row in previous_times
            )
            cursor = connection.execute(
                "INSERT INTO events(event_id,event_type,aggregate_id,idempotency_key,occurred_at,schema_version,payload) "
                "VALUES(?,?,?,?,?,?,?)",
                (event.event_id, event.event_type, event.aggregate_id, event.idempotency_key,
                 event.occurred_at, event.schema_version, payload),
            )
            if is_late:
                connection.execute("DELETE FROM snapshots WHERE aggregate_id=?", (event.aggregate_id,))
            return int(cursor.lastrowid), True

    def read(self, aggregate_id: str | None = None, after_sequence: int = 0) -> tuple[dict[str, object], ...]:
        with self._connect() as connection:
            if aggregate_id is None:
                rows = connection.execute(
                    "SELECT * FROM events WHERE sequence>? ORDER BY sequence", (after_sequence,)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM events WHERE aggregate_id=? AND sequence>? ORDER BY sequence",
                    (aggregate_id, after_sequence),
                ).fetchall()
        return tuple({**dict(row), "payload": json.loads(row["payload"])} for row in rows)

    def read_event_time(self, aggregate_id: str, after_sequence: int = 0) -> tuple[dict[str, object], ...]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE aggregate_id=? AND sequence>? "
                "ORDER BY occurred_at,sequence", (aggregate_id, after_sequence)
            ).fetchall()
        return tuple({**dict(row), "payload": json.loads(row["payload"])} for row in rows)

    def save_snapshot(self, aggregate_id: str, sequence: int, state: dict[str, object]) -> None:
        if sequence < 0:
            raise ValueError("snapshot sequence cannot be negative")
        with self._connect() as connection:
            latest = connection.execute(
                "SELECT COALESCE(MAX(sequence),0) AS latest FROM events WHERE aggregate_id=?",
                (aggregate_id,),
            ).fetchone()["latest"]
            if sequence > latest:
                raise ValueError("snapshot cannot point beyond the aggregate event stream")
            connection.execute(
                "INSERT INTO snapshots(aggregate_id,sequence,state,created_at) VALUES(?,?,?,?) "
                "ON CONFLICT(aggregate_id) DO UPDATE SET sequence=excluded.sequence,state=excluded.state,created_at=excluded.created_at",
                (aggregate_id, sequence, json.dumps(state, sort_keys=True, allow_nan=False), datetime.now(timezone.utc).isoformat()),
            )

    def restore(
        self,
        aggregate_id: str,
        reducer: Callable[[dict[str, object], dict[str, object]], dict[str, object]],
        initial_state: dict[str, object] | None = None,
    ) -> tuple[dict[str, object], int]:
        with self._connect() as connection:
            snapshot = connection.execute(
                "SELECT sequence,state FROM snapshots WHERE aggregate_id=?", (aggregate_id,)
            ).fetchone()
        if snapshot:
            state = json.loads(snapshot["state"])
            sequence = int(snapshot["sequence"])
        else:
            state = dict(initial_state or {})
            sequence = 0
        for event in self.read_event_time(aggregate_id, sequence):
            state = reducer(state, event)
            sequence = max(sequence, int(event["sequence"]))
        return state, sequence


class EventBus:
    """Small synchronous dispatcher; persistent append must succeed before callbacks run."""

    def __init__(self, store: EventStore):
        self.store = store
        self._handlers: dict[str, list[Callable[[dict[str, object]], None]]] = {}

    def subscribe(self, event_type: str, handler: Callable[[dict[str, object]], None]) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def publish(self, event: Event) -> tuple[int, bool]:
        sequence, inserted = self.store.append(event)
        if inserted:
            record = {"sequence": sequence, **asdict(event)}
            for handler in self._handlers.get(event.event_type, []):
                handler(record)
        return sequence, inserted

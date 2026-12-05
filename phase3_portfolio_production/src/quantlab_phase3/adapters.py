from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Callable

from sqlalchemy import Column, Integer, MetaData, String, Table, Text, create_engine, func, select, update
from sqlalchemy.exc import IntegrityError

from quantlab_phase3.events import Event


class SQLAlchemyEventStore:
    """Portable event/snapshot persistence for PostgreSQL and development SQLite."""

    def __init__(self, database_url: str):
        if not database_url:
            raise ValueError("database_url must be non-empty")
        self.engine = create_engine(database_url, pool_pre_ping=True, future=True)
        metadata = MetaData()
        self.events = Table(
            "phase3_events", metadata,
            Column("sequence", Integer, primary_key=True, autoincrement=True),
            Column("event_id", String(64), nullable=False, unique=True),
            Column("event_type", String(200), nullable=False),
            Column("aggregate_id", String(200), nullable=False),
            Column("idempotency_key", String(500), nullable=False, unique=True),
            Column("occurred_at", String(64), nullable=False),
            Column("schema_version", Integer, nullable=False),
            Column("payload", Text, nullable=False),
        )
        self.snapshots = Table(
            "phase3_snapshots", metadata,
            Column("aggregate_id", String(200), primary_key=True),
            Column("sequence", Integer, nullable=False),
            Column("state", Text, nullable=False),
            Column("created_at", String(64), nullable=False),
        )
        metadata.create_all(self.engine)

    def append(self, event: Event) -> tuple[int, bool]:
        payload = json.dumps(event.payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
        existing = self._find_key(event.idempotency_key)
        if existing:
            return self._validate_duplicate(existing, event, payload), False
        try:
            with self.engine.begin() as connection:
                previous = connection.execute(
                    select(self.events.c.occurred_at).where(self.events.c.aggregate_id == event.aggregate_id)
                ).scalars().all()
                occurred = datetime.fromisoformat(event.occurred_at.replace("Z", "+00:00"))
                is_late = any(
                    datetime.fromisoformat(value.replace("Z", "+00:00")) > occurred
                    for value in previous
                )
                result = connection.execute(self.events.insert().values(
                    event_id=event.event_id, event_type=event.event_type,
                    aggregate_id=event.aggregate_id, idempotency_key=event.idempotency_key,
                    occurred_at=event.occurred_at, schema_version=event.schema_version, payload=payload,
                ))
                sequence = result.inserted_primary_key[0]
                if is_late:
                    connection.execute(self.snapshots.delete().where(
                        self.snapshots.c.aggregate_id == event.aggregate_id
                    ))
            return int(sequence), True
        except IntegrityError:
            existing = self._find_key(event.idempotency_key)
            if existing is None:
                raise
            return self._validate_duplicate(existing, event, payload), False

    def _find_key(self, key: str):
        with self.engine.connect() as connection:
            return connection.execute(
                select(self.events).where(self.events.c.idempotency_key == key)
            ).mappings().first()

    @staticmethod
    def _validate_duplicate(existing, event: Event, payload: str) -> int:
        if (existing["event_type"], existing["aggregate_id"], existing["payload"]) != (
            event.event_type, event.aggregate_id, payload
        ):
            raise ValueError("idempotency key already exists with different event content")
        return int(existing["sequence"])

    def read(self, aggregate_id: str | None = None, after_sequence: int = 0):
        query = select(self.events).where(self.events.c.sequence > after_sequence).order_by(self.events.c.sequence)
        if aggregate_id is not None:
            query = query.where(self.events.c.aggregate_id == aggregate_id)
        with self.engine.connect() as connection:
            rows = connection.execute(query).mappings().all()
        return tuple({**dict(row), "payload": json.loads(row["payload"])} for row in rows)

    def read_event_time(self, aggregate_id: str, after_sequence: int = 0):
        query = select(self.events).where(
            self.events.c.aggregate_id == aggregate_id,
            self.events.c.sequence > after_sequence,
        ).order_by(self.events.c.occurred_at, self.events.c.sequence)
        with self.engine.connect() as connection:
            rows = connection.execute(query).mappings().all()
        return tuple({**dict(row), "payload": json.loads(row["payload"])} for row in rows)

    def save_snapshot(self, aggregate_id: str, sequence: int, state: dict[str, object]) -> None:
        if sequence < 0:
            raise ValueError("snapshot sequence cannot be negative")
        with self.engine.begin() as connection:
            latest = connection.execute(
                select(func.max(self.events.c.sequence)).where(self.events.c.aggregate_id == aggregate_id)
            ).scalar_one_or_none() or 0
            if sequence > latest:
                raise ValueError("snapshot cannot point beyond the aggregate event stream")
            values = {
                "aggregate_id": aggregate_id, "sequence": sequence,
                "state": json.dumps(state, sort_keys=True, allow_nan=False),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            existing = connection.execute(
                select(self.snapshots.c.aggregate_id).where(self.snapshots.c.aggregate_id == aggregate_id)
            ).first()
            if existing:
                connection.execute(update(self.snapshots).where(
                    self.snapshots.c.aggregate_id == aggregate_id
                ).values(**{key: value for key, value in values.items() if key != "aggregate_id"}))
            else:
                connection.execute(self.snapshots.insert().values(**values))

    def restore(
        self,
        aggregate_id: str,
        reducer: Callable[[dict[str, object], dict[str, object]], dict[str, object]],
        initial_state: dict[str, object] | None = None,
    ):
        with self.engine.connect() as connection:
            snapshot = connection.execute(
                select(self.snapshots).where(self.snapshots.c.aggregate_id == aggregate_id)
            ).mappings().first()
        state = json.loads(snapshot["state"]) if snapshot else dict(initial_state or {})
        sequence = int(snapshot["sequence"]) if snapshot else 0
        for event in self.read_event_time(aggregate_id, sequence):
            state = reducer(state, event)
            sequence = max(sequence, int(event["sequence"]))
        return state, sequence

    def close(self) -> None:
        self.engine.dispose()


class RedisEventQueue:
    """Redis-backed at-least-once queue with a processing list for crash recovery."""

    def __init__(self, redis_url: str, queue_name: str = "quantlab:phase3:events", dedupe_days: int = 30):
        from redis import Redis

        if dedupe_days <= 0:
            raise ValueError("dedupe_days must be positive")
        self.client = Redis.from_url(redis_url, decode_responses=True)
        self.queue_name = queue_name
        self.processing_name = queue_name + ":processing"
        self.dedupe_days = dedupe_days
        self._publish_script = self.client.register_script("""
            if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
            redis.call('SET', KEYS[1], '1', 'EX', ARGV[1])
            redis.call('LPUSH', KEYS[2], ARGV[2])
            return 1
        """)

    def publish(self, event: Event) -> bool:
        payload = json.dumps({
            "event_id": event.event_id, "event_type": event.event_type,
            "aggregate_id": event.aggregate_id, "idempotency_key": event.idempotency_key,
            "occurred_at": event.occurred_at, "schema_version": event.schema_version,
            "payload": event.payload,
        }, sort_keys=True, allow_nan=False)
        inserted = self._publish_script(
            keys=[self.queue_name + ":dedupe:" + event.idempotency_key, self.queue_name],
            args=[self.dedupe_days * 86400, payload],
        )
        return bool(inserted)

    def consume(self, timeout: int = 5) -> dict[str, object] | None:
        if timeout < 0:
            raise ValueError("timeout cannot be negative")
        payload = self.client.brpoplpush(self.queue_name, self.processing_name, timeout=timeout)
        return json.loads(payload) if payload else None

    def acknowledge(self, event: dict[str, object]) -> None:
        self.client.lrem(self.processing_name, 1, json.dumps(event, sort_keys=True, allow_nan=False))

    def requeue(self, event: dict[str, object]) -> None:
        payload = json.dumps(event, sort_keys=True, allow_nan=False)
        self.client.lrem(self.processing_name, 1, payload)
        self.client.lpush(self.queue_name, payload)

    def recover_processing(self) -> int:
        recovered = 0
        while self.client.rpoplpush(self.processing_name, self.queue_name):
            recovered += 1
        return recovered

    def close(self) -> None:
        self.client.close()

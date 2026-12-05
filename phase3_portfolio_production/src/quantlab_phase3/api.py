from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from quantlab_phase3.events import Event, EventStore
from quantlab_phase3.operations import (
    EVENTS_DUPLICATE,
    EVENTS_PUBLISHED,
    EVENT_LAG_SECONDS,
    SafetyController,
    metrics_payload,
)

audit_logger = logging.getLogger("quantlab_phase3.audit")


class EventRequest(BaseModel):
    event_type: str = Field(min_length=1)
    aggregate_id: str = Field(min_length=1)
    idempotency_key: str = Field(min_length=1)
    payload: dict[str, object]
    occurred_at: datetime | None = None
    schema_version: int = Field(default=1, ge=1)


class StopRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class EquityRequest(BaseModel):
    equity: float = Field(gt=0)
    peak_equity: float | None = Field(default=None, gt=0)


class CancelRequest(BaseModel):
    confirmed: bool = False


def create_app(
    store: EventStore,
    safety: SafetyController,
    api_key: str | None = None,
    event_queue=None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        yield
        if event_queue is not None and hasattr(event_queue, "close"):
            event_queue.close()
        if hasattr(store, "close"):
            store.close()

    app = FastAPI(title="QuantLab Phase 3 Local Research Platform", version="0.1.0", lifespan=lifespan)
    configured_key = api_key if api_key is not None else os.getenv("QUANTLAB_API_KEY")

    def authenticate(authorization: str | None) -> None:
        if configured_key:
            if authorization is None or not hmac.compare_digest(authorization, f"Bearer {configured_key}"):
                raise HTTPException(status_code=401, detail="unauthorized")

    @app.get("/health")
    def health():
        dependencies = {"event_store": "ok"}
        try:
            if hasattr(store, "engine"):
                with store.engine.connect() as connection:
                    connection.exec_driver_sql("SELECT 1")
            else:
                with store._connect() as connection:
                    connection.execute("SELECT 1")
        except Exception as exc:
            dependencies["event_store"] = f"error: {type(exc).__name__}"
        if event_queue is not None:
            try:
                event_queue.client.ping()
                dependencies["redis"] = "ok"
            except Exception as exc:
                dependencies["redis"] = f"error: {type(exc).__name__}"
        healthy = all(value == "ok" for value in dependencies.values())
        return {"status": "ok" if healthy else "degraded", "dependencies": dependencies,
                "paper_trading_only": True, "system_running": safety.running}

    @app.get("/metrics")
    def metrics():
        content, media_type = metrics_payload()
        return Response(content, media_type=media_type)

    @app.get("/operations/state")
    def operations_state(authorization: str | None = Header(default=None)):
        authenticate(authorization)
        return {"running": safety.running, "halted_reason": safety.halted_reason}

    @app.post("/events")
    def publish_event(request: EventRequest, authorization: str | None = Header(default=None)):
        authenticate(authorization)
        try:
            event = Event.create(request.event_type, request.aggregate_id, request.payload,
                                 request.idempotency_key, request.occurred_at, request.schema_version)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        is_out_of_order = any(
            datetime.fromisoformat(record["occurred_at"].replace("Z", "+00:00")) >
            datetime.fromisoformat(event.occurred_at.replace("Z", "+00:00"))
            for record in store.read(event.aggregate_id)
        )
        try:
            sequence, inserted = store.append(event)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if inserted:
            EVENTS_PUBLISHED.inc()
        else:
            EVENTS_DUPLICATE.inc()
        occurred_at = event.occurred_at
        parsed = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
        EVENT_LAG_SECONDS.set(max(0.0, (datetime.now(parsed.tzinfo) - parsed).total_seconds()))
        if event_queue is not None:
            try:
                event_queue.publish(event)
            except Exception as exc:
                raise HTTPException(status_code=503, detail="event persisted but queue publish failed; retry with same idempotency key") from exc
        audit_logger.info("event_persisted", extra={
            "event_id": event.event_id, "action": event.event_type,
            "strategy_id": event.aggregate_id,
            "strategy_version": event.payload.get("strategy_version", "unknown"),
            "data_version": event.payload.get("data_version", "unknown"),
            "detail": f"sequence={sequence};inserted={inserted};out_of_order={is_out_of_order}",
        })
        return {"event_id": event.event_id, "sequence": sequence, "inserted": inserted,
                "out_of_order": is_out_of_order}

    @app.get("/events/{aggregate_id}")
    def replay_events(aggregate_id: str, after_sequence: int = 0,
                      authorization: str | None = Header(default=None)):
        authenticate(authorization)
        if after_sequence < 0:
            raise HTTPException(status_code=400, detail="after_sequence cannot be negative")
        return list(store.read(aggregate_id, after_sequence))

    @app.post("/operations/emergency-stop")
    def emergency_stop(request: StopRequest, authorization: str | None = Header(default=None)):
        authenticate(authorization)
        result = safety.emergency_stop(request.reason)
        audit_logger.warning("emergency_stop", extra={"action": "emergency_stop", "detail": result})
        return result

    @app.post("/operations/cancel-all")
    def cancel_all(request: CancelRequest, authorization: str | None = Header(default=None)):
        authenticate(authorization)
        if not request.confirmed:
            raise HTTPException(status_code=400, detail="explicit confirmation is required")
        try:
            return {"cancelled": safety.cancel_open_orders(), "paper_trading_only": True}
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/operations/equity")
    def update_equity(request: EquityRequest, authorization: str | None = Header(default=None)):
        authenticate(authorization)
        try:
            result = safety.check_equity(request.equity, request.peak_equity)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return result

    @app.post("/operations/resume")
    def resume(confirmed: bool = False, authorization: str | None = Header(default=None)):
        authenticate(authorization)
        try:
            safety.resume(explicit_confirmation=confirmed)
        except PermissionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"running": safety.running, "halted_reason": safety.halted_reason}

    return app

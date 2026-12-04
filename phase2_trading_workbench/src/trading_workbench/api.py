"""FastAPI read/control surface for the persistent trading workbench."""

from __future__ import annotations

from datetime import datetime

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from trading_workbench.application import PersistentWorkbench
from trading_workbench.models import MarketBar


class MarketBarRequest(BaseModel):
    symbol: str = Field(min_length=1)
    timestamp: datetime
    open: float = Field(gt=0)
    high: float = Field(gt=0)
    low: float = Field(gt=0)
    close: float = Field(gt=0)
    volume: float = Field(ge=0)
    halted: bool = False


class CycleRequest(BaseModel):
    symbols: list[str] = Field(min_length=1)


class IntervalJobRequest(BaseModel):
    job_id: str = Field(min_length=1)
    strategy_id: str = Field(min_length=1)
    symbols: list[str] = Field(min_length=1)
    interval_seconds: int = Field(gt=0)


def create_app(workbench: PersistentWorkbench, scheduler=None) -> FastAPI:
    app = FastAPI(title="QuantLab Trading Workbench", version="0.2.0")

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "database": workbench.store.database_path}

    @app.post("/market-bars")
    def upsert_market_bar(request: MarketBarRequest) -> dict[str, object]:
        bar = MarketBar(**request.model_dump())
        try:
            inserted = workbench.update_market_bar(bar)
            return {"saved": inserted, "symbol": bar.symbol, "timestamp": bar.timestamp.isoformat()}
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/cycles")
    def run_cycle(request: CycleRequest) -> dict[str, object]:
        if len(set(request.symbols)) != len(request.symbols):
            raise HTTPException(status_code=400, detail="symbols cannot contain duplicates")
        try:
            result = workbench.run_cycle(tuple(request.symbols))
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        snapshot = workbench.portfolio.snapshot()
        return {
            "strategy_id": result.strategy_id,
            "timestamp": result.timestamp.isoformat(),
            "submitted_orders": [order.order_id for order in result.submitted_orders],
            "rejected_orders": [
                {"symbol": rejected.request.symbol, "reason": rejected.reason}
                for rejected in result.rejected_orders
            ],
            "account": {
                "cash": snapshot.cash,
                "equity": snapshot.equity,
                "total_fees": snapshot.total_fees,
            },
        }

    @app.get("/account")
    def account() -> dict[str, object]:
        snapshot = workbench.portfolio.snapshot()
        return {
            "cash": snapshot.cash,
            "realized_pnl": snapshot.realized_pnl,
            "total_fees": snapshot.total_fees,
            "equity": snapshot.equity,
            "positions": {
                symbol: {
                    "quantity": position.quantity,
                    "average_cost": position.average_cost,
                    "last_price": position.last_price,
                    "market_value": position.market_value,
                }
                for symbol, position in snapshot.positions.items()
            },
        }

    @app.get("/orders")
    def orders() -> list[dict[str, object]]:
        return [
            {
                "order_id": order.order_id,
                "client_order_id": order.request.client_order_id,
                "symbol": order.request.symbol,
                "side": order.request.side.value,
                "quantity": order.request.quantity,
                "status": order.status.value,
                "broker_order_id": order.broker_order_id,
                "filled_quantity": order.filled_quantity,
                "average_fill_price": order.average_fill_price,
            }
            for order in workbench.order_manager.list_orders()
        ]

    @app.get("/risk-events")
    def risk_events(limit: int = 100) -> list[dict[str, object]]:
        if limit <= 0:
            raise HTTPException(status_code=400, detail="limit must be positive")
        return list(workbench.store.list_risk_events(limit))

    @app.get("/audit-events")
    def audit_events(limit: int = 100) -> list[dict[str, object]]:
        if limit <= 0:
            raise HTTPException(status_code=400, detail="limit must be positive")
        return list(workbench.store.list_audit_events(limit))

    @app.get("/scheduled-jobs")
    def scheduled_jobs() -> list[dict[str, object]]:
        return list(workbench.store.list_scheduled_jobs())

    if scheduler is not None:
        @app.post("/scheduled-jobs/interval")
        def add_interval_job(request: IntervalJobRequest) -> dict[str, object]:
            if len(set(request.symbols)) != len(request.symbols):
                raise HTTPException(status_code=400, detail="symbols cannot contain duplicates")
            scheduler.add_interval_job(
                request.job_id,
                request.strategy_id,
                request.symbols,
                request.interval_seconds,
            )
            scheduler.start()
            return {"job_id": request.job_id, "enabled": True}

        @app.post("/scheduled-jobs/{job_id}/pause")
        def pause_job(job_id: str) -> dict[str, object]:
            try:
                scheduler.pause(job_id)
            except Exception as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"job_id": job_id, "enabled": False}

        @app.post("/scheduled-jobs/{job_id}/resume")
        def resume_job(job_id: str) -> dict[str, object]:
            try:
                scheduler.resume(job_id)
            except Exception as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {"job_id": job_id, "enabled": True}

        @app.post("/scheduled-jobs/{job_id}/run-now")
        def run_job_now(job_id: str) -> dict[str, object]:
            try:
                result = scheduler.run_now(job_id)
            except Exception as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {
                "job_id": job_id,
                "submitted": len(result.submitted_orders),
                "rejected": len(result.rejected_orders),
            }

    return app

'''FastAPI read/control surface for the local paper-trading workbench.'''

from __future__ import annotations

import hmac
import os
from datetime import datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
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


class EmergencyCloseRequest(BaseModel):
    confirmed: bool = False
    symbols: list[str] | None = None


class IntervalJobRequest(BaseModel):
    job_id: str = Field(min_length=1)
    strategy_id: str = Field(min_length=1)
    symbols: list[str] = Field(min_length=1)
    interval_seconds: int = Field(gt=0)


def create_app(
    workbench: PersistentWorkbench,
    scheduler=None,
    runner=None,
    api_token: str | None = None,
    api_key: str | None = None,
) -> FastAPI:
    app = FastAPI(title='QuantLab Trading Workbench', version='0.3.0')
    configured_key = api_token if api_token is not None else (api_key if api_key is not None else os.getenv('QUANTLAB_API_KEY'))

    @app.middleware('http')
    async def enforce_local_auth(request: Request, call_next):
        if request.url.path != '/health':
            host = request.client.host if request.client else ''
            if configured_key:
                supplied = request.headers.get('authorization', '')
                if not hmac.compare_digest(supplied, 'Bearer ' + configured_key):
                    return JSONResponse({'detail': 'unauthorized'}, status_code=401)
            elif host not in {'127.0.0.1', '::1', 'localhost', 'testclient'}:
                return JSONResponse({'detail': 'QUANTLAB_API_KEY is required for non-local access'}, status_code=403)
        return await call_next(request)

    @app.on_event('shutdown')
    def shutdown_schedulers() -> None:
        if runner is not None and hasattr(runner, 'shutdown'):
            runner.shutdown()
        if scheduler is not None and hasattr(scheduler, 'shutdown'):
            scheduler.shutdown()

    @app.get('/health')
    def health() -> dict[str, object]:
        return {'status': 'ok', 'database': workbench.store.database_path,
                'paper_trading_only': True}

    @app.post('/market-bars')
    def upsert_market_bar(request: MarketBarRequest) -> dict[str, object]:
        from datetime import datetime
        bar = MarketBar(symbol=request.symbol, timestamp=request.timestamp if isinstance(request.timestamp, datetime) else datetime.fromisoformat(str(request.timestamp)),
                        open=request.open, high=request.high, low=request.low, close=request.close,
                        volume=request.volume, halted=request.halted)
        try:
            inserted = workbench.update_market_bar(bar)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {'saved': inserted, 'symbol': bar.symbol, 'timestamp': bar.timestamp.isoformat()}

    @app.post('/cycles')
    def run_cycle(request: CycleRequest) -> dict[str, object]:
        if len(set(request.symbols)) != len(request.symbols):
            raise HTTPException(status_code=400, detail='symbols cannot contain duplicates')
        try:
            result = workbench.run_cycle(tuple(request.symbols))
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        snapshot = workbench.portfolio.snapshot()
        return {'strategy_id': result.strategy_id, 'timestamp': result.timestamp.isoformat(),
                'submitted_orders': [order.order_id for order in result.submitted_orders],
                'rejected_orders': [{'symbol': item.request.symbol, 'reason': item.reason} for item in result.rejected_orders],
                'account': {'cash': snapshot.cash, 'equity': snapshot.equity, 'total_fees': snapshot.total_fees}}

    @app.get('/account')
    def account() -> dict[str, object]:
        snapshot = workbench.portfolio.snapshot()
        return {'cash': snapshot.cash, 'realized_pnl': snapshot.realized_pnl,
                'total_fees': snapshot.total_fees, 'equity': snapshot.equity,
                'positions': {symbol: {'quantity': position.quantity, 'average_cost': position.average_cost,
                                       'last_price': position.last_price, 'market_value': position.market_value}
                              for symbol, position in snapshot.positions.items()}}

    @app.get('/overview')
    def overview() -> dict[str, object]:
        snapshot = workbench.portfolio.snapshot()
        return {'account': account(), 'data': workbench.store.market_data_status(),
                'orders': len(workbench.order_manager.list_orders()),
                'fills': len(workbench.store.list_fills()),
                'risk_events': len(workbench.store.list_risk_events()),
                'equity': snapshot.equity}

    @app.get('/orders')
    def orders() -> list[dict[str, object]]:
        return [{'order_id': order.order_id, 'client_order_id': order.request.client_order_id,
                 'symbol': order.request.symbol, 'side': order.request.side.value,
                 'quantity': order.request.quantity, 'status': order.status.value,
                 'broker_order_id': order.broker_order_id, 'filled_quantity': order.filled_quantity,
                 'average_fill_price': order.average_fill_price}
                for order in workbench.order_manager.list_orders()]

    @app.get('/fills')
    def fills(limit: int = 100) -> list[dict[str, object]]:
        try:
            records = workbench.store.list_fills(limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [{'fill_id': item.fill_id, 'order_id': item.order_id, 'symbol': item.symbol,
                 'side': item.side.value, 'quantity': item.quantity, 'price': item.price,
                 'commission': item.commission, 'other_fees': item.other_fees,
                 'timestamp': item.timestamp.isoformat()} for item in records]

    @app.get('/account-snapshots')
    def account_snapshots(limit: int = 100) -> list[dict[str, object]]:
        if limit <= 0:
            raise HTTPException(status_code=400, detail='limit must be positive')
        return list(workbench.store.list_account_snapshots(limit))

    @app.post('/risk/emergency-close')
    def emergency_close(request: EmergencyCloseRequest) -> dict[str, object]:
        if not request.confirmed:
            raise HTTPException(status_code=400, detail='explicit confirmation is required')
        if request.symbols is not None and len(set(request.symbols)) != len(request.symbols):
            raise HTTPException(status_code=400, detail='symbols cannot contain duplicates')
        if runner is not None and runner.state().get("status") == "running":
            runner.pause()
        try:
            orders, skipped = workbench.emergency_close(
                tuple(request.symbols) if request.symbols is not None else None
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            'paper_trading_only': True,
            'orders': [order.order_id for order in orders],
            'skipped': list(skipped),
            'note': 'Orders remain simulated; wait for the next PaperBroker bar to fill.',
        }

    @app.get('/risk-events')
    def risk_events(limit: int = 100) -> list[dict[str, object]]:
        if limit <= 0:
            raise HTTPException(status_code=400, detail='limit must be positive')
        return list(workbench.store.list_risk_events(limit))

    @app.get('/audit-events')
    def audit_events(limit: int = 100) -> list[dict[str, object]]:
        if limit <= 0:
            raise HTTPException(status_code=400, detail='limit must be positive')
        return list(workbench.store.list_audit_events(limit))

    @app.get('/strategy-runs')
    def strategy_runs(limit: int = 100) -> list[dict[str, object]]:
        try:
            return list(workbench.store.list_strategy_runs(limit=limit))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get('/data-status')
    def data_status() -> dict[str, object]:
        return workbench.store.market_data_status()

    @app.get('/strategy')
    def strategy_state() -> dict[str, object]:
        if runner is None:
            return {'strategy_id': workbench.strategy_id, 'status': 'runner_unavailable'}
        return runner.state() if hasattr(runner, 'state') else runner.snapshot()

    if runner is not None:
        @app.post('/strategy/start')
        def strategy_start():
            try:
                result = runner.start()
                return result if isinstance(result, dict) else runner.state()
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc

        @app.post('/strategy/pause')
        def strategy_pause():
            result = runner.pause()
            return result if isinstance(result, dict) else runner.state()

        @app.post('/strategy/resume')
        def strategy_resume():
            result = runner.resume()
            return result if isinstance(result, dict) else runner.state()

        @app.post('/strategy/stop')
        def strategy_stop():
            result = runner.stop()
            return result if isinstance(result, dict) else runner.state()

        @app.post('/strategy/run-now')
        def strategy_run_now():
            try:
                result = runner.run_now()
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            if result is None:
                return {'submitted': 0, 'rejected': 0, 'duplicate': True}
            return {'submitted': len(result.submitted_orders), 'rejected': len(result.rejected_orders)}

    @app.get('/scheduled-jobs')
    def scheduled_jobs() -> list[dict[str, object]]:
        return list(workbench.store.list_scheduled_jobs())

    if scheduler is not None:
        @app.post('/scheduled-jobs/interval')
        def add_interval_job(request: IntervalJobRequest) -> dict[str, object]:
            if len(set(request.symbols)) != len(request.symbols):
                raise HTTPException(status_code=400, detail='symbols cannot contain duplicates')
            scheduler.add_interval_job(request.job_id, request.strategy_id, request.symbols, request.interval_seconds)
            scheduler.start()
            return {'job_id': request.job_id, 'enabled': True}

        @app.post('/scheduled-jobs/{job_id}/pause')
        def pause_job(job_id: str) -> dict[str, object]:
            try:
                scheduler.pause(job_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {'job_id': job_id, 'enabled': False}

        @app.post('/scheduled-jobs/{job_id}/resume')
        def resume_job(job_id: str) -> dict[str, object]:
            try:
                scheduler.resume(job_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {'job_id': job_id, 'enabled': True}

        @app.post('/scheduled-jobs/{job_id}/run-now')
        def run_job_now(job_id: str) -> dict[str, object]:
            try:
                result = scheduler.run_now(job_id)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return {'job_id': job_id, 'submitted': len(result.submitted_orders), 'rejected': len(result.rejected_orders)}

    return app

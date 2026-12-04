"""SQLite persistence for the trading workbench.

This module intentionally keeps SQL local and uses only the Python standard library.
It is suitable for development and can be replaced by SQLAlchemy later.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from trading_workbench.models import (
    AccountSnapshot,
    Fill,
    MarketBar,
    Order,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
)


def _datetime(value: datetime) -> str:
    return value.isoformat(timespec="microseconds")


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


class StateStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = DELETE")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS market_bars (
                    symbol TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    halted INTEGER NOT NULL,
                    PRIMARY KEY (symbol, timestamp)
                );

                CREATE TABLE IF NOT EXISTS strategy_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    strategy_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    client_order_id TEXT NOT NULL UNIQUE,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS fills (
                    fill_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS account_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    payload TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    job_id TEXT PRIMARY KEY,
                    strategy_id TEXT NOT NULL,
                    symbols TEXT NOT NULL,
                    cron TEXT,
                    interval_seconds INTEGER,
                    enabled INTEGER NOT NULL,
                    last_run_at TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS risk_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    payload TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_market_bars_symbol_timestamp
                    ON market_bars(symbol, timestamp);
                CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
                CREATE INDEX IF NOT EXISTS idx_fills_order ON fills(order_id);
                """
            )

    def upsert_market_bar(self, bar: MarketBar) -> bool:
        payload = {
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
            "halted": bar.halted,
        }
        timestamp = _datetime(bar.timestamp)
        with self.connect() as connection:
            row = connection.execute(
                "SELECT open, high, low, close, volume, halted FROM market_bars "
                "WHERE symbol=? AND timestamp=?",
                (bar.symbol, timestamp),
            ).fetchone()
            if row is not None:
                existing = {
                    "open": row["open"], "high": row["high"],
                    "low": row["low"], "close": row["close"],
                    "volume": row["volume"], "halted": bool(row["halted"]),
                }
                if existing == payload:
                    return False
                raise ValueError(
                    f"market bar already exists with different data: {bar.symbol} {timestamp}"
                )
            connection.execute(
                "INSERT INTO market_bars "
                "(symbol,timestamp,open,high,low,close,volume,halted) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (bar.symbol, timestamp, bar.open, bar.high, bar.low,
                 bar.close, bar.volume, int(bar.halted)),
            )
            return True

    def load_market_bars(self, symbol: str | None = None) -> tuple[MarketBar, ...]:
        with self.connect() as connection:
            if symbol:
                rows = connection.execute(
                    "SELECT * FROM market_bars WHERE symbol=? ORDER BY timestamp",
                    (symbol,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM market_bars ORDER BY timestamp, symbol"
                ).fetchall()
        return tuple(
            MarketBar(
                symbol=row["symbol"], timestamp=_parse_datetime(row["timestamp"]),
                open=row["open"], high=row["high"], low=row["low"],
                close=row["close"], volume=row["volume"],
                halted=bool(row["halted"]),
            )
            for row in rows
        )

    def save_order(self, order: Order) -> None:
        payload = {
            "order_id": order.order_id,
            "broker_order_id": order.broker_order_id,
            "status": order.status.value,
            "filled_quantity": order.filled_quantity,
            "average_fill_price": order.average_fill_price,
            "rejection_reason": order.rejection_reason,
            "updated_at": _datetime(order.updated_at),
            "request": {
                "client_order_id": order.request.client_order_id,
                "strategy_id": order.request.strategy_id,
                "symbol": order.request.symbol,
                "side": order.request.side.value,
                "quantity": order.request.quantity,
                "order_type": order.request.order_type.value,
                "reference_price": order.request.reference_price,
                "created_at": _datetime(order.request.created_at),
                "limit_price": order.request.limit_price,
            },
        }
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO orders "
                "(order_id,client_order_id,payload,status,updated_at) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(order_id) DO UPDATE SET "
                "payload=excluded.payload,status=excluded.status,updated_at=excluded.updated_at",
                (order.order_id, order.request.client_order_id,
                 json.dumps(payload, ensure_ascii=False), order.status.value,
                 _datetime(order.updated_at)),
            )

    def load_orders(self) -> tuple[Order, ...]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM orders ORDER BY updated_at").fetchall()
        return tuple(_order_from_payload(json.loads(row["payload"])) for row in rows)

    def save_fill(self, fill: Fill) -> bool:
        payload = {
            "fill_id": fill.fill_id,
            "order_id": fill.order_id,
            "symbol": fill.symbol,
            "side": fill.side.value,
            "quantity": fill.quantity,
            "price": fill.price,
            "commission": fill.commission,
            "other_fees": fill.other_fees,
            "timestamp": _datetime(fill.timestamp),
        }
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM fills WHERE fill_id=?", (fill.fill_id,)
            ).fetchone()
            if row:
                if json.loads(row["payload"]) != payload:
                    raise ValueError("fill_id was already saved with different data")
                return False
            connection.execute(
                "INSERT INTO fills (fill_id,order_id,payload,timestamp) VALUES (?,?,?,?)",
                (fill.fill_id, fill.order_id, json.dumps(payload, ensure_ascii=False),
                 _datetime(fill.timestamp)),
            )
            return True

    def load_fills(self) -> tuple[Fill, ...]:
        with self.connect() as connection:
            rows = connection.execute("SELECT payload FROM fills ORDER BY timestamp").fetchall()
        return tuple(_fill_from_payload(json.loads(row["payload"])) for row in rows)

    def save_account_snapshot(self, snapshot: AccountSnapshot, timestamp: datetime) -> None:
        positions = {
            symbol: {
                "symbol": position.symbol,
                "quantity": position.quantity,
                "average_cost": position.average_cost,
                "last_price": position.last_price,
            }
            for symbol, position in snapshot.positions.items()
        }
        payload = {
            "cash": snapshot.cash,
            "positions": positions,
            "realized_pnl": snapshot.realized_pnl,
            "total_fees": snapshot.total_fees,
        }
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO account_snapshots(timestamp,payload) VALUES (?,?)",
                (_datetime(timestamp), json.dumps(payload, ensure_ascii=False)),
            )

    def latest_account_snapshot(self) -> AccountSnapshot | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM account_snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["payload"])
        positions = {
            symbol: Position(
                symbol=data["symbol"], quantity=data["quantity"],
                average_cost=data["average_cost"], last_price=data["last_price"],
            )
            for symbol, data in payload["positions"].items()
        }
        return AccountSnapshot(
            cash=payload["cash"], positions=positions,
            realized_pnl=payload["realized_pnl"],
            total_fees=payload["total_fees"],
        )

    def save_strategy_run(
        self,
        strategy_id: str,
        timestamp: datetime,
        status: str,
        detail: Mapping[str, object],
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO strategy_runs(strategy_id,timestamp,status,detail,created_at) "
                "VALUES (?,?,?,?,?)",
                (strategy_id, _datetime(timestamp), status,
                 json.dumps(detail, ensure_ascii=False, default=str),
                 _datetime(datetime.now())),
            )

    def save_risk_event(
        self,
        timestamp: datetime,
        strategy_id: str,
        symbol: str,
        reason: str,
        payload: Mapping[str, object],
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO risk_events(timestamp,strategy_id,symbol,reason,payload) "
                "VALUES (?,?,?,?,?)",
                (_datetime(timestamp), strategy_id, symbol, reason,
                 json.dumps(payload, ensure_ascii=False, default=str)),
            )

    def audit(self, event_type: str, message: str, payload: Mapping[str, object] | None = None) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO audit_events(timestamp,event_type,message,payload) VALUES (?,?,?,?)",
                (_datetime(datetime.now()), event_type, message,
                 json.dumps(payload or {}, ensure_ascii=False, default=str)),
            )

    def upsert_scheduled_job(
        self,
        job_id: str,
        strategy_id: str,
        symbols: Sequence[str],
        cron: str | None = None,
        interval_seconds: int | None = None,
        enabled: bool = True,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO scheduled_jobs "
                "(job_id,strategy_id,symbols,cron,interval_seconds,enabled,updated_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(job_id) DO UPDATE SET "
                "strategy_id=excluded.strategy_id,symbols=excluded.symbols,"
                "cron=excluded.cron,interval_seconds=excluded.interval_seconds,"
                "enabled=excluded.enabled,updated_at=excluded.updated_at",
                (job_id, strategy_id, json.dumps(list(symbols), ensure_ascii=False),
                 cron, interval_seconds, int(enabled), _datetime(datetime.now())),
            )

    def list_scheduled_jobs(self) -> tuple[dict[str, object], ...]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM scheduled_jobs ORDER BY job_id").fetchall()
        return tuple(
            {
                "job_id": row["job_id"], "strategy_id": row["strategy_id"],
                "symbols": json.loads(row["symbols"]), "cron": row["cron"],
                "interval_seconds": row["interval_seconds"],
                "enabled": bool(row["enabled"]), "last_run_at": row["last_run_at"],
            }
            for row in rows
        )

    def list_risk_events(self, limit: int = 100) -> tuple[dict[str, object], ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM risk_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(dict(row) for row in rows)

    def list_audit_events(self, limit: int = 100) -> tuple[dict[str, object], ...]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM audit_events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(dict(row) for row in rows)


def _order_from_payload(payload: dict[str, object]) -> Order:
    request_data = payload["request"]
    request = OrderRequest(
        client_order_id=request_data["client_order_id"],
        strategy_id=request_data["strategy_id"],
        symbol=request_data["symbol"],
        side=OrderSide(request_data["side"]),
        quantity=request_data["quantity"],
        order_type=OrderType(request_data["order_type"]),
        reference_price=request_data["reference_price"],
        created_at=_parse_datetime(request_data["created_at"]),
        limit_price=request_data.get("limit_price"),
    )
    return Order(
        order_id=payload["order_id"], request=request,
        status=OrderStatus(payload["status"]),
        broker_order_id=payload.get("broker_order_id"),
        filled_quantity=payload["filled_quantity"],
        average_fill_price=payload.get("average_fill_price"),
        rejection_reason=payload.get("rejection_reason"),
        updated_at=_parse_datetime(payload["updated_at"]),
    )


def _fill_from_payload(payload: dict[str, object]) -> Fill:
    return Fill(
        fill_id=payload["fill_id"], order_id=payload["order_id"],
        symbol=payload["symbol"], side=OrderSide(payload["side"]),
        quantity=payload["quantity"], price=payload["price"],
        commission=payload["commission"], other_fees=payload["other_fees"],
        timestamp=_parse_datetime(payload["timestamp"]),
    )

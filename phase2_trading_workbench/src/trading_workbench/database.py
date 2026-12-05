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
                    updated_at TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 0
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

                CREATE TABLE IF NOT EXISTS strategy_runner_states (
                    strategy_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    symbols TEXT NOT NULL,
                    last_run_at TEXT,
                    last_signal TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS strategy_state (
                    strategy_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    parameters TEXT NOT NULL,
                    symbols TEXT NOT NULL,
                    frequency TEXT NOT NULL,
                    last_processed_date TEXT,
                    last_run_at TEXT,
                    last_signals TEXT NOT NULL,
                    error TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_market_bars_symbol_timestamp
                    ON market_bars(symbol, timestamp);
                CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
                CREATE INDEX IF NOT EXISTS idx_fills_order ON fills(order_id);
                """
            )
            order_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(orders)")
            }
            if "version" not in order_columns:
                connection.execute(
                    "ALTER TABLE orders ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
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
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT client_order_id,payload,updated_at,version FROM orders WHERE order_id=?",
                (order.order_id,),
            ).fetchone()
            if existing is None:
                connection.execute(
                    "INSERT INTO orders "
                    "(order_id,client_order_id,payload,status,updated_at,version) "
                    "VALUES (?,?,?,?,?,0)",
                    (order.order_id, order.request.client_order_id, serialized,
                     order.status.value, _datetime(order.updated_at)),
                )
                return
            if existing["client_order_id"] != order.request.client_order_id:
                raise ValueError("order_id conflicts with a different client_order_id")
            if existing["payload"] == serialized:
                return
            updated_at = _datetime(order.updated_at)
            previous_payload = json.loads(existing["payload"])
            status_rank = {
                "new": 0, "submitted": 1, "partially_filled": 2,
                "filled": 3, "cancelled": 3, "rejected": 3,
            }
            state_advanced = (
                status_rank[order.status.value] > status_rank[previous_payload["status"]]
                or order.filled_quantity > previous_payload["filled_quantity"]
            )
            if not state_advanced and existing["updated_at"] > updated_at:
                raise ValueError("stale order update rejected by optimistic version check")
            result = connection.execute(
                "UPDATE orders SET payload=?,status=?,updated_at=?,version=version+1 "
                "WHERE order_id=? AND version=?",
                (serialized, order.status.value, updated_at,
                 order.order_id, existing["version"]),
            )
            if result.rowcount != 1:
                raise ValueError("concurrent order update detected; reload before retrying")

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

    def save_runner_state(
        self,
        strategy_id: str,
        status: str,
        parameters: Mapping[str, object],
        symbols: Sequence[str],
        last_run_at: datetime | None = None,
        last_signal: Mapping[str, object] | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO strategy_runner_states "
                "(strategy_id,status,parameters,symbols,last_run_at,last_signal,updated_at) "
                "VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(strategy_id) DO UPDATE SET "
                "status=excluded.status,parameters=excluded.parameters,symbols=excluded.symbols,"
                "last_run_at=excluded.last_run_at,last_signal=excluded.last_signal,"
                "updated_at=excluded.updated_at",
                (strategy_id, status, json.dumps(parameters, ensure_ascii=False, default=str),
                 json.dumps(list(symbols), ensure_ascii=False),
                 _datetime(last_run_at) if last_run_at else None,
                 json.dumps(last_signal or {}, ensure_ascii=False, default=str),
                 _datetime(datetime.now())),
            )

    def load_runner_state(self, strategy_id: str) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM strategy_runner_states WHERE strategy_id=?", (strategy_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "strategy_id": row["strategy_id"], "status": row["status"],
            "parameters": json.loads(row["parameters"]), "symbols": json.loads(row["symbols"]),
            "last_run_at": row["last_run_at"],
            "last_signal": json.loads(row["last_signal"] or "{}"),
        }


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

    def list_fills(self, limit: int = 100) -> tuple[Fill, ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM fills ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return tuple(_fill_from_payload(json.loads(row["payload"])) for row in rows)

    def list_strategy_runs(
        self,
        strategy_id: str | None = None,
        limit: int = 100,
    ) -> tuple[dict[str, object], ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self.connect() as connection:
            if strategy_id:
                rows = connection.execute(
                    "SELECT * FROM strategy_runs WHERE strategy_id=? ORDER BY id DESC LIMIT ?",
                    (strategy_id, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM strategy_runs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["detail"] = json.loads(item["detail"])
            result.append(item)
        return tuple(result)

    def list_account_snapshots(self, limit: int = 100) -> tuple[dict[str, object], ...]:
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT timestamp,payload FROM account_snapshots ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            payload = json.loads(row["payload"])
            result.append({"timestamp": row["timestamp"], **payload})
        return tuple(reversed(result))

    def market_data_status(self) -> dict[str, object]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS bars,COUNT(DISTINCT symbol) AS symbols,MAX(timestamp) AS latest "
                "FROM market_bars"
            ).fetchone()
        return {"bars": row["bars"], "symbols": row["symbols"], "latest_timestamp": row["latest"]}

    def backup(self, destination: str | Path) -> Path:
        target = Path(destination).resolve()
        if target == Path(self.database_path).resolve():
            raise ValueError("backup destination must differ from the live database")
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        source = sqlite3.connect(self.database_path, timeout=30)
        destination_connection = sqlite3.connect(str(temporary))
        try:
            source.backup(destination_connection)
            destination_connection.commit()
        finally:
            destination_connection.close()
            source.close()
        temporary.replace(target)
        return target

    def save_strategy_state(
        self,
        strategy_id: str,
        status: str,
        parameters: Mapping[str, object],
        symbols: Sequence[str],
        frequency: str,
        last_processed_date: str | None = None,
        last_run_at: datetime | None = None,
        last_signals: Mapping[str, object] | None = None,
        error: str | None = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO strategy_state "
                "(strategy_id,status,parameters,symbols,frequency,last_processed_date,last_run_at,last_signals,error,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(strategy_id) DO UPDATE SET "
                "status=excluded.status,parameters=excluded.parameters,symbols=excluded.symbols,"
                "frequency=excluded.frequency,last_processed_date=excluded.last_processed_date,"
                "last_run_at=excluded.last_run_at,last_signals=excluded.last_signals,error=excluded.error,"
                "updated_at=excluded.updated_at",
                (strategy_id, status, json.dumps(parameters, ensure_ascii=False, default=str),
                 json.dumps(list(symbols), ensure_ascii=False), frequency,
                 last_processed_date,
                 _datetime(last_run_at) if last_run_at is not None else None,
                 json.dumps(last_signals or {}, ensure_ascii=False, default=str), error,
                 _datetime(datetime.now()),),
            )

    def load_strategy_state(self, strategy_id: str) -> dict[str, object] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM strategy_state WHERE strategy_id=?", (strategy_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "strategy_id": row["strategy_id"], "status": row["status"],
            "parameters": json.loads(row["parameters"]), "symbols": json.loads(row["symbols"]),
            "frequency": row["frequency"], "last_processed_date": row["last_processed_date"],
            "last_run_at": row["last_run_at"], "last_signals": json.loads(row["last_signals"]),
            "error": row["error"],
        }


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

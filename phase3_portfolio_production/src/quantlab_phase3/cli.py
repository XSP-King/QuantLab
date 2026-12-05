from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import time

import numpy as np
import pandas as pd

from quantlab_phase3.adapters import RedisEventQueue, SQLAlchemyEventStore
from quantlab_phase3.api import create_app
from quantlab_phase3.backtest import BacktestConfig, run_backtest
from quantlab_phase3.events import Event, EventStore
from quantlab_phase3.ml import make_model
from quantlab_phase3.operations import SafetyController, configure_audit_logging
from quantlab_phase3.optimization import optimize_weights, shrink_covariance
from quantlab_phase3.strategies import MeanReversionStrategy, ModelRankingStrategy, MomentumStrategy, MultiFactorStrategy
from quantlab_phase3.validation import (
    cost_sensitivity,
    parameter_sensitivity,
    random_parameter_perturbations,
    segmented_backtest,
    stress_scenarios,
)


def synthetic_bars(seed: int = 17, sessions: int = 150, symbols: int = 8) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2022-01-03", periods=sessions, tz="UTC")
    rows = []
    for symbol_index in range(symbols):
        symbol = f"ASSET{symbol_index:02d}"
        prices = 30 * np.exp(np.cumsum(rng.normal(0.0004 + symbol_index * 0.00003, 0.012, sessions)))
        for date, close, volume in zip(dates, prices, rng.integers(30_000, 100_000, sessions)):
            rows.append({"timestamp": date, "symbol": symbol, "open": close * 0.998,
                         "high": close * 1.01, "low": close * 0.99, "close": close,
                         "volume": float(volume), "halted": False, "delisted": False})
    return pd.DataFrame(rows)


def run_demo(seed: int = 17) -> dict[str, object]:
    bars = synthetic_bars(seed=seed)
    strategies = {
        "momentum": MomentumStrategy(lookback=20, top_n=3),
        "mean_reversion": MeanReversionStrategy(lookback=5, top_n=3),
        "multi_factor": MultiFactorStrategy(momentum_window=20, top_n=3),
        "model_ranking": ModelRankingStrategy(lookback=60, top_n=3, random_state=seed),
    }
    backtests = {}
    for name, strategy in strategies.items():
        result = run_backtest(bars, strategy, BacktestConfig(initial_cash=100_000), seed=seed)
        backtests[name] = dict(result.metrics)
    closes = bars.pivot(index="timestamp", columns="symbol", values="close")
    returns = closes.pct_change().dropna()
    weights = optimize_weights(
        returns.mean().to_numpy() * 252, shrink_covariance(returns.to_numpy()),
        method="risk_parity", max_weight=0.25,
    )
    portfolio_weights = dict(zip(returns.columns, weights.tolist()))
    costs = cost_sensitivity(
        lambda multiplier: {"net_return": backtests["multi_factor"]["total_return"] -
                            multiplier * backtests["multi_factor"]["turnover"] * 0.001}
    )
    parameter_report = parameter_sensitivity(
        lambda values: {"total_return": backtests["momentum"]["total_return"] /
                        (1 + abs(values["lookback"] - 20) * 0.01)},
        {"lookback": (10.0, 20.0, 40.0)},
    )
    random_perturbations = random_parameter_perturbations(
        lambda values: {"score": backtests["multi_factor"]["total_return"] /
                        (1 + abs(values["rebalance"] - 1) * 0.1)},
        {"rebalance": 1.0}, trials=25, seed=seed,
    )
    segments = segmented_backtest(
        bars, lambda: MultiFactorStrategy(momentum_window=20, top_n=3),
        BacktestConfig(initial_cash=100_000), segments=3, seed=seed,
    )
    stresses = stress_scenarios(
        returns.tail(20), pd.Series(portfolio_weights),
        {"market_down_20": {symbol: -0.2 for symbol in returns.columns},
         "technology_down_30": {returns.columns[0]: -0.3}},
    )
    return {
        "seed": seed,
        "strategy_count": len(strategies),
        "strategies": backtests,
        "risk_parity_weights": portfolio_weights,
        "cost_sensitivity": costs,
        "parameter_sensitivity": parameter_report,
        "random_perturbations": random_perturbations,
        "segments": segments,
        "stress_scenarios": stresses,
        "warnings": [
            "Synthetic data only; backtest is educational and not an investment recommendation.",
            "The model strategy uses a chronological training window; the report is not a substitute for independent out-of-sample research.",
        ],
    }


def _create_store():
    database_url = os.getenv("QUANTLAB_DATABASE_URL")
    if database_url:
        return SQLAlchemyEventStore(database_url)
    path = os.getenv("QUANTLAB_EVENT_DB", "quantlab_phase3_events.db")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return EventStore(path)


def serve() -> None:
    import uvicorn

    configure_audit_logging(os.getenv("QUANTLAB_AUDIT_LOG", "logs/phase3-audit.jsonl"))
    store = _create_store()
    queue = RedisEventQueue(os.environ["QUANTLAB_REDIS_URL"]) if os.getenv("QUANTLAB_REDIS_URL") else None
    safety = SafetyController(float(os.getenv("QUANTLAB_MAX_DAILY_LOSS", "0.05")))
    uvicorn.run(
        create_app(store, safety, event_queue=queue),
        host=os.getenv("QUANTLAB_API_HOST", "127.0.0.1"),
        port=int(os.getenv("QUANTLAB_API_PORT", "8010")),
        timeout_keep_alive=5,
    )


def worker() -> None:
    queue = RedisEventQueue(os.environ["QUANTLAB_REDIS_URL"])
    logger = configure_audit_logging(os.getenv("QUANTLAB_AUDIT_LOG", "logs/phase3-audit.jsonl"))
    queue.recover_processing()
    while True:
        event = queue.consume(timeout=5)
        if event is None:
            continue
        try:
            logger.info("event_processed", extra={
                "event_id": event["event_id"], "action": event["event_type"],
                "strategy_id": event["aggregate_id"], "data_version": event["schema_version"],
                "detail": event["idempotency_key"],
            })
            queue.acknowledge(event)
        except Exception:
            queue.requeue(event)
            raise


def main() -> int:
    parser = argparse.ArgumentParser(description="QuantLab Phase 3 research and event-driven backtest")
    parser.add_argument("command", choices=("demo", "serve", "worker"))
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.command == "demo":
        report = run_demo(args.seed)
        text = json.dumps(report, indent=2, sort_keys=True, default=str)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(text + "\n", encoding="utf-8")
        else:
            print(text)
        return 0
    if args.command == "serve":
        serve()
        return 0
    worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

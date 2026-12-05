from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

import numpy as np
import pandas as pd
import pytest

from quantlab_phase3.adapters import SQLAlchemyEventStore
from quantlab_phase3.api import create_app
from quantlab_phase3.backtest import BacktestConfig, CostModel, run_backtest
from quantlab_phase3.events import Event, EventBus, EventStore
from quantlab_phase3.factors import build_factor_scores, point_in_time_fundamentals
from quantlab_phase3.ml import population_stability_index, purged_kfold_splits, walk_forward_splits
from quantlab_phase3.operations import SafetyController, SQLiteDisasterRecovery
from quantlab_phase3.optimization import optimize_weights, shrink_covariance
from quantlab_phase3.portfolio import analyze_portfolio, target_weights
from quantlab_phase3.strategies import MeanReversionStrategy, ModelRankingStrategy, MomentumStrategy, MultiFactorStrategy
from quantlab_phase3.validation import (
    cost_sensitivity,
    parameter_sensitivity,
    random_parameter_perturbations,
    segmented_backtest,
    stress_scenarios,
)
from quantlab_phase3.cli import run_demo


def test_target_weights_and_portfolio_metrics():
    scores = pd.Series({"A": 10.0, "B": 2.0, "C": 1.0})
    weights = target_weights(scores, "factor", max_weight=0.5)
    assert weights.sum() == pytest.approx(1.0)
    assert weights.max() <= 0.5 + 1e-10
    with pytest.raises(ValueError):
        target_weights(scores, "equal", max_weight=0.2)

    returns = pd.DataFrame({"A": [0.01, -0.02, 0.03], "B": [0.0, 0.01, 0.01]})
    daily_weights = pd.DataFrame([[0.5, 0.5]] * 3, columns=["A", "B"])
    report = analyze_portfolio(daily_weights, returns, pd.Series([0.0, 0.0, 0.01]), {"A": "Tech", "B": "Finance"})
    assert report["periods"] == 3
    assert "tracking_error" in report
    assert report["sector_exposure"]["Tech"] == pytest.approx(0.5)


def test_point_in_time_fundamentals_excludes_unpublished_rows():
    data = pd.DataFrame([
        {"symbol": "A", "published_at": "2024-01-01", "roe": 0.1},
        {"symbol": "A", "published_at": "2024-04-20", "roe": 0.2},
        {"symbol": "B", "published_at": "2024-05-01", "roe": 0.3},
    ])
    visible = point_in_time_fundamentals(data, "2024-04-30")
    assert visible.loc["A", "roe"] == 0.2
    assert "B" not in visible.index


def test_factor_scoring_and_sector_neutrality():
    factor = pd.DataFrame([[1, 2, 8, 9]], columns=["A", "B", "C", "D"], index=["2024-01-01"])
    sector = pd.Series({"A": "X", "B": "X", "C": "Y", "D": "Y"})
    scores = build_factor_scores({"value": factor}, sectors=sector, neutralize_sector=True)
    assert scores.notna().all().all()
    assert scores.loc["2024-01-01"].groupby(sector).mean().abs().max() < 1e-10


def test_optimization_modes_caps_and_turnover():
    returns = np.array([[0.02, 0.01, -0.01], [0.01, 0.02, 0.0], [-0.01, 0.0, 0.03]] * 10)
    cov = shrink_covariance(returns)
    for mode in ("equal", "min_variance", "risk_parity", "max_sharpe"):
        weights = optimize_weights(np.array([0.12, 0.08, 0.04]), cov, mode, max_weight=0.6)
        assert weights.sum() == pytest.approx(1.0, abs=1e-8)
        assert weights.min() >= 0
        assert weights.max() <= 0.6 + 1e-8
    capped = optimize_weights(np.array([0.2, 0.1]), np.eye(2), "max_sharpe", previous_weights=np.array([0.5, 0.5]), max_turnover=0.05)
    assert np.abs(capped - np.array([0.5, 0.5])).sum() / 2 <= 0.05 + 1e-8
    industry_capped = optimize_weights(
        np.array([0.3, 0.2, 0.1, 0.05]), np.eye(4), "max_sharpe",
        max_weight=0.5, group_by=("tech", "tech", "finance", "finance"),
        group_max={"tech": 0.4},
    )
    assert industry_capped[:2].sum() <= 0.4 + 1e-7


def test_walk_forward_and_purged_splits_remove_overlapping_labels():
    dates = pd.Series(pd.date_range("2024-01-01", periods=30, freq="D", tz="UTC"))
    ends = dates + pd.Timedelta(days=3)
    splits = list(walk_forward_splits(dates, n_splits=3, test_size=5, label_end=ends))
    for split in splits:
        assert max(ends.iloc[split.train]) < min(dates.iloc[split.test])
    purged = list(purged_kfold_splits(dates, n_splits=3, label_end=ends, embargo="2D"))
    assert purged
    for split in purged:
        test_start, test_end = dates.iloc[split.test].min(), dates.iloc[split.test].max()
        for index in split.train:
            is_prior = dates.iloc[index] < test_start
            if is_prior:
                assert ends.iloc[index] < test_start
            else:
                assert dates.iloc[index] > test_end + pd.Timedelta("2D")
    panel_dates = pd.Series(pd.date_range("2024-01-01", periods=12, freq="D", tz="UTC").repeat(3))
    panel_ends = panel_dates + pd.Timedelta(days=1)
    for split in walk_forward_splits(panel_dates, n_splits=2, test_size=2, label_end=panel_ends):
        test_times = set(panel_dates.iloc[split.test])
        for date in test_times:
            assert (panel_dates == date).sum() == (panel_dates.iloc[split.test] == date).sum()


def test_psi_and_sensitivity_tools():
    assert population_stability_index(np.arange(100), np.arange(100)) < 1e-8
    assert population_stability_index(np.arange(100), np.arange(100) + 30) > 0.1
    report = parameter_sensitivity(lambda p: {"score": p["window"] / 10}, {"window": (5, 10)})
    assert len(report["window"]) == 2
    costs = cost_sensitivity(lambda m: {"return": 0.1 - m * 0.01}, (0.5, 1, 2))
    assert costs[-1]["return"] < costs[0]["return"]
    perturbations = random_parameter_perturbations(lambda p: {"score": p["x"]}, {"x": 1}, trials=5, seed=1)
    assert perturbations == random_parameter_perturbations(lambda p: {"score": p["x"]}, {"x": 1}, trials=5, seed=1)
    stress = stress_scenarios(pd.DataFrame({"A": [0.01], "B": [-0.01]}), pd.Series({"A": 0.5, "B": 0.5}), {"crash": {"A": -0.2}})
    assert stress[0]["portfolio_return"] == pytest.approx(-0.1)


def _bars(prices, *, volumes=None, **extra):
    dates = pd.date_range("2024-01-01", periods=len(prices), freq="B", tz="UTC")
    volumes = volumes or [100_000] * len(prices)
    return pd.DataFrame([
        {"timestamp": date, "symbol": "A", "open": price, "high": price * 1.02,
         "low": price * 0.98, "close": price, "volume": volumes[i], **{
             key: value[i] if isinstance(value, list) else value for key, value in extra.items()
         }}
        for i, (date, price) in enumerate(zip(dates, prices))
    ])


def test_backtest_executes_next_bar_and_reproduces_with_costs():
    bars = _bars([10, 11, 12, 13])
    strategy = lambda history: {"A": 0.5}
    config = BacktestConfig(initial_cash=100_000, cost_model=CostModel(minimum_commission=0))
    result = run_backtest(bars, strategy, config, seed=10)
    repeated = run_backtest(bars, strategy, config, seed=10)
    assert not result.trades.empty
    assert result.trades.iloc[0]["timestamp"] == bars.iloc[1]["timestamp"]
    assert result.trades.iloc[0]["price"] > 11
    pd.testing.assert_series_equal(result.equity_curve, repeated.equity_curve)
    assert result.metrics["trade_count"] >= 1


def test_backtest_limit_halt_partial_fill_and_expiry():
    bars = _bars([10, 10.2, 10.1, 10.0], volumes=[100_000, 500, 500, 500])
    config = BacktestConfig(initial_cash=50_000, max_participation=0.5, lot_size=100,
                            max_pending_sessions=3, cost_model=CostModel(minimum_commission=0))
    calls = 0
    def strategy(history):
        nonlocal calls
        calls += 1
        return {"A": {"weight": 0.5, "limit_price": 10.5}} if calls == 1 else {}
    result = run_backtest(bars, strategy, config)
    assert len(result.trades) == 3
    assert result.trades.iloc[0]["timestamp"] == bars.iloc[1]["timestamp"]
    assert all(result.trades["price"] <= 10.5)

    expensive = _bars([10, 11, 11, 11])
    result = run_backtest(expensive, lambda history: {"A": {"weight": 0.5, "limit_price": 10.5}}, config)
    assert result.trades.empty
    assert "limit_not_marketable" in set(result.order_log["status"])

    halted = _bars([10, 10, 10], halted=[False, True, False])
    result = run_backtest(halted, lambda history: {"A": 0.5}, config)
    assert len(result.trades) == 1
    assert result.trades.iloc[0]["timestamp"] == halted.iloc[2]["timestamp"]
    assert "halted_or_no_volume" in set(result.order_log["status"])


def test_corporate_actions_adjust_quantity_and_credit_dividend():
    bars = _bars([10, 10, 5, 5, 5])
    actions = pd.DataFrame([{
        "timestamp": bars.iloc[2]["timestamp"], "symbol": "A",
        "split_ratio": 2.0, "cash_dividend": 0.25,
    }])
    result = run_backtest(bars, lambda history: {"A": 0.5}, BacktestConfig(initial_cash=100_000), corporate_actions=actions)
    assert result.final_positions["A"] > 0
    assert result.final_cash > 0


def test_event_store_idempotency_replay_snapshot_and_backup(tmp_path):
    path = tmp_path / "events.db"
    store = EventStore(path)
    calls = []
    bus = EventBus(store)
    bus.subscribe("bar", lambda event: calls.append(event["event_id"]))
    first = Event.create("bar", "A", {"close": 10.0}, "bar:A:1")
    sequence, inserted = bus.publish(first)
    assert inserted
    assert bus.publish(Event.create("bar", "A", {"close": 10.0}, "bar:A:1")) == (sequence, False)
    assert len(calls) == 1
    with pytest.raises(ValueError):
        store.append(Event.create("bar", "A", {"close": 11.0}, "bar:A:1"))
    second_sequence, _ = store.append(Event.create("bar", "A", {"close": 12.0}, "bar:A:2"))
    store.save_snapshot("A", sequence, {"count": 1})
    state, restored_at = store.restore("A", lambda s, e: {"count": s.get("count", 0) + 1}, {})
    assert state == {"count": 2}
    assert restored_at == second_sequence
    backup = SQLiteDisasterRecovery(path).backup(tmp_path / "backup.db")
    assert SQLiteDisasterRecovery.verify(backup)


def test_late_event_invalidates_snapshot_and_replays_in_event_time_order(tmp_path):
    store = EventStore(tmp_path / "late.db")
    first, _ = store.append(Event.create("count", "A", {"n": 1}, "earlier", datetime(2024, 1, 1, tzinfo=timezone.utc)))
    store.save_snapshot("A", first, {"total": 1})
    store.append(Event.create("count", "A", {"n": 3}, "later", datetime(2024, 1, 3, tzinfo=timezone.utc)))
    store.append(Event.create("count", "A", {"n": 2}, "middle-late", datetime(2024, 1, 2, tzinfo=timezone.utc)))
    state, restored_at = store.restore("A", lambda s, e: {"total": s.get("total", 0) + e["payload"]["n"]})
    assert state == {"total": 6}
    assert restored_at == first + 2


def test_sqlalchemy_event_store_is_idempotent_and_restorable(tmp_path):
    from sqlalchemy.engine import URL
    store = SQLAlchemyEventStore(URL.create("sqlite", database=str(tmp_path / "sql-events.db")).render_as_string(hide_password=False))
    event = Event.create("fill", "portfolio", {"quantity": 100}, "fill:1")
    sequence, inserted = store.append(event)
    assert inserted
    assert store.append(Event.create("fill", "portfolio", {"quantity": 100}, "fill:1")) == (sequence, False)
    state, _ = store.restore("portfolio", lambda old, record: {"quantity": record["payload"]["quantity"]}, {})
    assert state == {"quantity": 100}
    store.close()


def test_safety_controller_stops_and_cancels_with_drawdown_protection():
    stopped, cancelled = [], []
    safety = SafetyController(max_daily_loss=0.05, max_drawdown=0.1)
    safety.register_strategy(lambda: stopped.append(True))
    safety.register_cancel_all(lambda: cancelled.append(True) or 3)
    safety.check_equity(100)
    result = safety.check_equity(90)
    assert result["stopped"] is True
    assert result["cancelled"] == 3
    assert stopped and cancelled
    with pytest.raises(PermissionError):
        safety.resume()
    safety.resume(explicit_confirmation=True)
    assert safety.running


def test_api_auth_event_idempotency_stop_and_metrics(tmp_path):
    from fastapi.testclient import TestClient

    store = EventStore(tmp_path / "api.db")
    safety = SafetyController(max_daily_loss=0.1)
    client = TestClient(create_app(store, safety, api_key="test-key"))
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/operations/state").status_code == 401
    headers = {"Authorization": "Bearer test-key"}
    payload = {"event_type": "bar", "aggregate_id": "AAA", "idempotency_key": "bar:1", "payload": {"close": 10}}
    first = client.post("/events", json=payload, headers=headers)
    assert first.status_code == 200 and first.json()["inserted"]
    retry = client.post("/events", json=payload, headers=headers)
    assert retry.status_code == 200 and not retry.json()["inserted"]
    late = {**payload, "idempotency_key": "bar:older", "occurred_at": "2020-01-01T00:00:00Z"}
    assert client.post("/events", json=late, headers=headers).json()["out_of_order"]
    assert len(client.get("/events/AAA", headers=headers).json()) == 2
    assert client.get("/metrics").status_code == 200
    assert client.post("/operations/cancel-all", json={"confirmed": False}, headers=headers).status_code == 400
    assert client.post("/operations/cancel-all", json={"confirmed": True}, headers=headers).json()["cancelled"] == 0
    stopped = client.post("/operations/emergency-stop", json={"reason": "test"}, headers=headers)
    assert stopped.json()["stopped"]


def test_demo_acceptance_has_four_strategies_and_sensitivity_report():
    report = run_demo(seed=9)
    assert report["strategy_count"] >= 3
    assert {"momentum", "mean_reversion", "multi_factor", "model_ranking"} <= set(report["strategies"])
    assert len(report["cost_sensitivity"]) >= 3
    assert report["stress_scenarios"]
    assert len(report["segments"]) == 3
    assert len(report["random_perturbations"]) == 25


def test_strategy_suite_and_ml_model_contract():
    dates = pd.date_range("2023-01-01", periods=65, freq="B", tz="UTC")
    rows = []
    for asset, drift in (("A", 0.001), ("B", -0.0002), ("C", 0.0005), ("D", 0.0002)):
        values = 10 * np.exp(np.cumsum(np.full(len(dates), drift)))
        for date, close, volume in zip(dates, values, np.full(len(dates), 10_000)):
            rows.append({"timestamp": date, "symbol": asset, "close": close, "volume": volume})
    history = pd.DataFrame(rows)
    assert isinstance(MomentumStrategy()(history), dict)
    assert isinstance(MeanReversionStrategy()(history), dict)
    assert isinstance(MultiFactorStrategy()(history), dict)
    model_targets = ModelRankingStrategy(lookback=30, top_n=2)(history)
    assert isinstance(model_targets, dict)
    assert len(model_targets) <= 2

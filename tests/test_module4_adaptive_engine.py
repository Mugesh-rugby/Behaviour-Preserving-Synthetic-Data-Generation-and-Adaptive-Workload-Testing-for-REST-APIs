from __future__ import annotations

import math
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph
from app.module4_adaptive_engine.adaptive_controller import _RateLimitedClient
from app.module4_adaptive_engine.config import RewardWeights, StopConditions, WorkloadConfig
from app.module4_adaptive_engine.pipeline import run_fixed_vs_adaptive_experiment
from app.module4_adaptive_engine.reward_calculator import calculate_reward
from app.module4_adaptive_engine.ucb1 import UCB1Bandit
from app.module4_adaptive_engine.workload_actions import default_workload_arms
from app.module4_adaptive_engine.fixed_runner import run_fixed_workload
from app.module4_adaptive_engine.adaptive_runner import run_adaptive_workload
from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app


def _make_client_factory(app):
    def factory() -> ApiClient:
        return ApiClient(client=TestClient(app, base_url="http://test"))

    return factory


def test_ucb1_explores_all_arms_first_and_never_divides_by_zero():
    bandit = UCB1Bandit(["a", "b", "c"], exploration_c=1.414)
    seen = []
    for reward in (0.2, 0.8, 0.5):
        rec = bandit.select_arm()
        assert rec.reason == "initial_exploration"
        assert rec.ucb1_score is None
        seen.append(rec.arm_id)
        bandit.update(rec, reward)
    assert seen == ["a", "b", "c"]

    rec4 = bandit.select_arm()
    assert rec4.reason == "ucb1_max"
    expected_bonus = 1.414 * math.sqrt(math.log(3) / 1)
    assert rec4.arm_id == "b"
    assert rec4.ucb1_score == pytest.approx(0.8 + expected_bonus)


def test_reward_calculator_separates_4xx_5xx_and_timeouts():
    weights = RewardWeights()
    zero = calculate_reward(
        throughput_rps=0.0, p95_latency_ms=0.0, total_requests=0,
        http_4xx=0, http_5xx=0, timeouts=0, connection_errors=0,
        concurrent_users=1, weights=weights, latency_target_ms=100.0,
        max_rps=10.0, max_concurrency=4,
    )
    assert zero.reward == 0.0

    r_4xx = calculate_reward(
        throughput_rps=8.0, p95_latency_ms=50.0, total_requests=10,
        http_4xx=2, http_5xx=0, timeouts=0, connection_errors=0,
        concurrent_users=2, weights=weights, latency_target_ms=100.0,
        max_rps=10.0, max_concurrency=4,
    )
    r_5xx = calculate_reward(
        throughput_rps=8.0, p95_latency_ms=50.0, total_requests=10,
        http_4xx=0, http_5xx=2, timeouts=0, connection_errors=0,
        concurrent_users=2, weights=weights, latency_target_ms=100.0,
        max_rps=10.0, max_concurrency=4,
    )
    r_timeout = calculate_reward(
        throughput_rps=8.0, p95_latency_ms=50.0, total_requests=10,
        http_4xx=0, http_5xx=0, timeouts=2, connection_errors=0,
        concurrent_users=2, weights=weights, latency_target_ms=100.0,
        max_rps=10.0, max_concurrency=4,
    )
    assert r_4xx.reward > r_5xx.reward > r_timeout.reward
    assert r_4xx.client_4xx_penalty > 0 and r_4xx.server_5xx_penalty == 0
    assert r_5xx.server_5xx_penalty > 0 and r_5xx.timeout_penalty == 0
    assert r_timeout.timeout_penalty > 0


def test_external_api_requires_explicit_authorization(module1_result):
    graph = build_dependency_graph(module1_result)
    config = WorkloadConfig(
        base_url="http://example.invalid",
        target_mode="external_api",
        authorized=False,
    )
    with pytest.raises(PermissionError, match="authorized"):
        run_fixed_workload(module1_result, graph, config)
    with pytest.raises(PermissionError, match="authorized"):
        run_adaptive_workload(module1_result, graph, config)


def test_safety_bounds_reject_uncontrolled_load():
    with pytest.raises(ValueError, match="virtual_users"):
        WorkloadConfig(base_url="http://test", virtual_users=100)
    with pytest.raises(ValueError, match="max_concurrency"):
        WorkloadConfig(base_url="http://test", max_concurrency=50)
    with pytest.raises(ValueError, match="max_rps"):
        WorkloadConfig(base_url="http://test", max_rps=500.0)


def test_delete_is_blocked_unless_explicitly_opted_in():
    from app.module3_behaviour_engine.request_builder import PreparedRequest

    class DummyClient:
        called = False

        def send(self, op, prepared):
            self.called = True
            return None, None

        def close(self):
            pass

    dummy = DummyClient()
    wrapped = _RateLimitedClient(dummy, rps_limit=10.0, allow_destructive=False)  # type: ignore[arg-type]
    result, _ = wrapped.send("DELETE /cart/items/{id}", PreparedRequest(method="DELETE", url="/cart/items/1"))
    assert not dummy.called
    assert result.sent is False
    assert result.error_type == "destructive_blocked"


def test_fixed_vs_adaptive_experiment_end_to_end_and_outputs(
    tmp_path: Path,
    module1_result,
    small_dataset_source,
):
    app = create_app()
    config = WorkloadConfig.from_profile(
        base_url="http://test",
        profile="low",
        api_key=VALID_API_KEY,
        target_mode="demo_reference_api",
        max_intervals=6,
        duration_seconds=30.0,
        max_rps=50.0,
        think_time_max_seconds=0.0,
        seed=42,
        output_dir=tmp_path / "m4_out",
    )
    intervals_seen = []

    exp = run_fixed_vs_adaptive_experiment(
        module1_result,
        config,
        dataset=small_dataset_source,
        client_factory=_make_client_factory(app),
        on_interval=lambda m, strategy: intervals_seen.append((strategy, m.interval_index)),
        write_reports=True,
    )

    assert exp.fixed.summary["total_requests"] > 0
    assert exp.adaptive.summary["total_requests"] > 0
    assert len(exp.adaptive.ucb1_selections) == 6
    # First 5 steps explore every arm once; step 6 uses ucb1_max
    assert [s["reason"] for s in exp.adaptive.ucb1_selections[:5]] == ["initial_exploration"] * 5
    assert exp.adaptive.ucb1_selections[5]["reason"] == "ucb1_max"
    assert len(intervals_seen) == 12
    # Secret must never appear in serialized config
    assert "api_key" not in exp.adaptive.config
    assert exp.adaptive.config["api_key_configured"] is True

    expected_files = [
        "adaptive_execution_results.json",
        "workload_history.csv",
        "ucb1_selection_history.json",
        "performance_metrics.json",
        "fixed_vs_adaptive_comparison.json",
        "module4_report.md",
    ]
    for name in expected_files:
        assert (config.output_dir / name).is_file()


def test_adaptive_runner_respects_cancellation_event(module1_result, small_dataset_source):
    app = create_app()
    graph = build_dependency_graph(module1_result)
    cancel = threading.Event()
    cancel.set()
    config = WorkloadConfig.from_profile(
        base_url="http://test",
        profile="baseline",
        api_key=VALID_API_KEY,
        target_mode="demo_reference_api",
    )
    res = run_adaptive_workload(
        module1_result,
        graph,
        config,
        dataset=small_dataset_source,
        client_factory=_make_client_factory(app),
        cancel_event=cancel,
    )
    assert res.stop_reason == "cancelled_by_user"
    assert res.summary["intervals_executed"] == 0


def test_adaptive_runner_stops_on_error_rate_threshold(module1_result, small_dataset_source):
    app = create_app()
    graph = build_dependency_graph(module1_result)
    config = WorkloadConfig.from_profile(
        base_url="http://test",
        profile="low",
        api_key="wrong-key",
        target_mode="demo_reference_api",
        max_intervals=6,
        think_time_max_seconds=0.0,
        stop_conditions=StopConditions(max_error_rate=0.1, max_consecutive_high_error_intervals=1),
    )
    res = run_adaptive_workload(
        module1_result,
        graph,
        config,
        dataset=small_dataset_source,
        client_factory=_make_client_factory(app),
    )
    assert res.stop_reason.startswith("error_rate_threshold_exceeded")
    assert res.summary["intervals_executed"] == 1


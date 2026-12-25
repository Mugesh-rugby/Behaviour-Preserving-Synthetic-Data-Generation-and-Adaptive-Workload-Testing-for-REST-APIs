"""Adaptive UCB1 workload runner consuming real performance feedback per interval."""
from __future__ import annotations

import dataclasses
import random
import threading
import time

from app.models.api_models import AnalysisResult
from app.module3_behaviour_engine.dependency_processor import DependencyGraph
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module3_behaviour_engine.models import WorkflowExecutionResult
from app.module4_adaptive_engine.adaptive_controller import (
    ClientFactory,
    IntervalCallback,
    ThreadSafeRecordSelector,
    build_simulation_config,
    default_client_factory,
    execute_arm_interval,
    should_stop,
)
from app.module4_adaptive_engine.config import WorkloadConfig
from app.module4_adaptive_engine.fixed_runner import WorkloadRunResult
from app.module4_adaptive_engine.performance_monitor import (
    IntervalMetrics,
    aggregate_interval_metrics,
    aggregate_run_metrics,
)
from app.module4_adaptive_engine.reward_calculator import calculate_reward
from app.module4_adaptive_engine.ucb1 import UCB1Bandit
from app.module4_adaptive_engine.workload_actions import WorkloadArm, default_workload_arms


def run_adaptive_workload(
    result: AnalysisResult,
    graph: DependencyGraph,
    config: WorkloadConfig,
    dataset: DatasetSource | None = None,
    *,
    arms: list[WorkloadArm] | None = None,
    client_factory: ClientFactory | None = None,
    cancel_event: threading.Event | None = None,
    on_interval: IntervalCallback | None = None,
    record_selector: ThreadSafeRecordSelector | None = None,
) -> WorkloadRunResult:
    """Execute bounded intervals, adapting workload arm selection with UCB1."""
    if config.target_mode == "external_api" and not config.authorized:
        raise PermissionError("External API workload testing requires explicit authorization (authorized=True).")

    factory = client_factory or default_client_factory(config)
    sim_config = build_simulation_config(config)
    selector = record_selector or ThreadSafeRecordSelector(DatasetRecordSelector(dataset, config.seed))
    rng = random.Random(config.seed)
    active_arms = arms or default_workload_arms(config)
    arm_by_id = {arm.arm_id: arm for arm in active_arms}
    bandit = UCB1Bandit([arm.arm_id for arm in active_arms], exploration_c=config.ucb1_exploration_c)

    run_start = time.perf_counter()
    intervals: list[IntervalMetrics] = []
    all_executions: list[WorkflowExecutionResult] = []
    reward_breakdowns: list[dict[str, object]] = []
    consecutive_high_error = 0
    stop_reason = "completed_max_intervals"

    for idx in range(config.max_intervals):
        if cancel_event is not None and cancel_event.is_set():
            stop_reason = "cancelled_by_user"
            break
        if time.perf_counter() - run_start >= config.duration_seconds:
            stop_reason = "completed_duration_limit"
            break

        selection = bandit.select_arm()
        arm = arm_by_id[selection.arm_id]
        executions, interval_elapsed = execute_arm_interval(
            result=result,
            graph=graph,
            sim_config=sim_config,
            workload_config=config,
            arm=arm,
            dataset=dataset,
            client_factory=factory,
            interval_index=idx,
            rng=rng,
            record_selector=selector,
            cancel_event=cancel_event,
        )
        total_elapsed = time.perf_counter() - run_start
        metrics = aggregate_interval_metrics(
            executions,
            interval_index=idx,
            arm_id=arm.arm_id,
            elapsed_seconds=total_elapsed,
            interval_duration_seconds=max(interval_elapsed, 0.001),
            concurrent_users=arm.concurrency,
        )
        reward = calculate_reward(
            throughput_rps=metrics.throughput_rps,
            p95_latency_ms=metrics.p95_response_time_ms,
            total_requests=metrics.total_requests,
            http_4xx=metrics.http_4xx,
            http_5xx=metrics.http_5xx,
            timeouts=metrics.timeouts,
            connection_errors=metrics.connection_errors,
            concurrent_users=metrics.concurrent_users,
            weights=config.reward_weights,
            latency_target_ms=config.latency_target_ms,
            max_rps=config.max_rps,
            max_concurrency=config.max_concurrency,
        )
        metrics.reward = reward.reward
        metrics.ucb1_score = round(selection.ucb1_score, 6) if selection.ucb1_score is not None else None
        bandit.update(selection, reward.reward)

        intervals.append(metrics)
        all_executions.extend(executions)
        reward_breakdowns.append({"interval_index": idx, "arm_id": arm.arm_id, **reward.__dict__})

        if on_interval is not None:
            on_interval(metrics, "adaptive_ucb1")

        stop, consecutive_high_error, reason = should_stop(metrics, config, consecutive_high_error)
        if stop and reason is not None:
            stop_reason = reason
            break

    total_duration = time.perf_counter() - run_start
    return WorkloadRunResult(
        strategy="adaptive_ucb1",
        config=config.to_safe_dict(),
        intervals=intervals,
        executions=all_executions,
        summary=aggregate_run_metrics(intervals, all_executions, total_duration),
        ucb1_selections=[dataclasses.asdict(record) for record in bandit.history],
        ucb1_arm_summary=bandit.summary(),
        reward_breakdowns=reward_breakdowns,
        stop_reason=stop_reason,
    )

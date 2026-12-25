"""Aggregate real interval-level performance feedback from Module 3 workflow runs."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.module3_behaviour_engine.models import WorkflowExecutionResult


@dataclass
class IntervalMetrics:
    interval_index: int
    arm_id: str
    elapsed_seconds: float
    interval_duration_seconds: float
    concurrent_users: int
    workflows_executed: int = 0
    workflows_completed: int = 0
    workflows_abandoned: int = 0
    workflows_failed: int = 0
    total_requests: int = 0
    successful_requests: int = 0
    failed_requests: int = 0
    http_4xx: int = 0
    http_5xx: int = 0
    timeouts: int = 0
    connection_errors: int = 0
    other_errors: int = 0
    error_rate: float = 0.0
    rps: float = 0.0
    throughput_rps: float = 0.0
    response_time_observations: int = 0
    avg_response_time_ms: float = 0.0
    median_response_time_ms: float = 0.0
    p90_response_time_ms: float = 0.0
    p95_response_time_ms: float = 0.0
    p99_response_time_ms: float = 0.0
    min_response_time_ms: float = 0.0
    max_response_time_ms: float = 0.0
    stddev_response_time_ms: float = 0.0
    status_code_distribution: dict[str, int] = field(default_factory=dict)
    reward: float = 0.0
    ucb1_score: float | None = None
    persona_counts: dict[str, int] = field(default_factory=dict)


def _compute_latency_stats(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {
            "count": 0,
            "mean": 0.0,
            "median": 0.0,
            "p90": 0.0,
            "p95": 0.0,
            "p99": 0.0,
            "minimum": 0.0,
            "maximum": 0.0,
            "stddev": 0.0,
        }
    samples = np.asarray(values, dtype=float)
    p50, p90, p95, p99 = np.percentile(samples, [50, 90, 95, 99], method="linear")
    return {
        "count": int(samples.size),
        "mean": float(np.mean(samples)),
        "median": float(p50),
        "p90": float(p90),
        "p95": float(p95),
        "p99": float(p99),
        "minimum": float(np.min(samples)),
        "maximum": float(np.max(samples)),
        "stddev": float(np.std(samples, ddof=0)),
    }


def aggregate_interval_metrics(
    executions: list[WorkflowExecutionResult],
    *,
    interval_index: int,
    arm_id: str,
    elapsed_seconds: float,
    interval_duration_seconds: float,
    concurrent_users: int,
) -> IntervalMetrics:
    """Compute interval metrics strictly from real observed HTTP responses."""
    metrics = IntervalMetrics(
        interval_index=interval_index,
        arm_id=arm_id,
        elapsed_seconds=round(elapsed_seconds, 4),
        interval_duration_seconds=round(max(interval_duration_seconds, 1e-6), 4),
        concurrent_users=concurrent_users,
        workflows_executed=len(executions),
    )
    durations: list[float] = []

    for execution in executions:
        metrics.persona_counts[execution.persona_name] = (
            metrics.persona_counts.get(execution.persona_name, 0) + 1
        )
        if execution.completed:
            metrics.workflows_completed += 1
        if execution.abandoned:
            metrics.workflows_abandoned += 1
        if execution.failed:
            metrics.workflows_failed += 1

        for req in execution.request_results:
            if not req.sent:
                continue
            metrics.total_requests += 1
            durations.append(req.response_time_ms)
            status_key = str(req.status_code) if req.status_code is not None else (req.error_type or "no_response")
            metrics.status_code_distribution[status_key] = (
                metrics.status_code_distribution.get(status_key, 0) + 1
            )
            if req.status_code is not None and 200 <= req.status_code < 400:
                metrics.successful_requests += 1
            else:
                metrics.failed_requests += 1
                if req.error_type == "timeout":
                    metrics.timeouts += 1
                elif req.error_type == "connection_error":
                    metrics.connection_errors += 1
                elif req.status_code is not None and 400 <= req.status_code < 500:
                    metrics.http_4xx += 1
                elif req.status_code is not None and 500 <= req.status_code < 600:
                    metrics.http_5xx += 1
                else:
                    metrics.other_errors += 1

    safe_duration = max(interval_duration_seconds, 1e-6)
    metrics.rps = round(metrics.total_requests / safe_duration, 4)
    metrics.throughput_rps = round(metrics.successful_requests / safe_duration, 4)
    metrics.error_rate = round(
        metrics.failed_requests / metrics.total_requests if metrics.total_requests else 0.0, 6
    )

    stats = _compute_latency_stats(durations)
    metrics.response_time_observations = int(stats["count"])
    metrics.avg_response_time_ms = round(float(stats["mean"]), 4)
    metrics.median_response_time_ms = round(float(stats["median"]), 4)
    metrics.p90_response_time_ms = round(float(stats["p90"]), 4)
    metrics.p95_response_time_ms = round(float(stats["p95"]), 4)
    metrics.p99_response_time_ms = round(float(stats["p99"]), 4)
    metrics.min_response_time_ms = round(float(stats["minimum"]), 4)
    metrics.max_response_time_ms = round(float(stats["maximum"]), 4)
    metrics.stddev_response_time_ms = round(float(stats["stddev"]), 4)
    return metrics


def aggregate_run_metrics(
    intervals: list[IntervalMetrics],
    all_executions: list[WorkflowExecutionResult],
    total_duration_seconds: float,
) -> dict[str, object]:
    """Aggregate overall run statistics from raw request durations (never averaging percentiles)."""
    raw_durations: list[float] = []
    status_distribution: dict[str, int] = {}
    total_requests = successful = failed = http_4xx = http_5xx = timeouts = conn_errors = other_errors = 0
    wf_completed = wf_abandoned = wf_failed = 0
    persona_counts: dict[str, int] = {}

    for execution in all_executions:
        persona_counts[execution.persona_name] = persona_counts.get(execution.persona_name, 0) + 1
        if execution.completed:
            wf_completed += 1
        if execution.abandoned:
            wf_abandoned += 1
        if execution.failed:
            wf_failed += 1
        for req in execution.request_results:
            if not req.sent:
                continue
            total_requests += 1
            raw_durations.append(req.response_time_ms)
            status_key = str(req.status_code) if req.status_code is not None else (req.error_type or "no_response")
            status_distribution[status_key] = status_distribution.get(status_key, 0) + 1
            if req.status_code is not None and 200 <= req.status_code < 400:
                successful += 1
            else:
                failed += 1
                if req.error_type == "timeout":
                    timeouts += 1
                elif req.error_type == "connection_error":
                    conn_errors += 1
                elif req.status_code is not None and 400 <= req.status_code < 500:
                    http_4xx += 1
                elif req.status_code is not None and 500 <= req.status_code < 600:
                    http_5xx += 1
                else:
                    other_errors += 1

    latency = _compute_latency_stats(raw_durations)
    safe_duration = max(total_duration_seconds, 1e-6)
    return {
        "intervals_executed": len(intervals),
        "total_duration_seconds": round(total_duration_seconds, 4),
        "workflows_executed": len(all_executions),
        "workflows_completed": wf_completed,
        "workflows_abandoned": wf_abandoned,
        "workflows_failed": wf_failed,
        "total_requests": total_requests,
        "successful_requests": successful,
        "failed_requests": failed,
        "http_4xx": http_4xx,
        "http_5xx": http_5xx,
        "timeouts": timeouts,
        "connection_errors": conn_errors,
        "other_errors": other_errors,
        "error_rate": round(failed / total_requests if total_requests else 0.0, 6),
        "success_rate": round(successful / total_requests if total_requests else 0.0, 6),
        "rps": round(total_requests / safe_duration, 4),
        "throughput_rps": round(successful / safe_duration, 4),
        "response_time_observations": int(latency["count"]),
        "avg_response_time_ms": round(float(latency["mean"]), 4),
        "median_response_time_ms": round(float(latency["median"]), 4),
        "p90_response_time_ms": round(float(latency["p90"]), 4),
        "p95_response_time_ms": round(float(latency["p95"]), 4),
        "p99_response_time_ms": round(float(latency["p99"]), 4),
        "min_response_time_ms": round(float(latency["minimum"]), 4),
        "max_response_time_ms": round(float(latency["maximum"]), 4),
        "stddev_response_time_ms": round(float(latency["stddev"]), 4),
        "status_code_distribution": status_distribution,
        "persona_counts": persona_counts,
    }


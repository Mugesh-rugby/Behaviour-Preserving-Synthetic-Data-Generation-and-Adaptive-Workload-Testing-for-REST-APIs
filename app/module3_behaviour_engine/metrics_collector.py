"""Aggregate request and workflow metrics from actual execution results."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from app.module3_behaviour_engine.models import RequestResult, WorkflowExecutionResult


@dataclass
class EndpointMetrics:
    operation_key: str
    request_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    status_code_counts: dict[str, int] = field(default_factory=dict)
    response_time_observation_count: int = 0
    avg_response_time_ms: float = 0.0
    median_response_time_ms: float = 0.0
    p90_response_time_ms: float = 0.0
    p95_response_time_ms: float = 0.0
    p99_response_time_ms: float = 0.0
    min_response_time_ms: float = 0.0
    max_response_time_ms: float = 0.0
    stddev_response_time_ms: float = 0.0


@dataclass
class PersonaMetrics:
    persona_name: str
    executions: int = 0
    completed: int = 0
    abandoned: int = 0
    failed: int = 0
    success_rate: float = 0.0
    failure_rate: float = 0.0
    avg_total_time_ms: float = 0.0
    avg_completed_workflow_duration_ms: float = 0.0
    avg_abandoned_workflow_duration_ms: float = 0.0


@dataclass
class ExecutionMetrics:
    total_workflows: int = 0
    successful_workflows: int = 0
    failed_workflows: int = 0
    abandoned_workflows: int = 0
    workflow_success_rate: float = 0.0
    workflow_completion_rate: float = 0.0
    workflow_failure_rate: float = 0.0
    planned_steps: int = 0
    executed_steps: int = 0
    skipped_steps: int = 0
    request_attempts: int = 0
    total_requests: int = 0  # actual HTTP calls, including calls that timed out
    successful_http_requests: int = 0
    failed_http_requests: int = 0
    http_success_rate: float = 0.0
    status_code_distribution: dict[str, int] = field(default_factory=dict)
    unsent_request_errors: dict[str, int] = field(default_factory=dict)
    response_time_observation_count: int = 0
    avg_response_time_ms: float = 0.0
    median_response_time_ms: float = 0.0
    p90_response_time_ms: float = 0.0
    p95_response_time_ms: float = 0.0
    p99_response_time_ms: float = 0.0
    min_response_time_ms: float = 0.0
    max_response_time_ms: float = 0.0
    stddev_response_time_ms: float = 0.0
    completed_workflow_duration_observations: int = 0
    abandoned_workflow_duration_observations: int = 0
    overall_workflow_duration_observations: int = 0
    avg_completed_workflow_duration_ms: float = 0.0
    avg_abandoned_workflow_duration_ms: float = 0.0
    avg_execution_duration_ms: float = 0.0
    avg_workflow_completion_time_ms: float = 0.0  # backwards-compatible alias for avg_execution_duration_ms
    failed_endpoints: dict[str, list[str]] = field(default_factory=dict)
    persona_stats: dict[str, PersonaMetrics] = field(default_factory=dict)
    endpoint_stats: dict[str, EndpointMetrics] = field(default_factory=dict)


def _response_time_statistics(values: list[float]) -> dict[str, float | int]:
    """Use raw request durations; NumPy's documented linear percentile method and population SD."""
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


def _is_http_success(request: RequestResult) -> bool:
    if request.http_success is not None:
        return request.http_success
    return request.status_code is not None and 200 <= request.status_code < 400


def collect_metrics(executions: list[WorkflowExecutionResult]) -> ExecutionMetrics:
    metrics = ExecutionMetrics(total_workflows=len(executions))
    all_response_times: list[float] = []
    completed_durations: list[float] = []
    abandoned_durations: list[float] = []
    all_workflow_durations: list[float] = []
    by_endpoint_times: dict[str, list[float]] = {}
    by_persona: dict[str, list[WorkflowExecutionResult]] = {}

    for execution in executions:
        by_persona.setdefault(execution.persona_name, []).append(execution)
        metrics.planned_steps += len(execution.workflow_steps)
        all_workflow_durations.append(execution.total_time_ms)
        if execution.completed:
            metrics.successful_workflows += 1
            completed_durations.append(execution.total_time_ms)
        if execution.failed:
            metrics.failed_workflows += 1
        if execution.abandoned:
            metrics.abandoned_workflows += 1
            abandoned_durations.append(execution.total_time_ms)

        sent_steps = [request.operation_key for request in execution.request_results if request.sent]
        metrics.executed_steps += len(sent_steps)
        metrics.skipped_steps += len(execution.skipped_steps)
        metrics.request_attempts += len(execution.request_results)

        for request in execution.request_results:
            if not request.sent:
                key = request.error_type or "not_sent"
                metrics.unsent_request_errors[key] = metrics.unsent_request_errors.get(key, 0) + 1
                metrics.failed_endpoints.setdefault(request.operation_key, []).append(
                    request.error_detail or request.error_type or "request was not sent"
                )
                continue

            metrics.total_requests += 1
            status_key = (
                str(request.status_code)
                if request.status_code is not None
                else (request.error_type or "no_response")
            )
            metrics.status_code_distribution[status_key] = (
                metrics.status_code_distribution.get(status_key, 0) + 1
            )
            all_response_times.append(request.response_time_ms)
            by_endpoint_times.setdefault(request.operation_key, []).append(request.response_time_ms)

            endpoint = metrics.endpoint_stats.setdefault(
                request.operation_key, EndpointMetrics(operation_key=request.operation_key)
            )
            endpoint.request_count += 1
            endpoint.status_code_counts[status_key] = endpoint.status_code_counts.get(status_key, 0) + 1
            if _is_http_success(request):
                metrics.successful_http_requests += 1
                endpoint.success_count += 1
            else:
                metrics.failed_http_requests += 1
                endpoint.failure_count += 1

            if not request.success:
                metrics.failed_endpoints.setdefault(request.operation_key, []).append(
                    request.error_detail or request.error_type or "request failed"
                )

        if execution.failed and not execution.request_results:
            metrics.failed_endpoints.setdefault("workflow", []).append(
                execution.failure_reason or "workflow failed before a request was prepared"
            )

    if metrics.total_workflows:
        metrics.workflow_completion_rate = metrics.successful_workflows / metrics.total_workflows
        metrics.workflow_success_rate = metrics.workflow_completion_rate
        metrics.workflow_failure_rate = metrics.failed_workflows / metrics.total_workflows
    if metrics.total_requests:
        metrics.http_success_rate = metrics.successful_http_requests / metrics.total_requests

    response_stats = _response_time_statistics(all_response_times)
    metrics.response_time_observation_count = int(response_stats["count"])
    metrics.avg_response_time_ms = float(response_stats["mean"])
    metrics.median_response_time_ms = float(response_stats["median"])
    metrics.p90_response_time_ms = float(response_stats["p90"])
    metrics.p95_response_time_ms = float(response_stats["p95"])
    metrics.p99_response_time_ms = float(response_stats["p99"])
    metrics.min_response_time_ms = float(response_stats["minimum"])
    metrics.max_response_time_ms = float(response_stats["maximum"])
    metrics.stddev_response_time_ms = float(response_stats["stddev"])

    metrics.completed_workflow_duration_observations = len(completed_durations)
    metrics.abandoned_workflow_duration_observations = len(abandoned_durations)
    metrics.overall_workflow_duration_observations = len(all_workflow_durations)
    metrics.avg_completed_workflow_duration_ms = (
        float(np.mean(completed_durations)) if completed_durations else 0.0
    )
    metrics.avg_abandoned_workflow_duration_ms = (
        float(np.mean(abandoned_durations)) if abandoned_durations else 0.0
    )
    metrics.avg_execution_duration_ms = (
        float(np.mean(all_workflow_durations)) if all_workflow_durations else 0.0
    )
    metrics.avg_workflow_completion_time_ms = metrics.avg_execution_duration_ms

    for operation_key, times in by_endpoint_times.items():
        endpoint = metrics.endpoint_stats[operation_key]
        stats = _response_time_statistics(times)
        endpoint.response_time_observation_count = int(stats["count"])
        endpoint.avg_response_time_ms = float(stats["mean"])
        endpoint.median_response_time_ms = float(stats["median"])
        endpoint.p90_response_time_ms = float(stats["p90"])
        endpoint.p95_response_time_ms = float(stats["p95"])
        endpoint.p99_response_time_ms = float(stats["p99"])
        endpoint.min_response_time_ms = float(stats["minimum"])
        endpoint.max_response_time_ms = float(stats["maximum"])
        endpoint.stddev_response_time_ms = float(stats["stddev"])

    for persona_name, persona_executions in by_persona.items():
        stats = PersonaMetrics(persona_name=persona_name, executions=len(persona_executions))
        stats.completed = sum(1 for execution in persona_executions if execution.completed)
        stats.abandoned = sum(1 for execution in persona_executions if execution.abandoned)
        stats.failed = sum(1 for execution in persona_executions if execution.failed)
        stats.success_rate = stats.completed / stats.executions if stats.executions else 0.0
        stats.failure_rate = stats.failed / stats.executions if stats.executions else 0.0
        stats.avg_total_time_ms = float(np.mean([execution.total_time_ms for execution in persona_executions]))
        completed = [e.total_time_ms for e in persona_executions if e.completed]
        abandoned = [e.total_time_ms for e in persona_executions if e.abandoned]
        stats.avg_completed_workflow_duration_ms = float(np.mean(completed)) if completed else 0.0
        stats.avg_abandoned_workflow_duration_ms = float(np.mean(abandoned)) if abandoned else 0.0
        metrics.persona_stats[persona_name] = stats

    return metrics

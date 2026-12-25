from __future__ import annotations

from app.module3_behaviour_engine.metrics_collector import collect_metrics
from app.module3_behaviour_engine.models import BehaviourState, RequestResult, WorkflowExecutionResult


def _execution(persona: str, *, completed=False, abandoned=False, failed=False, times_ms, statuses) -> WorkflowExecutionResult:
    requests = [
        RequestResult(operation_key=f"OP{i}", method="GET", url="/x", status_code=status, response_time_ms=t, success=(status is not None and status < 400))
        for i, (t, status) in enumerate(zip(times_ms, statuses))
    ]
    return WorkflowExecutionResult(
        persona_name=persona, workflow_steps=[r.operation_key for r in requests], request_results=requests,
        completed=completed, abandoned=abandoned, failed=failed, final_state=BehaviourState.WORKFLOW_COMPLETED if completed else BehaviourState.WORKFLOW_ABANDONED,
        total_time_ms=sum(times_ms),
    )


def test_empty_executions_produce_zeroed_metrics_not_a_crash():
    metrics = collect_metrics([])
    assert metrics.total_workflows == 0
    assert metrics.workflow_success_rate == 0.0


def test_success_rate_and_counts_are_computed_from_real_executions():
    executions = [
        _execution("a", completed=True, times_ms=[10, 20], statuses=[200, 201]),
        _execution("a", failed=True, times_ms=[15], statuses=[500]),
    ]
    metrics = collect_metrics(executions)
    assert metrics.total_workflows == 2
    assert metrics.successful_workflows == 1
    assert metrics.failed_workflows == 1
    assert metrics.workflow_success_rate == 0.5
    assert metrics.total_requests == 3


def test_percentiles_are_computed_with_numpy_not_fabricated():
    times = [10.0, 20.0, 30.0, 40.0, 50.0]
    executions = [_execution("a", completed=True, times_ms=[t], statuses=[200]) for t in times]
    metrics = collect_metrics(executions)
    assert metrics.response_time_observation_count == 5
    assert metrics.avg_response_time_ms == 30.0
    assert metrics.median_response_time_ms == 30.0
    assert metrics.p90_response_time_ms == 46.0
    assert metrics.p95_response_time_ms == 48.0
    assert metrics.p99_response_time_ms == 49.6
    assert metrics.min_response_time_ms == 10.0
    assert metrics.max_response_time_ms == 50.0
    assert metrics.stddev_response_time_ms == 14.142135623730951


def test_single_sample_and_unsent_preparation_are_counted_safely():
    execution = _execution("a", completed=False, times_ms=[7.0], statuses=[200])
    execution.request_results.append(
        RequestResult(
            operation_key="UNSENT",
            method="GET",
            url="/missing",
            status_code=None,
            response_time_ms=999.0,
            success=False,
            sent=False,
            error_type="missing_path_param",
        )
    )
    metrics = collect_metrics([execution])
    assert metrics.request_attempts == 2
    assert metrics.total_requests == 1
    assert metrics.response_time_observation_count == 1
    assert metrics.avg_response_time_ms == 7.0
    assert metrics.median_response_time_ms == 7.0
    assert metrics.p90_response_time_ms == 7.0
    assert metrics.stddev_response_time_ms == 0.0
    assert metrics.unsent_request_errors == {"missing_path_param": 1}


def test_abandonment_is_neither_completion_nor_technical_failure():
    executions = [
        _execution("a", completed=True, times_ms=[10], statuses=[200]),
        _execution("b", abandoned=True, times_ms=[20], statuses=[200]),
        _execution("c", failed=True, times_ms=[30], statuses=[500]),
    ]
    metrics = collect_metrics(executions)
    assert metrics.total_workflows == 3
    assert metrics.successful_workflows == 1
    assert metrics.abandoned_workflows == 1
    assert metrics.failed_workflows == 1
    assert metrics.workflow_completion_rate == 1 / 3
    assert metrics.workflow_failure_rate == 1 / 3
    assert metrics.avg_completed_workflow_duration_ms == 10.0
    assert metrics.avg_abandoned_workflow_duration_ms == 20.0
    assert metrics.avg_execution_duration_ms == 20.0
    assert metrics.completed_workflow_duration_observations == 1
    assert metrics.abandoned_workflow_duration_observations == 1


def test_request_level_failure_distinct_from_workflow_level_failure():
    """A single failed request ends the workflow (per workflow_executor), but metrics
    must still show the request count separately from the workflow verdict."""
    executions = [_execution("a", failed=True, times_ms=[5, 6], statuses=[200, 500])]
    metrics = collect_metrics(executions)
    assert metrics.total_requests == 2  # both requests counted
    assert metrics.failed_workflows == 1  # one workflow verdict
    assert metrics.status_code_distribution.get("200") == 1
    assert metrics.status_code_distribution.get("500") == 1
    assert metrics.successful_http_requests == 1
    assert metrics.failed_http_requests == 1
    assert metrics.http_success_rate == 0.5


def test_persona_wise_statistics_are_separated():
    executions = [
        _execution("casual_user", completed=True, times_ms=[1], statuses=[200]),
        _execution("shopping_user", failed=True, times_ms=[1], statuses=[500]),
    ]
    metrics = collect_metrics(executions)
    assert metrics.persona_stats["casual_user"].completed == 1
    assert metrics.persona_stats["shopping_user"].failed == 1


def test_endpoint_level_statistics_are_tracked():
    executions = [_execution("a", completed=True, times_ms=[1, 2], statuses=[200, 200])]
    metrics = collect_metrics(executions)
    assert "OP0" in metrics.endpoint_stats
    assert metrics.endpoint_stats["OP0"].request_count == 1


def test_right_skewed_outlier_explains_mean_above_p95():
    """31 fast requests plus one cold-start outlier: P95 stays near the bulk while mean and P99 rise."""
    times = [10.0] * 31 + [310.0]
    executions = [_execution("a", completed=True, times_ms=[t], statuses=[200]) for t in times]
    metrics = collect_metrics(executions)
    assert metrics.response_time_observation_count == 32
    assert metrics.median_response_time_ms == 10.0
    assert metrics.p90_response_time_ms == 10.0
    assert metrics.p95_response_time_ms == 10.0
    assert metrics.avg_response_time_ms > metrics.p95_response_time_ms
    assert round(metrics.avg_response_time_ms, 2) == 19.38
    assert metrics.p99_response_time_ms > 200.0
    assert metrics.min_response_time_ms == 10.0
    assert metrics.max_response_time_ms == 310.0

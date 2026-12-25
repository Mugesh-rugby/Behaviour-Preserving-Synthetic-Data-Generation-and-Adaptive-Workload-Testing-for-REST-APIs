"""Write Module 3's traceable workflow, request, and experiment outputs."""
from __future__ import annotations

import csv
import dataclasses
import json
from enum import Enum
from pathlib import Path
from typing import Any

from app.module3_behaviour_engine.metrics_collector import ExecutionMetrics
from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowExecutionResult


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Enum):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return str(obj)


def _dump(data: Any, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=_json_default), encoding="utf-8")
    return path


def write_workflow_definitions(workflows: list[WorkflowDefinition], output_path: Path) -> Path:
    return _dump(
        [
            {
                "persona_name": workflow.persona_name,
                "planned_steps": workflow.operation_keys(),
                "planned_step_count": len(workflow.steps),
                "steps": [dataclasses.asdict(step) for step in workflow.steps],
                "credential_sources": workflow.credential_sources,
            }
            for workflow in workflows
        ],
        Path(output_path),
    )


def write_execution_results(executions: list[WorkflowExecutionResult], output_path: Path) -> Path:
    results = [dataclasses.asdict(execution) for execution in executions]
    for execution in results:
        for request in execution["request_results"]:
            if "auth_token" in request["extracted"]:
                request["extracted"]["auth_token"] = "[redacted]"
    return _dump(results, Path(output_path))


def write_persona_statistics(metrics: ExecutionMetrics, output_path: Path) -> Path:
    return _dump(
        {name: dataclasses.asdict(stats) for name, stats in metrics.persona_stats.items()},
        Path(output_path),
    )


def write_execution_logs(executions: list[WorkflowExecutionResult], output_path: Path) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow([
            "persona",
            "operation_key",
            "method",
            "url",
            "sent",
            "status_code",
            "http_success",
            "response_time_ms",
            "request_success",
            "error_type",
            "error_detail",
            "data_selections",
        ])
        for execution in executions:
            for request in execution.request_results:
                writer.writerow([
                    execution.persona_name,
                    request.operation_key,
                    request.method,
                    request.url,
                    request.sent,
                    request.status_code,
                    request.http_success,
                    f"{request.response_time_ms:.2f}",
                    request.success,
                    request.error_type or "",
                    request.error_detail or "",
                    json.dumps(request.data_selections, default=_json_default, sort_keys=True),
                ])
    return output_path


def _format_report(
    metrics: ExecutionMetrics,
    executions: list[WorkflowExecutionResult],
    experiment_config: dict[str, Any] | None = None,
    dataset_metadata: dict[str, Any] | None = None,
) -> str:
    lines = [
        "# Module 3 - Workflow Execution Report",
        "",
        "## Workflow-level results",
        f"- Workflows planned/executed: **{metrics.total_workflows}**",
        f"- Completed: **{metrics.successful_workflows}**",
        f"- Abandoned by persona: **{metrics.abandoned_workflows}**",
        f"- Failed: **{metrics.failed_workflows}**",
        f"- Workflow completion rate: **{metrics.workflow_completion_rate:.2%}**",
        f"- Workflow failure rate: **{metrics.workflow_failure_rate:.2%}**",
        f"- Planned workflow steps: **{metrics.planned_steps}**",
        f"- Steps sent to the target API: **{metrics.executed_steps}**",
        f"- Steps skipped after a stop/failure: **{metrics.skipped_steps}**",
        f"- Average completed workflow duration: **{metrics.avg_completed_workflow_duration_ms:.2f} ms "
        f"(n={metrics.completed_workflow_duration_observations})**",
        f"- Average abandoned workflow duration: **{metrics.avg_abandoned_workflow_duration_ms:.2f} ms "
        f"(n={metrics.abandoned_workflow_duration_observations})**",
        f"- Overall average execution duration: **{metrics.avg_execution_duration_ms:.2f} ms "
        f"(n={metrics.overall_workflow_duration_observations})**",
        "",
        "## Request-level results",
        f"- Request preparations: **{metrics.request_attempts}**",
        f"- HTTP calls sent: **{metrics.total_requests}**",
        f"- Successful HTTP responses (2xx/3xx): **{metrics.successful_http_requests}**",
        f"- Failed HTTP calls: **{metrics.failed_http_requests}**",
        f"- HTTP success rate: **{metrics.http_success_rate:.2%}**",
        "",
        "### Response-time distribution",
        "",
        f"All statistics use the same **{metrics.response_time_observation_count}** individual HTTP-call "
        "durations in milliseconds. Percentiles use NumPy's linear interpolation method; standard deviation "
        "is population standard deviation (ddof=0). Unsent request preparations are excluded.",
        "",
        "| Metric | Value (ms) | Observations |",
        "|---|---:|---:|",
        f"| Mean | {metrics.avg_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| Median | {metrics.median_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| P90 | {metrics.p90_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| P95 | {metrics.p95_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| P99 | {metrics.p99_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| Minimum | {metrics.min_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| Maximum | {metrics.max_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        f"| Std. deviation | {metrics.stddev_response_time_ms:.2f} | {metrics.response_time_observation_count} |",
        "",
        "### HTTP response distribution",
        "",
        "| Status/error | Count |",
        "|---|---:|",
    ]
    for status, count in sorted(metrics.status_code_distribution.items()):
        lines.append(f"| {status} | {count} |")
    if metrics.unsent_request_errors:
        lines += ["", "Unsent request-preparation errors (not HTTP calls):", ""]
        for error, count in sorted(metrics.unsent_request_errors.items()):
            lines.append(f"- `{error}`: {count}")

    lines += [
        "",
        "## Per-persona statistics",
        "",
        "| Persona | Executions | Completed | Abandoned | Failed | Completion rate | Failure rate | Avg duration (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, stats in metrics.persona_stats.items():
        lines.append(
            f"| {name} | {stats.executions} | {stats.completed} | {stats.abandoned} | {stats.failed} | "
            f"{stats.success_rate:.2%} | {stats.failure_rate:.2%} | {stats.avg_total_time_ms:.2f} |"
        )

    lines += [
        "",
        "## Per-endpoint request statistics",
        "",
        "| Operation | HTTP calls | HTTP success | HTTP failure | Mean (ms) | P95 (ms) | P99 (ms) | Samples |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, endpoint in metrics.endpoint_stats.items():
        lines.append(
            f"| {key} | {endpoint.request_count} | {endpoint.success_count} | {endpoint.failure_count} | "
            f"{endpoint.avg_response_time_ms:.2f} | {endpoint.p95_response_time_ms:.2f} | "
            f"{endpoint.p99_response_time_ms:.2f} | {endpoint.response_time_observation_count} |"
        )

    lines += ["", "## Workflow execution traces", ""]
    for execution in executions:
        status = (
            "completed" if execution.completed
            else "failed" if execution.failed
            else "abandoned" if execution.abandoned
            else "incomplete"
        )
        executed = execution.executed_steps or [
            request.operation_key for request in execution.request_results if request.sent
        ]
        lines.append(
            f"- **{execution.persona_name}** ({status}, final state: `{execution.final_state.value}`): "
            f"planned {len(execution.workflow_steps)}; sent {len(executed)}."
        )
        lines.append(f"  - Executed: {' -> '.join(executed) if executed else 'none'}")
        if execution.skipped_steps:
            lines.append(f"  - Skipped: {' -> '.join(execution.skipped_steps)}")
        if execution.abandonment_reason:
            lines.append(f"  - Abandonment reason: {execution.abandonment_reason}")
        if execution.failure_reason:
            lines.append(f"  - Failure reason: {execution.failure_reason}")
        for request in execution.request_results:
            sent_status = request.status_code if request.status_code is not None else request.error_type
            lines.append(
                f"  - Request: `{request.method} {request.url}` -> {sent_status} "
                f"(sent={request.sent}, {request.response_time_ms:.2f} ms)"
            )
        selections = [
            request.data_selections
            for request in execution.request_results
            if request.data_selections
        ]
        if selections:
            lines.append(f"  - Selected records/target IDs: `{json.dumps(selections, sort_keys=True)}`")

    if experiment_config:
        lines += [
            "",
            "## Experiment configuration",
            "",
            f"- Target API URL: `{experiment_config.get('target_api_url', 'not recorded')}`",
            f"- Target mode: **{experiment_config.get('target_mode', 'external_api')}**",
            f"- Random seed: **{experiment_config.get('seed', 'not recorded')}**",
            f"- Execution mode: **{experiment_config.get('execution_mode', 'not recorded')}**",
            f"- Product selection mode: **{experiment_config.get('product_selection_mode', 'not recorded')}**",
            f"- Synthetic data profile: **{experiment_config.get('synthetic_data_profile') or 'not available'}**",
            f"- API key configured: **{experiment_config.get('api_key_configured', False)}**",
            "",
            "| Persona | Workflows | Relative weight | Abandon after |",
            "|---|---:|---:|---|",
        ]
        for persona in experiment_config.get("personas", []):
            lines.append(
                f"| {persona['name']} | {persona['iterations']} | {persona['weight']} | "
                f"{persona['abandon_after_state'] or 'not configured'} |"
            )

    if dataset_metadata:
        lines += [
            "",
            "## Synthetic data source",
            "",
            f"- Source: `{dataset_metadata.get('source_path') or 'not supplied'}`",
            f"- Format: **{dataset_metadata.get('source_format') or 'not supplied'}**",
            f"- Profile: **{dataset_metadata.get('profile') or 'not available in the source'}**",
            f"- Source seed: **{dataset_metadata.get('seed') if dataset_metadata.get('seed') is not None else 'not available in the source'}**",
            f"- Generated rows by entity: `{json.dumps(dataset_metadata.get('row_counts', {}), sort_keys=True)}`",
            f"- Primary keys: `{json.dumps(dataset_metadata.get('primary_keys', {}), sort_keys=True)}`",
            f"- Foreign keys: `{json.dumps(dataset_metadata.get('foreign_keys', []), sort_keys=True)}`",
            "",
            "Synthetic entity IDs belong to the Module 2 dataset. IDs sent to the target API are taken from "
            "target API responses and are recorded separately; the two ID spaces are not treated as interchangeable.",
        ]

    if metrics.failed_endpoints:
        lines += ["", "## Request/workflow failures", ""]
        for key, reasons in metrics.failed_endpoints.items():
            for reason in reasons:
                lines.append(f"- `{key}`: {reason}")

    return "\n".join(lines) + "\n"


def write_workflow_report(
    metrics: ExecutionMetrics,
    executions: list[WorkflowExecutionResult],
    output_path: Path,
    experiment_config: dict[str, Any] | None = None,
    dataset_metadata: dict[str, Any] | None = None,
) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        _format_report(metrics, executions, experiment_config, dataset_metadata),
        encoding="utf-8",
    )
    return output_path

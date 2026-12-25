"""Generate downloadable Markdown and CSV experiment evaluation reports."""
from __future__ import annotations

import csv
import io
from typing import Any


def render_experiment_markdown(experiment: dict[str, Any]) -> str:
    fixed = experiment.get("fixed_metrics") or {}
    adaptive = experiment.get("adaptive_metrics") or {}
    dataset = experiment.get("dataset_summary") or {}
    workflow = experiment.get("workflow_summary") or {}
    comparison = experiment.get("comparison") or {}
    delta = comparison.get("delta_adaptive_minus_fixed") or {}

    lines = [
        f"# Experiment Evaluation Report — {experiment.get('name')}",
        "",
        "## Research Objective",
        "Evaluate behaviour-preserving synthetic data generation and adaptive UCB1 workload testing",
        "against a real REST API under comparable, reproducible execution bounds.",
        "",
        "## Target API & Experiment Configuration",
        f"- Experiment ID: `{experiment.get('id')}`",
        f"- Status: **{experiment.get('status')}**",
        f"- Target API URL: `{experiment.get('base_url')}`",
        f"- Target mode: **{experiment.get('target_mode')}**",
        f"- Strategy: **{experiment.get('strategy')}**",
        f"- Stop reason: `{experiment.get('stop_reason') or 'n/a'}`",
        f"- Created at: `{experiment.get('created_at')}`",
        "",
        "## Dataset Details (Module 2)",
        f"- Profile: **{dataset.get('profile') or 'n/a'}**",
        f"- Seed: **{dataset.get('seed') if dataset.get('seed') is not None else 'n/a'}**",
        f"- Row counts: `{dataset.get('row_counts', {})}`",
        "",
        "## Workflow Details (Module 3)",
        f"- Total workflows: **{workflow.get('total_workflows', 0)}**",
        f"- Completed: **{workflow.get('successful_workflows', 0)}** | Abandoned: **{workflow.get('abandoned_workflows', 0)}** | Failed: **{workflow.get('failed_workflows', 0)}**",
        f"- Completion rate: **{float(workflow.get('workflow_completion_rate', 0.0)):.2%}**",
        "",
        "## Fixed vs. Adaptive Workload Results (Module 4)",
        "",
        "| Metric | Fixed Baseline | Adaptive UCB1 | Delta (Adaptive - Fixed) |",
        "|---|---:|---:|---:|",
        f"| Total requests | {fixed.get('total_requests', 0)} | {adaptive.get('total_requests', 0)} | {delta.get('total_requests', 0)} |",
        f"| Throughput (req/s) | {float(fixed.get('throughput_rps', 0.0)):.2f} | {float(adaptive.get('throughput_rps', 0.0)):.2f} | {float(delta.get('throughput_rps', 0.0)):+.2f} |",
        f"| Avg latency (ms) | {float(fixed.get('avg_response_time_ms', 0.0)):.2f} | {float(adaptive.get('avg_response_time_ms', 0.0)):.2f} | {float(delta.get('avg_response_time_ms', 0.0)):+.2f} |",
        f"| P95 latency (ms) | {float(fixed.get('p95_response_time_ms', 0.0)):.2f} | {float(adaptive.get('p95_response_time_ms', 0.0)):.2f} | {float(delta.get('p95_response_time_ms', 0.0)):+.2f} |",
        f"| P99 latency (ms) | {float(fixed.get('p99_response_time_ms', 0.0)):.2f} | {float(adaptive.get('p99_response_time_ms', 0.0)):.2f} | {float(delta.get('p99_response_time_ms', 0.0)):+.2f} |",
        f"| Error rate | {float(fixed.get('error_rate', 0.0)):.2%} | {float(adaptive.get('error_rate', 0.0)):.2%} | {float(delta.get('error_rate', 0.0)):+.2%} |",
        "",
        "## Error Analysis",
        f"- Fixed — HTTP 4xx: {fixed.get('http_4xx', 0)}, HTTP 5xx: {fixed.get('http_5xx', 0)}, timeouts: {fixed.get('timeouts', 0)}, connection errors: {fixed.get('connection_errors', 0)}",
        f"- Adaptive — HTTP 4xx: {adaptive.get('http_4xx', 0)}, HTTP 5xx: {adaptive.get('http_5xx', 0)}, timeouts: {adaptive.get('timeouts', 0)}, connection errors: {adaptive.get('connection_errors', 0)}",
        "",
        "## Observations & Limitations",
        "- All metrics above were recorded from actual HTTP requests executed by this experiment.",
        "- Small local runs exhibit cold-start latency spikes; do not infer production scalability solely from local results.",
        "- Results represent the specific configured bounds and seed; no claim of universal adaptive superiority is made.",
    ]
    return "\n".join(lines) + "\n"


def render_intervals_csv(experiment: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "experiment_id", "strategy", "interval_index", "arm_id", "elapsed_seconds",
        "concurrent_users", "total_requests", "successful_requests", "failed_requests",
        "http_4xx", "http_5xx", "timeouts", "error_rate", "rps", "throughput_rps",
        "avg_response_time_ms", "p95_response_time_ms", "p99_response_time_ms",
        "reward", "ucb1_score",
    ])
    for i in experiment.get("intervals", []):
        writer.writerow([
            experiment.get("id"), i.get("strategy"), i.get("interval_index"), i.get("arm_id"),
            i.get("elapsed_seconds"), i.get("concurrent_users"), i.get("total_requests"),
            i.get("successful_requests"), i.get("failed_requests"), i.get("http_4xx"),
            i.get("http_5xx"), i.get("timeouts"), i.get("error_rate"), i.get("rps"),
            i.get("throughput_rps"), i.get("avg_response_time_ms"), i.get("p95_response_time_ms"),
            i.get("p99_response_time_ms"), i.get("reward"),
            "" if i.get("ucb1_score") is None else i.get("ucb1_score"),
        ])
    return buffer.getvalue()


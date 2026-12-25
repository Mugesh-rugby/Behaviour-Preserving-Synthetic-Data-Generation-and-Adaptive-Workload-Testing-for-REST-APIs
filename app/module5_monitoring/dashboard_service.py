"""Compute dashboard summaries strictly from real SQLite records (zero mock values)."""
from __future__ import annotations

from typing import Any

from app.module5_monitoring.experiment_repository import ExperimentRepository


def build_dashboard_summary(repo: ExperimentRepository) -> dict[str, Any]:
    projects = repo.list_projects()
    experiments = repo.list_experiments()
    latest = experiments[0] if experiments else None
    latest_metrics = (
        (latest.get("adaptive_metrics") or latest.get("fixed_metrics") or {})
        if latest
        else {}
    )
    latest_workflow = (latest.get("workflow_summary") or {}) if latest else {}

    total_endpoints = sum(p.get("endpoint_count", 0) for p in projects)
    total_schemas = sum(p.get("schema_count", 0) for p in projects)
    total_dependencies = sum(p.get("dependency_count", 0) for p in projects)

    completed_experiments = sum(1 for e in experiments if e.get("status") == "completed")
    failed_experiments = sum(1 for e in experiments if e.get("status") == "failed")
    recent_alerts = [
        {
            "experiment_id": e["id"],
            "name": e["name"],
            "status": e["status"],
            "message": e.get("error_message") or e.get("stop_reason") or "Experiment stopped.",
        }
        for e in experiments[:5]
        if e.get("status") == "failed" or "threshold" in (e.get("stop_reason") or "")
    ]

    return {
        "total_projects": len(projects),
        "total_experiments": len(experiments),
        "completed_experiments": completed_experiments,
        "failed_experiments": failed_experiments,
        "total_endpoints": total_endpoints,
        "total_schemas": total_schemas,
        "total_dependencies": total_dependencies,
        "latest_experiment": latest,
        "latest_performance": {
            "total_requests": latest_metrics.get("total_requests", 0),
            "success_rate": latest_metrics.get("success_rate", 0.0),
            "error_rate": latest_metrics.get("error_rate", 0.0),
            "avg_response_time_ms": latest_metrics.get("avg_response_time_ms", 0.0),
            "p95_response_time_ms": latest_metrics.get("p95_response_time_ms", 0.0),
            "p99_response_time_ms": latest_metrics.get("p99_response_time_ms", 0.0),
            "throughput_rps": latest_metrics.get("throughput_rps", 0.0),
        },
        "latest_workflows": {
            "total_workflows": latest_workflow.get("total_workflows", 0),
            "completed_workflows": latest_workflow.get("successful_workflows", 0),
            "abandoned_workflows": latest_workflow.get("abandoned_workflows", 0),
            "failed_workflows": latest_workflow.get("failed_workflows", 0),
            "completion_rate": latest_workflow.get("workflow_completion_rate", 0.0),
        },
        "recent_runs": experiments[:10],
        "recent_alerts": recent_alerts,
    }


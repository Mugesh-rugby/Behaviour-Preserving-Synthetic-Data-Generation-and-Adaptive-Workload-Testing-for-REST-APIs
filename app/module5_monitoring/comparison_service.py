"""Compare two persisted experiments honestly using real recorded metrics."""
from __future__ import annotations

from typing import Any


def compare_experiments(exp_a: dict[str, Any], exp_b: dict[str, Any]) -> dict[str, Any]:
    """Compare the adaptive (or primary) metrics of two persisted experiments."""
    metrics_a = exp_a.get("adaptive_metrics") or exp_a.get("fixed_metrics") or {}
    metrics_b = exp_b.get("adaptive_metrics") or exp_b.get("fixed_metrics") or {}

    keys = (
        "total_requests",
        "successful_requests",
        "failed_requests",
        "error_rate",
        "throughput_rps",
        "avg_response_time_ms",
        "median_response_time_ms",
        "p95_response_time_ms",
        "p99_response_time_ms",
    )
    deltas: dict[str, float] = {}
    for key in keys:
        deltas[key] = round(float(metrics_b.get(key, 0.0)) - float(metrics_a.get(key, 0.0)), 4)

    return {
        "experiment_a": {"id": exp_a["id"], "name": exp_a["name"], "metrics": metrics_a},
        "experiment_b": {"id": exp_b["id"], "name": exp_b["name"], "metrics": metrics_b},
        "delta_b_minus_a": deltas,
    }


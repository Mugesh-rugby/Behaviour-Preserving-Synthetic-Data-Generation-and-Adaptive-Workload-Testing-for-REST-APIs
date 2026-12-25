"""Generate all required Module 4 outputs from real execution results."""
from __future__ import annotations

import csv
import dataclasses
import json
from pathlib import Path

from app.module4_adaptive_engine.fixed_runner import WorkloadRunResult


def build_comparison(fixed: WorkloadRunResult, adaptive: WorkloadRunResult) -> dict[str, object]:
    """Compare fixed vs. adaptive UCB1 honestly without claiming superiority without evidence."""
    f = fixed.summary
    a = adaptive.summary

    def _delta(key: str) -> float:
        return round(float(a.get(key, 0.0)) - float(f.get(key, 0.0)), 4)

    return {
        "fixed": f,
        "adaptive_ucb1": a,
        "fixed_stop_reason": fixed.stop_reason,
        "adaptive_stop_reason": adaptive.stop_reason,
        "delta_adaptive_minus_fixed": {
            "throughput_rps": _delta("throughput_rps"),
            "avg_response_time_ms": _delta("avg_response_time_ms"),
            "p95_response_time_ms": _delta("p95_response_time_ms"),
            "p99_response_time_ms": _delta("p99_response_time_ms"),
            "error_rate": _delta("error_rate"),
            "total_requests": int(a.get("total_requests", 0)) - int(f.get("total_requests", 0)),
        },
        "note": (
            "Deltas are raw measured differences (adaptive minus fixed) under the configured "
            "experiment bounds. Small local runs should be interpreted cautiously."
        ),
    }


def _dump_json(data: object, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return path


def write_module4_outputs(
    adaptive: WorkloadRunResult,
    output_dir: Path,
    *,
    fixed: WorkloadRunResult | None = None,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    comparison = build_comparison(fixed, adaptive) if fixed is not None else None

    paths: dict[str, Path] = {}
    paths["adaptive_execution_results"] = _dump_json(
        {
            "strategy": adaptive.strategy,
            "stop_reason": adaptive.stop_reason,
            "config": adaptive.config,
            "summary": adaptive.summary,
            "intervals": [dataclasses.asdict(interval) for interval in adaptive.intervals],
            "reward_breakdowns": adaptive.reward_breakdowns,
        },
        output_dir / "adaptive_execution_results.json",
    )

    csv_path = output_dir / "workload_history.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "strategy", "interval_index", "arm_id", "elapsed_seconds", "concurrent_users",
            "workflows_executed", "total_requests", "successful_requests", "failed_requests",
            "http_4xx", "http_5xx", "timeouts", "connection_errors", "error_rate",
            "rps", "throughput_rps", "avg_response_time_ms", "median_response_time_ms",
            "p90_response_time_ms", "p95_response_time_ms", "p99_response_time_ms",
            "reward", "ucb1_score",
        ])
        for run in ([fixed, adaptive] if fixed is not None else [adaptive]):
            for i in run.intervals:
                writer.writerow([
                    run.strategy, i.interval_index, i.arm_id, i.elapsed_seconds, i.concurrent_users,
                    i.workflows_executed, i.total_requests, i.successful_requests, i.failed_requests,
                    i.http_4xx, i.http_5xx, i.timeouts, i.connection_errors, i.error_rate,
                    i.rps, i.throughput_rps, i.avg_response_time_ms, i.median_response_time_ms,
                    i.p90_response_time_ms, i.p95_response_time_ms, i.p99_response_time_ms,
                    i.reward, "" if i.ucb1_score is None else i.ucb1_score,
                ])
    paths["workload_history"] = csv_path

    paths["ucb1_selection_history"] = _dump_json(
        {
            "exploration_c": adaptive.config.get("ucb1_exploration_c"),
            "selections": adaptive.ucb1_selections,
            "arm_summary": adaptive.ucb1_arm_summary,
        },
        output_dir / "ucb1_selection_history.json",
    )

    paths["performance_metrics"] = _dump_json(
        {
            "adaptive_ucb1": adaptive.summary,
            "fixed": fixed.summary if fixed is not None else None,
        },
        output_dir / "performance_metrics.json",
    )

    paths["fixed_vs_adaptive_comparison"] = _dump_json(
        comparison or {"note": "Fixed baseline run was not executed in this invocation."},
        output_dir / "fixed_vs_adaptive_comparison.json",
    )

    md_path = output_dir / "module4_report.md"
    a = adaptive.summary
    lines = [
        "# Module 4 - Adaptive Workload Evaluation Report",
        "",
        "## Experiment Configuration",
        f"- Target API URL: `{adaptive.config.get('base_url')}`",
        f"- Target mode: **{adaptive.config.get('target_mode')}**",
        f"- Profile: **{adaptive.config.get('profile')}**",
        f"- Random seed: **{adaptive.config.get('seed')}**",
        f"- Max concurrency: **{adaptive.config.get('max_concurrency')}**",
        f"- Max RPS: **{adaptive.config.get('max_rps')}**",
        f"- UCB1 exploration coefficient (c): **{adaptive.config.get('ucb1_exploration_c')}**",
        f"- Stop reason (adaptive): `{adaptive.stop_reason}`",
        "",
        "## Adaptive UCB1 Summary",
        f"- Intervals executed: **{a.get('intervals_executed')}**",
        f"- Total requests: **{a.get('total_requests')}** (4xx: {a.get('http_4xx')}, 5xx: {a.get('http_5xx')}, timeouts: {a.get('timeouts')}, conn errors: {a.get('connection_errors')})",
        f"- Error rate: **{float(a.get('error_rate', 0.0)):.2%}**",
        f"- Throughput: **{float(a.get('throughput_rps', 0.0)):.2f} req/s**",
        f"- Latency (ms, n={a.get('response_time_observations')}): mean **{float(a.get('avg_response_time_ms', 0.0)):.2f}**, median **{float(a.get('median_response_time_ms', 0.0)):.2f}**, P90 **{float(a.get('p90_response_time_ms', 0.0)):.2f}**, P95 **{float(a.get('p95_response_time_ms', 0.0)):.2f}**, P99 **{float(a.get('p99_response_time_ms', 0.0)):.2f}**",
        "",
        "## UCB1 Arm Summary",
        "",
        "| Arm ID | Selections | Mean Reward | Latest UCB1 Score |",
        "|---|---:|---:|---:|",
    ]
    for arm in adaptive.ucb1_arm_summary:
        lines.append(
            f"| {arm['arm_id']} | {arm['selections']} | {arm['mean_reward']} | {arm['latest_ucb1_score']} |"
        )

    if comparison is not None and fixed is not None:
        f = fixed.summary
        d = comparison["delta_adaptive_minus_fixed"]
        assert isinstance(d, dict)
        lines += [
            "",
            "## Fixed vs. Adaptive UCB1 Comparison",
            "",
            "| Metric | Fixed Baseline | Adaptive UCB1 | Delta (Adaptive - Fixed) |",
            "|---|---:|---:|---:|",
            f"| Total requests | {f.get('total_requests')} | {a.get('total_requests')} | {d.get('total_requests')} |",
            f"| Throughput (req/s) | {float(f.get('throughput_rps', 0.0)):.2f} | {float(a.get('throughput_rps', 0.0)):.2f} | {float(d.get('throughput_rps', 0.0)):+.2f} |",
            f"| Avg latency (ms) | {float(f.get('avg_response_time_ms', 0.0)):.2f} | {float(a.get('avg_response_time_ms', 0.0)):.2f} | {float(d.get('avg_response_time_ms', 0.0)):+.2f} |",
            f"| P95 latency (ms) | {float(f.get('p95_response_time_ms', 0.0)):.2f} | {float(a.get('p95_response_time_ms', 0.0)):.2f} | {float(d.get('p95_response_time_ms', 0.0)):+.2f} |",
            f"| P99 latency (ms) | {float(f.get('p99_response_time_ms', 0.0)):.2f} | {float(a.get('p99_response_time_ms', 0.0)):.2f} | {float(d.get('p99_response_time_ms', 0.0)):+.2f} |",
            f"| Error rate | {float(f.get('error_rate', 0.0)):.2%} | {float(a.get('error_rate', 0.0)):.2%} | {float(d.get('error_rate', 0.0)):+.2%} |",
            "",
            f"_{comparison['note']}_",
        ]

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    paths["module4_report"] = md_path
    return paths


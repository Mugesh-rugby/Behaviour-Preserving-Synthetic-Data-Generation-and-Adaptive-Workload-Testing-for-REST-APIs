"""High-level orchestration pipeline for Module 4 fixed vs. adaptive experiments."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

from app.models.api_models import AnalysisResult
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module4_adaptive_engine.adaptive_controller import (
    ClientFactory,
    IntervalCallback,
    ThreadSafeRecordSelector,
)
from app.module4_adaptive_engine.adaptive_runner import run_adaptive_workload
from app.module4_adaptive_engine.config import WorkloadConfig
from app.module4_adaptive_engine.fixed_runner import WorkloadRunResult, run_fixed_workload
from app.module4_adaptive_engine.report_generator import build_comparison, write_module4_outputs


@dataclass
class Module4ExperimentResult:
    fixed: WorkloadRunResult
    adaptive: WorkloadRunResult
    comparison: dict[str, object]
    output_paths: dict[str, Path]


def run_fixed_vs_adaptive_experiment(
    result: AnalysisResult,
    config: WorkloadConfig,
    dataset: DatasetSource | None = None,
    *,
    client_factory: ClientFactory | None = None,
    cancel_event: threading.Event | None = None,
    on_interval: IntervalCallback | None = None,
    write_reports: bool = True,
) -> Module4ExperimentResult:
    """Run comparable fixed baseline and adaptive UCB1 workload experiments."""
    graph = build_dependency_graph(result)
    shared_selector = ThreadSafeRecordSelector(DatasetRecordSelector(dataset, config.seed))
    fixed = run_fixed_workload(
        result,
        graph,
        config,
        dataset=dataset,
        client_factory=client_factory,
        cancel_event=cancel_event,
        on_interval=on_interval,
        record_selector=shared_selector,
    )
    adaptive = run_adaptive_workload(
        result,
        graph,
        config,
        dataset=dataset,
        client_factory=client_factory,
        cancel_event=cancel_event,
        on_interval=on_interval,
        record_selector=shared_selector,
    )
    comparison = build_comparison(fixed, adaptive)
    output_paths = (
        write_module4_outputs(adaptive, config.output_dir, fixed=fixed)
        if write_reports
        else {}
    )
    return Module4ExperimentResult(
        fixed=fixed,
        adaptive=adaptive,
        comparison=comparison,
        output_paths=output_paths,
    )

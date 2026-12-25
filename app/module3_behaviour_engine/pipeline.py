"""Orchestrates one full Module 3 run: build workflows for every configured persona,
execute each the configured number of iterations, collect metrics, write every output
file Feature 9 asks for."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.models.api_models import AnalysisResult
from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.dependency_processor import DependencyGraph, build_dependency_graph
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module3_behaviour_engine.metrics_collector import ExecutionMetrics, collect_metrics
from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowExecutionResult
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver
from app.module3_behaviour_engine.report_generator import (
    write_execution_logs,
    write_execution_results,
    write_persona_statistics,
    write_workflow_definitions,
    write_workflow_report,
)
from app.module3_behaviour_engine.workflow_builder import build_workflow
from app.module3_behaviour_engine.workflow_executor import WorkflowExecutor


@dataclass
class SimulationRun:
    graph: DependencyGraph
    workflows: list[WorkflowDefinition]
    executions: list[WorkflowExecutionResult]
    metrics: ExecutionMetrics
    experiment_config: dict[str, object] = field(default_factory=dict)
    dataset_metadata: dict[str, object] = field(default_factory=dict)


def run_simulation(
    result: AnalysisResult,
    config: SimulationConfig,
    dataset: DatasetSource | None = None,
    api_client: ApiClient | None = None,
) -> SimulationRun:
    """Run every configured persona for its configured number of iterations.

    ``api_client`` lets callers (tests, the demo script) supply a client
    already wired to an in-process ASGI app (e.g. via FastAPI's
    ``TestClient``) instead of a real network socket, per the brief's "do
    not depend on a live external API for ordinary automated tests" - the
    exact same execution code runs either way. Omit it to open a fresh
    client against ``config.base_url`` over real HTTP, closed automatically
    when the run finishes.
    """
    graph = build_dependency_graph(result)
    resolver = PersonaRoleResolver(graph, config)
    record_selector = DatasetRecordSelector(dataset, config.seed, config.product_selection_mode)

    workflows: list[WorkflowDefinition] = []
    executions: list[WorkflowExecutionResult] = []

    owns_client = api_client is None
    client = api_client or ApiClient(config.base_url, timeout_seconds=config.request_timeout_seconds)
    try:
        for persona_index, persona in enumerate(config.personas):
            build_result = build_workflow(persona, graph, config, resolver)
            workflows.append(build_result.workflow)
            executor = WorkflowExecutor(
                result,
                graph,
                config,
                client,
                dataset=dataset,
                seed=config.seed + persona_index,
                record_selector=record_selector,
            )
            for _ in range(persona.iterations):
                executions.append(executor.run_once(persona))
    finally:
        if owns_client:
            client.close()

    metrics = collect_metrics(executions)
    experiment_config: dict[str, object] = {
        "seed": config.seed,
        "target_api_url": config.base_url,
        "target_mode": config.target_mode,
        "execution_mode": config.execution_mode,
        "product_selection_mode": config.product_selection_mode,
        "synthetic_data_profile": config.synthetic_data_profile,
        "api_key_configured": config.api_key is not None,
        "request_timeout_seconds": config.request_timeout_seconds,
        "personas": [
            {
                "name": persona.name,
                "iterations": persona.iterations,
                "weight": persona.weight,
                "continue_probability": persona.continue_probability,
                "abandon_after_state": (
                    persona.abandon_after_state.value if persona.abandon_after_state else None
                ),
            }
            for persona in config.personas
        ],
    }
    return SimulationRun(
        graph=graph,
        workflows=workflows,
        executions=executions,
        metrics=metrics,
        experiment_config=experiment_config,
        dataset_metadata=dataset.metadata() if dataset else {"source_path": None, "row_counts": {}},
    )


def write_outputs(run: SimulationRun, output_dir: Path) -> dict[str, Path]:
    output_dir = Path(output_dir)
    return {
        "workflow_definitions": write_workflow_definitions(run.workflows, output_dir / "workflow_definitions.json"),
        "execution_results": write_execution_results(run.executions, output_dir / "execution_results.json"),
        "persona_statistics": write_persona_statistics(run.metrics, output_dir / "persona_statistics.json"),
        "workflow_report": write_workflow_report(
            run.metrics,
            run.executions,
            output_dir / "workflow_report.md",
            experiment_config=run.experiment_config,
            dataset_metadata=run.dataset_metadata,
        ),
        "execution_logs": write_execution_logs(run.executions, output_dir / "execution_logs.csv"),
    }

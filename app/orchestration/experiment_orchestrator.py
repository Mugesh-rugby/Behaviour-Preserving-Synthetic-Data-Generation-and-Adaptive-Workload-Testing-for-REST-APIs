"""Central orchestrator connecting Modules 1 -> 2 -> 3 -> 4 -> 5."""
from __future__ import annotations

import dataclasses
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.models.api_models import AnalysisResult
from app.module2_synthetic_data import build_model
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.export_manager import dataset_to_dict
from app.module2_synthetic_data.integrity_validator import validate_dataset
from app.module2_synthetic_data.synthetic_generator import generate_dataset
from app.module3_behaviour_engine.api_client import ApiClient, check_target_api
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph
from app.module3_behaviour_engine.input_loader import DatasetSource
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver
from app.module3_behaviour_engine.pipeline import run_simulation
from app.module3_behaviour_engine.workflow_builder import build_workflow
from app.module4_adaptive_engine.adaptive_runner import run_adaptive_workload
from app.module4_adaptive_engine.config import StopConditions, WorkloadConfig
from app.module4_adaptive_engine.fixed_runner import run_fixed_workload
from app.module4_adaptive_engine.pipeline import run_fixed_vs_adaptive_experiment
from app.module4_adaptive_engine.report_generator import write_module4_outputs
from app.module5_monitoring.experiment_repository import ExperimentRepository
from app.module5_monitoring.websocket_manager import WebSocketManager
from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app as create_mock_ecommerce_app


def _build_dataset_source(result: AnalysisResult, profile: str = "small", seed: int = 42) -> tuple[DatasetSource, dict[str, Any]]:
    relational_model = build_model(result)
    gen_config = GenerationConfig.from_profile_name(profile, seed=seed)
    dataset = generate_dataset(relational_model, gen_config)
    raw = dataset_to_dict(dataset, relational_model)
    records = {name: entity["records"] for name, entity in raw["entities"].items()}
    primary_keys = {
        name: [entity.primary_key]
        for name, entity in relational_model.entities.items()
        if entity.primary_key
    }
    foreign_keys = [
        {
            "entity": relation.from_entity,
            "field": relation.fk_field,
            "target_entity": relation.to_entity,
            "target_field": relational_model.entities[relation.to_entity].primary_key or "id",
        }
        for relation in relational_model.relationships
    ]
    source = DatasetSource(
        records,
        source_path=f"in-memory:{profile}:seed={seed}",
        source_format="in-memory",
        profile=gen_config.profile.name,
        seed=gen_config.seed,
        primary_keys=primary_keys,
        foreign_keys=foreign_keys,
    )
    quality = validate_dataset(dataset, relational_model)
    summary = {
        "profile": gen_config.profile.name,
        "seed": gen_config.seed,
        "row_counts": source.row_counts,
        "primary_keys": primary_keys,
        "foreign_keys": foreign_keys,
        "referential_integrity_errors": source.validate_referential_integrity(),
        "quality_score": getattr(quality, "overall_score", None),
        "preview": {name: rows[:5] for name, rows in records.items()},
    }
    return source, summary


def build_workflow_plan(result: AnalysisResult, base_url: str = "http://test", seed: int = 42) -> dict[str, Any]:
    graph = build_dependency_graph(result)
    sim_config = SimulationConfig(base_url=base_url, seed=seed)
    resolver = PersonaRoleResolver(graph, sim_config)
    personas: list[dict[str, Any]] = []
    for persona in sim_config.personas:
        built = build_workflow(persona, graph, sim_config, resolver)
        personas.append({
            "name": persona.name,
            "role_sequence": persona.role_sequence,
            "iterations": persona.iterations,
            "weight": persona.weight,
            "abandon_after_state": persona.abandon_after_state.value if persona.abandon_after_state else None,
            "planned_steps": built.workflow.operation_keys(),
            "skipped_roles": [dataclasses.asdict(issue) for issue in built.skipped_roles],
        })
    return {"personas": personas}


class ExperimentOrchestrator:
    """Coordinates Modules 1–5 and tracks running experiments for live updates/cancellation."""

    def __init__(
        self,
        repository: ExperimentRepository,
        ws_manager: WebSocketManager,
        output_root: Path = Path("output_platform") / "experiments",
    ) -> None:
        self.repository = repository
        self.ws_manager = ws_manager
        self.output_root = Path(output_root)
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def generate_dataset_preview(self, result: AnalysisResult, profile: str = "small", seed: int = 42) -> dict[str, Any]:
        _, summary = _build_dataset_source(result, profile=profile, seed=seed)
        return summary

    def request_stop(self, experiment_id: str) -> bool:
        with self._lock:
            event = self._cancel_events.get(experiment_id)
        if event is None:
            return False
        event.set()
        return True

    def preflight(self, result: AnalysisResult, base_url: str, target_mode: str = "external_api") -> dict[str, Any]:
        if target_mode == "demo_reference_api":
            return {
                "ok": True,
                "target_mode": target_mode,
                "message": "Built-in local demo reference e-commerce API is ready.",
                "missing_operations": [],
            }
        plan = build_workflow_plan(result, base_url=base_url)
        required_ops = [op for p in plan["personas"] for op in p["planned_steps"]]
        check = check_target_api(base_url, required_ops, timeout_seconds=5.0)
        return {
            "ok": check.ok,
            "target_mode": target_mode,
            "error_code": check.error_code,
            "message": check.message or f"Target API verified ({len(set(required_ops))} required endpoints).",
            "missing_operations": check.missing_operations,
        }

    def start_experiment(
        self,
        *,
        result: AnalysisResult,
        project_id: str | None,
        name: str,
        strategy: str,
        base_url: str,
        target_mode: str,
        profile: str,
        dataset_profile: str,
        seed: int,
        virtual_users: int,
        max_concurrency: int,
        duration_seconds: float,
        max_intervals: int,
        max_rps: float,
        latency_target_ms: float,
        ucb1_exploration_c: float,
        max_error_rate: float,
        authorized: bool,
        allow_destructive: bool,
        api_key: str | None = None,
        run_async: bool = True,
    ) -> dict[str, Any]:
        if target_mode == "external_api" and not authorized:
            raise PermissionError("Explicit authorization confirmation is required for external API testing.")

        experiment_id = f"exp-{uuid.uuid4().hex[:10]}"
        output_dir = self.output_root / experiment_id
        effective_api_key = VALID_API_KEY if target_mode == "demo_reference_api" else api_key
        effective_url = "http://test" if target_mode == "demo_reference_api" else base_url

        workload_config = WorkloadConfig.from_profile(
            base_url=effective_url,
            profile=profile,  # type: ignore[arg-type]
            virtual_users=virtual_users,
            max_concurrency=max_concurrency,
            duration_seconds=duration_seconds,
            max_intervals=max_intervals,
            max_rps=max_rps,
            latency_target_ms=latency_target_ms,
            ucb1_exploration_c=ucb1_exploration_c,
            seed=seed,
            api_key=effective_api_key,
            authorized=authorized or target_mode == "demo_reference_api",
            allow_destructive=allow_destructive,
            target_mode=target_mode,  # type: ignore[arg-type]
            think_time_max_seconds=0.02,
            stop_conditions=StopConditions(max_error_rate=max_error_rate),
            output_dir=output_dir,
        )

        record = self.repository.create_experiment(
            experiment_id=experiment_id,
            project_id=project_id,
            name=name,
            strategy=strategy,
            target_mode=target_mode,
            base_url=effective_url,
            config={**workload_config.to_safe_dict(), "dataset_profile": dataset_profile},
            status="running",
        )
        cancel_event = threading.Event()
        with self._lock:
            self._cancel_events[experiment_id] = cancel_event

        def _execute() -> None:
            try:
                self.ws_manager.broadcast_threadsafe({
                    "type": "experiment_status",
                    "experiment_id": experiment_id,
                    "status": "running",
                    "strategy": strategy,
                })
                dataset_source, dataset_summary = _build_dataset_source(
                    result, profile=dataset_profile, seed=seed
                )
                graph = build_dependency_graph(result)

                mock_app = create_mock_ecommerce_app() if target_mode == "demo_reference_api" else None

                def _make_client() -> ApiClient:
                    if mock_app is not None:
                        return ApiClient(client=TestClient(mock_app, base_url="http://test"))
                    return ApiClient(base_url=effective_url, timeout_seconds=workload_config.request_timeout_seconds)

                # Run Module 3 baseline workflow snapshot first (sequential, isolated demo state)
                m3_app = create_mock_ecommerce_app() if target_mode == "demo_reference_api" else None
                m3_client = (
                    ApiClient(client=TestClient(m3_app, base_url="http://test"))
                    if m3_app is not None
                    else _make_client()
                )
                try:
                    m3_config = SimulationConfig(
                        base_url=effective_url,
                        api_key=effective_api_key,
                        seed=seed,
                        target_mode=target_mode,  # type: ignore[arg-type]
                    )
                    m3_run = run_simulation(result, m3_config, dataset=dataset_source, api_client=m3_client)
                finally:
                    m3_client.close()

                m = m3_run.metrics
                workflow_summary = {
                    "total_workflows": m.total_workflows,
                    "successful_workflows": m.successful_workflows,
                    "abandoned_workflows": m.abandoned_workflows,
                    "failed_workflows": m.failed_workflows,
                    "workflow_completion_rate": m.workflow_completion_rate,
                    "workflow_failure_rate": m.workflow_failure_rate,
                    "avg_response_time_ms": m.avg_response_time_ms,
                    "p95_response_time_ms": m.p95_response_time_ms,
                    "p99_response_time_ms": m.p99_response_time_ms,
                }

                def _on_interval(interval_metrics, active_strategy: str) -> None:
                    payload = dataclasses.asdict(interval_metrics)
                    self.repository.record_interval(experiment_id, active_strategy, payload)
                    self.ws_manager.broadcast_threadsafe({
                        "type": "interval_update",
                        "experiment_id": experiment_id,
                        "strategy": active_strategy,
                        "interval": payload,
                    })

                fixed_metrics: dict[str, Any] = {}
                adaptive_metrics: dict[str, Any] = {}
                ucb1_history: dict[str, Any] = {}
                comparison: dict[str, Any] = {}
                stop_reason = "completed"

                if strategy == "fixed":
                    fixed_res = run_fixed_workload(
                        result, graph, workload_config, dataset=dataset_source,
                        client_factory=_make_client, cancel_event=cancel_event, on_interval=_on_interval,
                    )
                    fixed_metrics = fixed_res.summary
                    stop_reason = fixed_res.stop_reason
                elif strategy == "adaptive":
                    adaptive_res = run_adaptive_workload(
                        result, graph, workload_config, dataset=dataset_source,
                        client_factory=_make_client, cancel_event=cancel_event, on_interval=_on_interval,
                    )
                    adaptive_metrics = adaptive_res.summary
                    ucb1_history = {
                        "exploration_c": workload_config.ucb1_exploration_c,
                        "selections": adaptive_res.ucb1_selections,
                        "arm_summary": adaptive_res.ucb1_arm_summary,
                    }
                    stop_reason = adaptive_res.stop_reason
                    write_module4_outputs(adaptive_res, output_dir)
                else:
                    exp = run_fixed_vs_adaptive_experiment(
                        result, workload_config, dataset=dataset_source,
                        client_factory=_make_client, cancel_event=cancel_event,
                        on_interval=_on_interval, write_reports=True,
                    )
                    fixed_metrics = exp.fixed.summary
                    adaptive_metrics = exp.adaptive.summary
                    ucb1_history = {
                        "exploration_c": workload_config.ucb1_exploration_c,
                        "selections": exp.adaptive.ucb1_selections,
                        "arm_summary": exp.adaptive.ucb1_arm_summary,
                    }
                    comparison = exp.comparison
                    stop_reason = exp.adaptive.stop_reason

                final_status = "cancelled" if cancel_event.is_set() else "completed"
                dataset_to_save = {k: v for k, v in dataset_summary.items() if k != "preview"}
                self.repository.complete_experiment(
                    experiment_id,
                    status=final_status,
                    stop_reason=stop_reason,
                    dataset_summary=dataset_to_save,
                    workflow_summary=workflow_summary,
                    fixed_metrics=fixed_metrics,
                    adaptive_metrics=adaptive_metrics,
                    ucb1_history=ucb1_history,
                    comparison=comparison,
                    output_dir=str(output_dir),
                )
                self.ws_manager.broadcast_threadsafe({
                    "type": "experiment_status",
                    "experiment_id": experiment_id,
                    "status": final_status,
                    "stop_reason": stop_reason,
                })
            except Exception as exc:
                self.repository.complete_experiment(
                    experiment_id,
                    status="failed",
                    stop_reason="exception",
                    error_message=str(exc),
                )
                self.ws_manager.broadcast_threadsafe({
                    "type": "experiment_status",
                    "experiment_id": experiment_id,
                    "status": "failed",
                    "error_message": str(exc),
                })
            finally:
                with self._lock:
                    self._cancel_events.pop(experiment_id, None)

        if run_async:
            thread = threading.Thread(target=_execute, daemon=True, name=f"exp-{experiment_id}")
            thread.start()
        else:
            _execute()

        return self.repository.get_experiment(experiment_id) or record

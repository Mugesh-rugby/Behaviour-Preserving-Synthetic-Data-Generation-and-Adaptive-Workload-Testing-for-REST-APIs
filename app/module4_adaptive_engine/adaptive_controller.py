"""Shared safe execution helpers using ThreadPoolExecutor + httpx (no Locust/gevent required)."""
from __future__ import annotations

import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

from app.models.api_models import AnalysisResult
from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.config import PersonaConfig, SimulationConfig
from app.module3_behaviour_engine.dependency_processor import DependencyGraph
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector, DatasetSource
from app.module3_behaviour_engine.models import RequestResult, WorkflowExecutionResult
from app.module3_behaviour_engine.workflow_executor import WorkflowExecutor
from app.module4_adaptive_engine.config import WorkloadConfig
from app.module4_adaptive_engine.performance_monitor import IntervalMetrics
from app.module4_adaptive_engine.workload_actions import WorkloadArm


ClientFactory = Callable[[], ApiClient]
IntervalCallback = Callable[[IntervalMetrics, str], None]


class _RateLimitedClient:
    """Thread-safe wrapper enforcing a max RPS cap and blocking DELETE unless opted in."""

    def __init__(self, delegate: ApiClient, rps_limit: float, allow_destructive: bool) -> None:
        self._delegate = delegate
        self._min_interval = 1.0 / max(rps_limit, 0.1)
        self._allow_destructive = allow_destructive
        self._lock = threading.Lock()
        self._last_request_time = 0.0

    def send(self, operation_key: str, prepared):
        if prepared.method.upper() == "DELETE" and not self._allow_destructive:
            return (
                RequestResult(
                    operation_key=operation_key,
                    method=prepared.method,
                    url=prepared.url,
                    status_code=None,
                    response_time_ms=0.0,
                    success=False,
                    sent=False,
                    error_type="destructive_blocked",
                    error_detail="DELETE operations are blocked unless allow_destructive=True.",
                ),
                None,
            )
        with self._lock:
            now = time.perf_counter()
            wait = self._min_interval - (now - self._last_request_time)
            if wait > 0:
                time.sleep(wait)
            self._last_request_time = time.perf_counter()
        return self._delegate.send(operation_key, prepared)

    def close(self) -> None:
        self._delegate.close()


class ThreadSafeRecordSelector:
    """Thread-safe wrapper around Module 3's DatasetRecordSelector so concurrent workers
    and back-to-back fixed/adaptive runs do not collide on unique registration emails."""

    def __init__(self, delegate: DatasetRecordSelector) -> None:
        self._delegate = delegate
        self._lock = threading.Lock()

    def select_record(self, entity: str):
        with self._lock:
            return self._delegate.select_record(entity)

    def select_record_for_fields(self, entity_hint: str | None, field_names: set[str]):
        with self._lock:
            return self._delegate.select_record_for_fields(entity_hint, field_names)

    def select_related_record(self, entity: str, foreign_key: str, value):
        with self._lock:
            return self._delegate.select_related_record(entity, foreign_key, value)

    def select_record_with_related(self, entity: str, child_entity: str, child_foreign_key: str):
        with self._lock:
            return self._delegate.select_record_with_related(entity, child_entity, child_foreign_key)

    def select_live_index(self, count: int) -> int:
        with self._lock:
            return self._delegate.select_live_index(count)

    def select_live_value(self, values: list, excluded: set | None = None):
        with self._lock:
            return self._delegate.select_live_value(values, excluded=excluded)


def default_client_factory(config: WorkloadConfig) -> ClientFactory:
    def _factory() -> ApiClient:
        return ApiClient(base_url=config.base_url, timeout_seconds=config.request_timeout_seconds)

    return _factory


def choose_personas(
    available_personas: list[PersonaConfig],
    count: int,
    weights: dict[str, float],
    rng: random.Random,
) -> list[PersonaConfig]:
    if not available_personas or count <= 0:
        return []
    raw_weights = [max(0.0, weights.get(p.name, p.weight)) for p in available_personas]
    if sum(raw_weights) <= 0:
        raw_weights = [1.0 for _ in available_personas]
    return rng.choices(available_personas, weights=raw_weights, k=count)


def build_simulation_config(config: WorkloadConfig) -> SimulationConfig:
    sim_config = SimulationConfig(
        base_url=config.base_url,
        api_key=config.api_key,
        seed=config.seed,
        request_timeout_seconds=config.request_timeout_seconds,
        target_mode=config.target_mode,
    )
    for persona in sim_config.personas:
        persona.think_time_min_seconds = config.think_time_min_seconds
        persona.think_time_max_seconds = config.think_time_max_seconds
        if persona.name in config.persona_weights:
            persona.weight = config.persona_weights[persona.name]
    return sim_config


def execute_arm_interval(
    *,
    result: AnalysisResult,
    graph: DependencyGraph,
    sim_config: SimulationConfig,
    workload_config: WorkloadConfig,
    arm: WorkloadArm,
    dataset: DatasetSource | None,
    client_factory: ClientFactory,
    interval_index: int,
    rng: random.Random,
    record_selector: ThreadSafeRecordSelector | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[WorkflowExecutionResult], float]:
    """Execute one bounded workload interval using ThreadPoolExecutor + httpx."""
    if cancel_event is not None and cancel_event.is_set():
        return [], 0.0

    personas = choose_personas(sim_config.personas, arm.workflows_per_interval, arm.persona_weights, rng)
    if not personas:
        return [], 0.0

    max_workers = max(1, min(arm.concurrency, workload_config.max_concurrency, len(personas)))
    base_seed = workload_config.seed + (interval_index + 1) * 1000
    interval_start = time.perf_counter()

    def _run_worker(worker_index: int, persona: PersonaConfig) -> WorkflowExecutionResult:
        if cancel_event is not None and cancel_event.is_set():
            return WorkflowExecutionResult(
                persona_name=persona.name,
                workflow_steps=[],
                abandoned=True,
                abandonment_reason="Cancelled before execution started.",
            )
        raw_client = client_factory()
        safe_client = _RateLimitedClient(
            raw_client,
            rps_limit=min(arm.rps_limit, workload_config.max_rps),
            allow_destructive=workload_config.allow_destructive,
        )
        try:
            executor = WorkflowExecutor(
                result,
                graph,
                sim_config,
                safe_client,  # type: ignore[arg-type]
                dataset=dataset,
                seed=base_seed + worker_index,
                record_selector=record_selector,  # type: ignore[arg-type]
            )
            return executor.run_once(persona)
        finally:
            safe_client.close()

    executions: list[WorkflowExecutionResult] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_run_worker, idx, persona) for idx, persona in enumerate(personas)]
        for future in as_completed(futures):
            executions.append(future.result())

    elapsed = time.perf_counter() - interval_start
    return executions, elapsed


def should_stop(
    metrics: IntervalMetrics,
    config: WorkloadConfig,
    consecutive_high_error: int,
) -> tuple[bool, int, str | None]:
    """Evaluate configured safety stop conditions after an interval."""
    if metrics.total_requests > 0 and metrics.error_rate > config.stop_conditions.max_error_rate:
        consecutive_high_error += 1
    else:
        consecutive_high_error = 0

    if consecutive_high_error >= config.stop_conditions.max_consecutive_high_error_intervals:
        return (
            True,
            consecutive_high_error,
            f"error_rate_threshold_exceeded ({metrics.error_rate:.2%} > "
            f"{config.stop_conditions.max_error_rate:.2%} for {consecutive_high_error} consecutive intervals)",
        )

    max_p95 = config.stop_conditions.max_p95_latency_ms
    if max_p95 is not None and metrics.total_requests > 0 and metrics.p95_response_time_ms > max_p95:
        return (
            True,
            consecutive_high_error,
            f"p95_latency_threshold_exceeded ({metrics.p95_response_time_ms:.2f}ms > {max_p95:.2f}ms)",
        )
    return False, consecutive_high_error, None

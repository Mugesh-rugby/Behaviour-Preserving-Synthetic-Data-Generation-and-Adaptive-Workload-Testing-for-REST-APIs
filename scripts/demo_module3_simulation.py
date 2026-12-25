"""End-to-end Module 3 demonstration (brief Phase 6).

Shows, with real output at every stage:
  1. Module 1's real dependency analysis of the sample e-commerce spec.
  2. A real Module 2 dataset generated from it.
  3. Real persona workflows built from Module 1's dependency graph.
  4. Those workflows actually executed against a real (reference) implementation
     of the sample API - every request/response below is real, not illustrative.
  5. Real execution metrics and the report Module 3 writes to ``output_module3/``.

The target API is ``tests/support/mock_ecommerce_api.py``: a small, real,
in-memory implementation of ``sample_specs/ecommerce_api.yaml`` (registering
really stores a user, login really checks the password, orders are really
validated against the catalogue). It plays the role of "the actual target
API" for this self-contained demonstration; Module 3 itself places no
assumption anywhere in its code about which API it is pointed at - the same
``run_simulation()`` call works unmodified against any real ``--base-url``.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.module2_synthetic_data.config import GenerationConfig  # noqa: E402
from app.module2_synthetic_data.export_manager import dataset_to_dict  # noqa: E402
from app.module2_synthetic_data.input_loader import load_module1_result  # noqa: E402
from app.module2_synthetic_data.synthetic_generator import generate_dataset  # noqa: E402
from app.module2_synthetic_data import build_model  # noqa: E402
from app.module3_behaviour_engine.api_client import ApiClient  # noqa: E402
from app.module3_behaviour_engine.config import SimulationConfig  # noqa: E402
from app.module3_behaviour_engine.input_loader import DatasetSource  # noqa: E402
from app.module3_behaviour_engine.pipeline import run_simulation, write_outputs  # noqa: E402
from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app  # noqa: E402


def main() -> None:
    module1_path = REPO_ROOT / "output" / "ecommerce_api.json"
    print(f"[1/5] Loading Module 1's real analysis of the sample spec: {module1_path}")
    result = load_module1_result(module1_path)
    print(f"      {len(result.endpoints)} endpoints, {len(result.dependencies)} dependency edges, "
          f"{len(result.ambiguous_relations)} ambiguous relations.")

    print("[2/5] Generating a real Module 2 dataset (profile=small, seed=42)...")
    relational_model = build_model(result)
    gen_config = GenerationConfig.from_profile_name("small", seed=42)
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
    dataset_source = DatasetSource(
        records,
        source_path="in-memory Module 2 generated dataset",
        source_format="in-memory",
        profile=gen_config.profile.name,
        seed=gen_config.seed,
        primary_keys=primary_keys,
        foreign_keys=foreign_keys,
    )
    print(f"      Generated entities: {[(name, dataset.row_count(name)) for name in dataset.entity_names]}")

    print("[3/5] Starting the reference target API (a real, in-memory implementation of the sample spec)...")
    app = create_app()
    test_client = TestClient(app, base_url="http://test")
    api_client = ApiClient(client=test_client)

    print("[4/5] Building and executing persona workflows against the demo reference API...")
    config = SimulationConfig(
        base_url="http://test",
        api_key=VALID_API_KEY,
        seed=42,
        target_mode="demo_reference_api",
        synthetic_data_profile=gen_config.profile.name,
    )
    run = run_simulation(result, config, dataset=dataset_source, api_client=api_client)
    test_client.close()

    print("[5/5] Writing execution outputs to output_module3/ ...")
    output_dir = REPO_ROOT / "output_module3"
    paths = write_outputs(run, output_dir)

    print()
    print("=== Summary (all figures from the real run above) ===")
    m = run.metrics
    print(f"Target mode: {config.target_mode} ({config.base_url})")
    print(f"Workflows executed: {m.total_workflows} | completed: {m.successful_workflows} | "
          f"abandoned: {m.abandoned_workflows} | failed: {m.failed_workflows}")
    print(f"Workflow success rate: {m.workflow_success_rate:.2%}")
    print(
        f"HTTP calls sent: {m.total_requests} | successful: {m.successful_http_requests} | "
        f"failed: {m.failed_http_requests} | avg {m.avg_response_time_ms:.2f}ms | "
        f"median {m.median_response_time_ms:.2f}ms | p90 {m.p90_response_time_ms:.2f}ms | "
        f"p95 {m.p95_response_time_ms:.2f}ms | p99 {m.p99_response_time_ms:.2f}ms "
        f"(n={m.response_time_observation_count})"
    )
    print()
    for execution in run.executions:
        status = "completed" if execution.completed else ("abandoned" if execution.abandoned else "failed")
        print(f"- {execution.persona_name} [{status}]")
        print("    planned:  " + " -> ".join(execution.workflow_steps))
        print("    executed: " + " -> ".join(execution.executed_steps))
        if execution.skipped_steps:
            print("    skipped:  " + " -> ".join(execution.skipped_steps))
        if execution.abandonment_reason:
            print(f"    reason:   {execution.abandonment_reason}")
        for req in execution.request_results:
            extracted_values = dict(req.extracted)
            if "auth_token" in extracted_values:
                extracted_values["auth_token"] = "[redacted]"
            extracted = f" extracted={extracted_values}" if extracted_values else ""
            selection = f" selected={req.data_selections}" if req.data_selections else ""
            print(f"    {req.method} {req.url} -> {req.status_code}{extracted}{selection}")
    print()
    for name, path in paths.items():
        print(f"Wrote {name}: {path}")


if __name__ == "__main__":
    main()

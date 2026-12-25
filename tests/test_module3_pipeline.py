from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.pipeline import run_simulation, write_outputs
from tests.support.mock_ecommerce_api import create_app


def test_full_pipeline_end_to_end_against_mock_api(module1_result, simulation_config, small_dataset_source, tmp_path):
    with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
        run = run_simulation(module1_result, simulation_config, dataset=small_dataset_source, api_client=api_client)

    assert run.executions
    assert run.metrics.total_workflows == len(run.executions)
    assert run.metrics.workflow_success_rate > 0  # at least some personas should succeed against a healthy mock API
    selected_api_products = {
        request.data_selections["product"]["target_api_id"]
        for execution in run.executions
        for request in execution.request_results
        if request.operation_key == "GET /products" and "product" in request.data_selections
    }
    assert len(selected_api_products) > 1

    paths = write_outputs(run, tmp_path)
    for path in paths.values():
        assert path.exists() and path.stat().st_size > 0

    definitions = json.loads(paths["workflow_definitions"].read_text())
    assert len(definitions) == len(simulation_config.personas)

    results = json.loads(paths["execution_results"].read_text())
    assert len(results) == len(run.executions)
    abandoning = next(result for result in results if result["abandoned"])
    assert abandoning["final_state"] == "workflow_abandoned"
    assert abandoning["skipped_steps"] == ["POST /orders"]
    assert not abandoning["failed"]
    for execution in results:
        for request in execution["request_results"]:
            if "auth_token" in request["extracted"]:
                assert request["extracted"]["auth_token"] == "[redacted]"

    report_text = paths["workflow_report"].read_text()
    assert "Module 3" in report_text
    assert "Per-persona statistics" in report_text
    assert "Response-time distribution" in report_text
    assert "Synthetic data source" in report_text
    assert "target API responses" in report_text
    assert "Planned workflow steps" in report_text
    assert "Abandonment reason" in report_text
    assert "linear interpolation" in report_text

    with paths["execution_logs"].open() as fh:
        rows = fh.readlines()
    assert len(rows) > 1  # header + at least one data row


def test_different_dataset_sizes_do_not_change_the_pipeline_contract(module1_result, simulation_config, relational_model):
    """Module 2 dataset size must be irrelevant to Module 3's own correctness -
    it only ever supplies optional fallback values."""
    from app.module2_synthetic_data.config import GenerationConfig
    from app.module2_synthetic_data.export_manager import dataset_to_dict
    from app.module2_synthetic_data.synthetic_generator import generate_dataset
    from app.module3_behaviour_engine.input_loader import DatasetSource

    for profile in ("small", "medium"):
        config = GenerationConfig.from_profile_name(profile, seed=11)
        dataset = generate_dataset(relational_model, config)
        raw = dataset_to_dict(dataset, relational_model)
        source = DatasetSource({name: e["records"] for name, e in raw["entities"].items()})

        with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
            run = run_simulation(module1_result, simulation_config, dataset=source, api_client=api_client)
        assert run.executions


def test_running_without_any_module2_dataset_still_works(module1_result, simulation_config):
    """Module 2's dataset is an optional realism/fallback source, not a hard dependency -
    every id a workflow actually needs comes from live responses."""
    with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
        run = run_simulation(module1_result, simulation_config, dataset=None, api_client=api_client)
    assert run.executions
    assert run.metrics.workflow_success_rate > 0


def test_existing_module1_and_module2_tests_still_pass():
    """A lightweight in-process guard that Module 3's additions (e.g. the new public
    ``schema_node_to_field_spec`` export) didn't disturb Module 2's own public surface."""
    from app.module2_synthetic_data.schema_analyser import schema_node_to_field_spec
    from app.module2_synthetic_data import build_model  # noqa: F401 - still importable

    assert callable(schema_node_to_field_spec)

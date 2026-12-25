"""Research experiment (brief section 8): compare independent random requests,
fixed-sequential requests without state chaining, and Module 3's persona-based
dependency-aware stateful workflows, against the same real mock target API.

Every number this script prints comes from actually executing requests against
``tests/support/mock_ecommerce_api``; nothing here is estimated.

Metrics (defined precisely, since the brief asks for mathematical definitions):
  * valid_api_request_rate = (# requests with a 2xx/3xx response) / (# requests sent)
  * dependency_satisfaction_rate = (# requests whose required identifier(s) were
    correctly supplied, i.e. not missing/placeholder) / (# requests that needed one)
  * workflow_completion_rate = (# full sequences that reached their last step
    successfully) / (# sequences attempted)
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from app.module2_synthetic_data.input_loader import load_module1_result  # noqa: E402
from app.module3_behaviour_engine.api_client import ApiClient  # noqa: E402
from app.module3_behaviour_engine.config import SimulationConfig  # noqa: E402
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph  # noqa: E402
from app.module3_behaviour_engine.pipeline import run_simulation  # noqa: E402
from app.module3_behaviour_engine.request_builder import PreparedRequest  # noqa: E402
from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app  # noqa: E402

SEQUENCE = ["POST /users", "POST /auth/login", "GET /products", "POST /cart/items", "POST /orders", "GET /orders/{order_id}"]


def approach_a_independent_random(result, api_client, rng: random.Random, n: int = 20) -> dict:
    """Fire N requests at randomly chosen real endpoints, with no credentials and
    no identifiers carried between them - the "no behaviour model at all" baseline."""
    endpoints = list(result.endpoints)
    valid = 0
    for _ in range(n):
        ep = rng.choice(endpoints)
        path = ep.path
        for param in ep.parameters:
            if param.location == "path":
                path = path.replace(f"{{{param.name}}}", str(rng.randint(1, 999)))  # a guessed id, not a real one
        prepared = PreparedRequest(method=ep.method, url=path, json_body={} if ep.request_body else None)
        request_result, _ = api_client.send(ep.operation_key, prepared)
        if request_result.success:
            valid += 1
    return {
        "approach": "A - independent random requests",
        "requests_sent": n,
        "valid_api_request_rate": round(valid / n, 4),
        "dependency_satisfaction_rate": 0.0,  # never attempted by construction
        "workflow_completion_rate": None,  # not a workflow-based approach
    }


def approach_b_fixed_sequential_no_state(result, api_client, n_sequences: int = 5) -> dict:
    """Replay the same fixed operation sequence every time, in order, but without
    any identifier extraction/injection between steps - the "recorded script
    replay" baseline a naive tool (e.g. a raw Postman collection run) represents."""
    graph = build_dependency_graph(result)
    total_requests = 0
    valid = 0
    completed_sequences = 0
    for _ in range(n_sequences):
        sequence_ok = True
        for operation_key in SEQUENCE:
            ep = graph.endpoint(operation_key)
            path = ep.path
            for param in ep.parameters:
                if param.location == "path":
                    path = path.replace(f"{{{param.name}}}", "1")  # a fixed, unverified guess
            prepared = PreparedRequest(method=ep.method, url=path, json_body={} if ep.request_body else None)
            total_requests += 1
            request_result, _ = api_client.send(operation_key, prepared)
            if request_result.success:
                valid += 1
            else:
                sequence_ok = False
        if sequence_ok:
            completed_sequences += 1
    return {
        "approach": "B - fixed sequential, no state chaining",
        "requests_sent": total_requests,
        "valid_api_request_rate": round(valid / total_requests, 4),
        "dependency_satisfaction_rate": 0.0,  # ids are fixed guesses, never actually extracted
        "workflow_completion_rate": round(completed_sequences / n_sequences, 4),
    }


def approach_cd_persona_stateful(result) -> dict:
    """Module 3 itself: persona-based, dependency-aware, stateful workflows (this
    project's C and D collapse into one approach here - see the honesty note
    in docs/module3_documentation.md section 8.1)."""
    with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
        config = SimulationConfig(base_url="http://test", api_key=VALID_API_KEY, seed=2024)
        run = run_simulation(result, config, dataset=None, api_client=api_client)

    satisfied, needed = 0, 0
    for execution in run.executions:
        for req in execution.request_results:
            if req.extracted:
                needed += len(req.extracted) + len(req.extraction_failures)
                satisfied += len(req.extracted)
    return {
        "approach": "C/D - persona-based, dependency-aware stateful workflows",
        "requests_sent": run.metrics.total_requests,
        "valid_api_request_rate": round(
            sum(ep.success_count for ep in run.metrics.endpoint_stats.values()) / run.metrics.total_requests, 4
        ),
        "dependency_satisfaction_rate": round(satisfied / needed, 4) if needed else None,
        "workflow_completion_rate": run.metrics.workflow_success_rate,
    }


def main() -> None:
    result = load_module1_result(REPO_ROOT / "output" / "ecommerce_api.json")
    rng = random.Random(2024)

    with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
        results = [
            approach_a_independent_random(result, api_client, rng),
            approach_b_fixed_sequential_no_state(result, api_client),
        ]
    results.append(approach_cd_persona_stateful(result))

    print(json.dumps(results, indent=2))
    out_path = REPO_ROOT / "output_module3" / "experiment_comparison.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()

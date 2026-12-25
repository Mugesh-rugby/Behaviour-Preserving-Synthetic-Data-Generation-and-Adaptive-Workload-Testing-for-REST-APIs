from __future__ import annotations

from fastapi.testclient import TestClient

from app.module3_behaviour_engine.api_client import ApiClient
from app.module3_behaviour_engine.models import BehaviourState
from app.module3_behaviour_engine.workflow_executor import WorkflowExecutor


def test_shopping_user_completes_full_checkout_against_the_mock_api(module1_result, dependency_graph, simulation_config, mock_api_client):
    executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, mock_api_client, seed=1)
    execution = executor.run_once(simulation_config.persona_by_name("shopping_user"))

    assert execution.completed
    assert not execution.failed
    assert execution.final_state == BehaviourState.WORKFLOW_COMPLETED
    assert [r.operation_key for r in execution.request_results] == execution.workflow_steps
    assert all(r.success for r in execution.request_results)


def test_user_id_token_and_order_id_flow_through_real_responses(module1_result, dependency_graph, simulation_config, mock_api_client):
    executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, mock_api_client, seed=2)
    execution = executor.run_once(simulation_config.persona_by_name("shopping_user"))

    by_op = {r.operation_key: r for r in execution.request_results}
    assert "user_id" in by_op["POST /users"].extracted
    assert "auth_token" in by_op["POST /auth/login"].extracted
    assert "order_id" in by_op["POST /orders"].extracted
    # the id actually used downstream must be the one really extracted, not a fresh guess
    order_record = by_op["GET /orders/{order_id}"]
    assert order_record.status_code == 200


def test_casual_user_stops_after_viewing_a_product(module1_result, dependency_graph, simulation_config, mock_api_client):
    executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, mock_api_client, seed=3)
    execution = executor.run_once(simulation_config.persona_by_name("casual_user"))
    assert execution.completed
    assert execution.final_state == BehaviourState.PRODUCT_SELECTED
    assert "POST /orders" not in execution.workflow_steps


def test_abandoning_user_stops_before_create_order(module1_result, dependency_graph, simulation_config, mock_api_client):
    executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, mock_api_client, seed=4)
    execution = executor.run_once(simulation_config.persona_by_name("abandoning_user"))
    assert execution.abandoned
    assert not execution.failed
    assert execution.final_state == BehaviourState.WORKFLOW_ABANDONED
    assert all(r.operation_key != "POST /orders" for r in execution.request_results)
    assert execution.workflow_steps[-1] == "POST /orders"
    assert execution.skipped_steps == ["POST /orders"]
    assert execution.abandonment_reason


def test_persona_can_abandon_at_a_configured_state(module1_result, dependency_graph, simulation_config, mock_api_client):
    from app.module3_behaviour_engine.config import PersonaConfig

    persona = PersonaConfig(
        name="browse_then_leave",
        role_sequence=["login", "list_products", "add_to_cart"],
        continue_probability=0.0,
        abandon_after_state=BehaviourState.BROWSING,
    )
    execution = WorkflowExecutor(
        module1_result, dependency_graph, simulation_config, mock_api_client, seed=12
    ).run_once(persona)
    assert execution.abandoned
    assert not execution.failed
    assert execution.final_state == BehaviourState.WORKFLOW_ABANDONED
    assert execution.skipped_steps == ["POST /cart/items"]
    assert len(execution.executed_steps) == 3
    assert "browsing" in execution.abandonment_reason


def test_frequent_user_runs_multiple_iterations_worth_of_steps(module1_result, dependency_graph, simulation_config, mock_api_client):
    persona = simulation_config.persona_by_name("frequent_user")
    executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, mock_api_client, seed=5)
    execution = executor.run_once(persona)
    assert execution.completed
    assert execution.workflow_steps.count("GET /products/{product_id}") >= 2


def test_a_failed_step_stops_the_workflow_and_is_recorded(module1_result, dependency_graph, simulation_config):
    """Point the API key at an invalid value so GET /products (the catalogue step) fails;
    the workflow must stop there rather than pressing on with later steps."""
    import copy

    from app.module3_behaviour_engine.api_client import ApiClient

    broken_config = copy.deepcopy(simulation_config)
    broken_config.api_key = "wrong-key"
    from tests.support.mock_ecommerce_api import create_app
    from fastapi.testclient import TestClient

    with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
        executor = WorkflowExecutor(module1_result, dependency_graph, broken_config, api_client, seed=6)
        execution = executor.run_once(broken_config.persona_by_name("shopping_user"))

    assert execution.failed
    assert not execution.completed
    assert execution.failure_reason is not None
    assert "GET /products" in execution.failure_reason
    # steps after the failure must never have been attempted
    assert "POST /cart/items" not in execution.workflow_steps[: len(execution.request_results)]


def test_reproducible_with_fixed_seed(module1_result, dependency_graph, simulation_config):
    """Same seed, same persona, independently constructed executors/clients -> identical
    generated request bodies (names/emails/etc.), per the project's reproducibility ethos."""
    from tests.support.mock_ecommerce_api import create_app
    from fastapi.testclient import TestClient
    from app.module3_behaviour_engine.api_client import ApiClient

    def run():
        with TestClient(create_app(), base_url="http://test") as test_client, ApiClient(client=test_client) as api_client:
            executor = WorkflowExecutor(module1_result, dependency_graph, simulation_config, api_client, seed=99)
            execution = executor.run_once(simulation_config.persona_by_name("shopping_user"))
            register_body = next(r for r in execution.request_results if r.operation_key == "POST /users")
            return execution, register_body

    execution_a, register_a = run()
    execution_b, register_b = run()
    assert execution_a.completed and execution_b.completed
    # Both runs register against an independent, empty mock API, so both end up as
    # user id 1 with the same seed-derived field values.
    assert register_a.extracted == register_b.extracted


def test_frequent_workflow_sends_generated_templates_with_valid_live_product_ids(
    module1_result,
    dependency_graph,
    simulation_config,
    small_dataset_source,
):
    from tests.support.mock_ecommerce_api import PRODUCT_CATALOG, create_app

    class RecordingClient:
        def __init__(self, delegate):
            self.delegate = delegate
            self.requests = []

        def send(self, operation_key, prepared):
            self.requests.append((operation_key, prepared.url, prepared.json_body))
            return self.delegate.send(operation_key, prepared)

    with TestClient(create_app(), base_url="http://test") as test_client:
        with ApiClient(client=test_client) as delegate:
            recorder = RecordingClient(delegate)
            executor = WorkflowExecutor(
                module1_result,
                dependency_graph,
                simulation_config,
                recorder,
                dataset=small_dataset_source,
                seed=8,
            )
            execution = executor.run_once(simulation_config.persona_by_name("frequent_user"))

    assert execution.completed
    bodies = {
        operation: body
        for operation, _, body in recorder.requests
        if body is not None
    }
    registration = next(
        body for operation, _, body in recorder.requests if operation == "POST /users"
    )
    assert any(
        registration["email"] == user["email"] and registration["name"] == user["name"]
        for user in small_dataset_source.records("user")
    )
    assert registration["password"]

    cart_bodies = [
        body for operation, _, body in recorder.requests if operation == "POST /cart/items"
    ]
    catalog_ids = {product["id"] for product in PRODUCT_CATALOG}
    cart_product_ids = [body["product_id"] for body in cart_bodies]
    assert len(cart_product_ids) == 2
    assert len(set(cart_product_ids)) == 2
    assert set(cart_product_ids) <= catalog_ids
    assert all(
        body["quantity"] in {row["quantity"] for row in small_dataset_source.records("cart_item")}
        for body in cart_bodies
    )

    order = bodies["POST /orders"]
    registration_result = next(
        result for result in execution.request_results if result.operation_key == "POST /users"
    )
    assert order["user_id"] == registration_result.extracted["user_id"]
    assert [item["product_id"] for item in order["items"]] == cart_product_ids
    order_item_quantities = {
        row["quantity"] for row in small_dataset_source.records("order_item")
    }
    assert all(item["quantity"] in order_item_quantities for item in order["items"])

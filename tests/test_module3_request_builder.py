from __future__ import annotations

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.value_generators import ValueGenerator
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.input_loader import DatasetRecordSelector
from app.module3_behaviour_engine.models import StateConsumption, WorkflowDefinition, WorkflowStep
from app.module3_behaviour_engine.request_builder import RequestBuilder, _set_in_body
from app.module3_behaviour_engine.state_manager import StateManager
from app.module3_behaviour_engine.workflow_builder import build_workflow


def _builder(module1_result, config: SimulationConfig) -> RequestBuilder:
    return RequestBuilder(module1_result, ValueGenerator(GenerationConfig(seed=config.seed)), config)


def test_registration_request_body_has_realistic_generated_values(module1_result, dependency_graph, simulation_config):
    builder = _builder(module1_result, simulation_config)
    persona = simulation_config.persona_by_name("shopping_user")
    result = build_workflow(persona, dependency_graph, simulation_config)
    register_step = result.workflow.steps[0]
    endpoint = dependency_graph.endpoint(register_step.operation_key)
    state = StateManager()
    prepared = builder.build(register_step, endpoint, state, result.workflow)
    assert prepared.error_type is None
    assert "@" in prepared.json_body["email"]
    assert len(prepared.json_body["password"]) >= 8
    assert prepared.json_body["name"]


def test_login_reuses_the_exact_credentials_sent_at_registration(module1_result, dependency_graph, simulation_config):
    builder = _builder(module1_result, simulation_config)
    persona = simulation_config.persona_by_name("shopping_user")
    result = build_workflow(persona, dependency_graph, simulation_config)
    state = StateManager()

    register_step = result.workflow.steps[0]
    register_endpoint = dependency_graph.endpoint(register_step.operation_key)
    register_prepared = builder.build(register_step, register_endpoint, state, result.workflow)
    state.set(f"__request_body::{register_step.operation_key}", register_prepared.json_body)

    login_step = result.workflow.steps[1]
    login_endpoint = dependency_graph.endpoint(login_step.operation_key)
    login_prepared = builder.build(login_step, login_endpoint, state, result.workflow)

    assert login_prepared.json_body["email"] == register_prepared.json_body["email"]
    assert login_prepared.json_body["password"] == register_prepared.json_body["password"]


def test_path_parameter_is_replaced_from_state(module1_result, dependency_graph, simulation_config):
    builder = _builder(module1_result, simulation_config)
    endpoint = dependency_graph.endpoint("GET /products/{product_id}")
    from app.module3_behaviour_engine.models import WorkflowStep

    step = WorkflowStep(
        operation_key=endpoint.operation_key, method=endpoint.method, path=endpoint.path,
        operation_kind=endpoint.operation_kind, resource_entity=endpoint.resource_entity,
        consumes=[StateConsumption(state_key="product_id", param_name="product_id", location="path_parameter")],
    )
    state = StateManager()
    state.set("product_id", 123, provenance="target_api")
    from app.module3_behaviour_engine.models import WorkflowDefinition

    prepared = builder.build(step, endpoint, state, WorkflowDefinition(persona_name="x"))
    assert prepared.url == "/products/123"
    assert prepared.error_type is None


def test_missing_required_path_parameter_is_reported_not_fabricated(module1_result, dependency_graph, simulation_config):
    builder = _builder(module1_result, simulation_config)
    endpoint = dependency_graph.endpoint("GET /products/{product_id}")
    from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowStep

    step = WorkflowStep(
        operation_key=endpoint.operation_key, method=endpoint.method, path=endpoint.path,
        operation_kind=endpoint.operation_kind, resource_entity=endpoint.resource_entity, consumes=[],
    )
    state = StateManager()
    prepared = builder.build(step, endpoint, state, WorkflowDefinition(persona_name="x"))
    assert prepared.error_type == "missing_path_param"


def test_missing_bearer_token_is_reported_as_missing_credential(module1_result, dependency_graph, simulation_config):
    builder = _builder(module1_result, simulation_config)
    endpoint = dependency_graph.endpoint("POST /cart/items")
    from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowStep

    step = WorkflowStep(
        operation_key=endpoint.operation_key, method=endpoint.method, path=endpoint.path,
        operation_kind=endpoint.operation_kind, resource_entity=endpoint.resource_entity, consumes=[],
    )
    state = StateManager()  # no auth_token set
    prepared = builder.build(step, endpoint, state, WorkflowDefinition(persona_name="x"))
    assert prepared.error_type == "missing_credential"


def test_missing_api_key_is_reported_as_missing_credential(module1_result, dependency_graph):
    config = SimulationConfig(base_url="http://test", api_key=None)  # no API key configured
    builder = _builder(module1_result, config)
    endpoint = dependency_graph.endpoint("GET /products")
    from app.module3_behaviour_engine.models import WorkflowDefinition, WorkflowStep

    step = WorkflowStep(
        operation_key=endpoint.operation_key, method=endpoint.method, path=endpoint.path,
        operation_kind=endpoint.operation_kind, resource_entity=endpoint.resource_entity, consumes=[],
    )
    prepared = builder.build(step, endpoint, StateManager(), WorkflowDefinition(persona_name="x"))
    assert prepared.error_type == "missing_credential"


def test_set_in_body_overrides_first_array_element():
    body = {"items": [{"product_id": 1}, {"product_id": 2}]}
    assert _set_in_body(body, "items[].product_id", 999)
    assert body["items"][0]["product_id"] == 999
    assert body["items"][1]["product_id"] == 2  # only the first element is touched, documented behaviour


def test_set_in_body_returns_false_for_a_path_that_does_not_exist():
    body = {"a": 1}
    assert not _set_in_body(body, "b.c", 5)


def test_registration_and_cart_payloads_use_synthetic_records_but_live_product_ids(
    module1_result,
    dependency_graph,
    simulation_config,
    small_dataset_source,
):
    selector = DatasetRecordSelector(small_dataset_source, seed=simulation_config.seed)
    builder = RequestBuilder(
        module1_result,
        ValueGenerator(GenerationConfig(seed=simulation_config.seed)),
        simulation_config,
        small_dataset_source,
        selector,
    )
    workflow = build_workflow(
        simulation_config.persona_by_name("shopping_user"),
        dependency_graph,
        simulation_config,
    ).workflow
    state = StateManager()

    register_step = workflow.steps[0]
    register_endpoint = dependency_graph.endpoint(register_step.operation_key)
    register = builder.build(register_step, register_endpoint, state, workflow)
    user_record = small_dataset_source.records("user")[0]
    assert register.json_body["email"] == user_record["email"]
    assert register.json_body["name"] == user_record["name"]
    assert register.json_body["password"]
    assert "password" not in user_record

    cart_endpoint = dependency_graph.endpoint("POST /cart/items")
    cart_step = next(step for step in workflow.steps if step.operation_key == "POST /cart/items")
    state.set("auth_token", "target-token", provenance="target_api")
    state.set("product_id", 4, provenance="target_api")
    state.set("api_product_ids", [1, 2, 3, 4, 5], provenance="target_api")
    cart = builder.build(cart_step, cart_endpoint, state, workflow)
    cart_record = small_dataset_source.records("cart_item")[0]
    assert cart.json_body["product_id"] == 4
    assert cart.json_body["quantity"] == cart_record["quantity"]
    assert cart.data_selections["cart_item"]["synthetic_record_id"] == cart_record["id"]


def test_order_payload_references_live_user_and_catalogue_ids(
    module1_result,
    dependency_graph,
    simulation_config,
    small_dataset_source,
):
    selector = DatasetRecordSelector(small_dataset_source, seed=simulation_config.seed)
    builder = RequestBuilder(
        module1_result,
        ValueGenerator(GenerationConfig(seed=simulation_config.seed)),
        simulation_config,
        small_dataset_source,
        selector,
    )
    workflow = build_workflow(
        simulation_config.persona_by_name("shopping_user"),
        dependency_graph,
        simulation_config,
    ).workflow
    order_step = next(step for step in workflow.steps if step.operation_key == "POST /orders")
    state = StateManager()
    state.set("auth_token", "target-token", provenance="target_api")
    state.set("user_id", 901, provenance="target_api")
    state.set("product_id", 902, provenance="target_api")
    state.set("api_product_ids", [901, 902], provenance="target_api")
    state.set("cart_product_ids", [901, 902], provenance="target_api")

    prepared = builder.build(
        order_step,
        dependency_graph.endpoint(order_step.operation_key),
        state,
        workflow,
    )
    assert prepared.error_type is None
    assert prepared.json_body["user_id"] == 901
    assert [item["product_id"] for item in prepared.json_body["items"]] == [901, 902]
    assert isinstance(prepared.json_body["shipping_address"], dict)


def test_synthetic_identifier_cannot_be_used_as_a_target_api_reference(
    module1_result,
    dependency_graph,
    simulation_config,
    small_dataset_source,
):
    builder = RequestBuilder(
        module1_result,
        ValueGenerator(GenerationConfig(seed=simulation_config.seed)),
        simulation_config,
        small_dataset_source,
    )
    endpoint = dependency_graph.endpoint("POST /cart/items")
    step = WorkflowStep(
        operation_key=endpoint.operation_key,
        method=endpoint.method,
        path=endpoint.path,
        operation_kind=endpoint.operation_kind,
        resource_entity=endpoint.resource_entity,
        consumes=[StateConsumption("product_id", "product_id", "request_body")],
    )
    state = StateManager()
    state.set("auth_token", "target-token", provenance="target_api")
    state.set("product_id", 1)
    state.set("api_product_ids", [1], provenance="target_api")
    prepared = builder.build(step, endpoint, state, WorkflowDefinition(persona_name="test"))
    assert prepared.error_type == "invalid_reference"


def test_cart_item_selection_preserves_synthetic_product_foreign_key(
    module1_result,
    dependency_graph,
    simulation_config,
):
    from app.module3_behaviour_engine.input_loader import DatasetSource

    dataset = DatasetSource(
        {
            "user": [{"id": 1, "email": "a@example.com", "name": "Alice"}],
            "product": [
                {"id": 10, "name": "First", "price": 5.0, "category": "books", "stock": 10},
                {"id": 20, "name": "Second", "price": 9.0, "category": "books", "stock": 10},
            ],
            "cart_item": [
                {"id": 101, "product_id": 20, "quantity": 7},
                {"id": 102, "product_id": 10, "quantity": 3},
            ],
        },
        primary_keys={"user": ["id"], "product": ["id"], "cart_item": ["id"]},
        foreign_keys=[
            {"entity": "cart_item", "field": "product_id", "target_entity": "product", "target_field": "id"},
        ],
    )
    builder = RequestBuilder(
        module1_result,
        ValueGenerator(GenerationConfig(seed=simulation_config.seed)),
        simulation_config,
        dataset,
    )
    endpoint = dependency_graph.endpoint("POST /cart/items")
    step = WorkflowStep(
        operation_key=endpoint.operation_key,
        method=endpoint.method,
        path=endpoint.path,
        operation_kind=endpoint.operation_kind,
        resource_entity=endpoint.resource_entity,
        consumes=[StateConsumption("product_id", "product_id", "request_body")],
    )
    state = StateManager()
    state.set("auth_token", "target-token", provenance="target_api")
    state.set("product_id", 2, provenance="target_api")
    state.set("api_product_ids", [1, 2], provenance="target_api")
    state.set("__dataset_record::product", {"id": 10, "name": "First"})

    prepared = builder.build(step, endpoint, state, WorkflowDefinition(persona_name="test"))
    assert prepared.error_type is None
    assert prepared.json_body["product_id"] == 2
    assert prepared.json_body["quantity"] == 3
    assert prepared.data_selections["cart_item"] == {
        "synthetic_record_id": 102,
        "synthetic_product_id": 10,
        "fk_match": True,
    }


def test_cart_item_and_order_report_fk_mismatch_honestly_when_no_child_row_exists(
    module1_result,
    dependency_graph,
    simulation_config,
):
    from app.module3_behaviour_engine.input_loader import DatasetSource

    dataset = DatasetSource(
        {
            "user": [{"id": 1, "email": "a@example.com", "name": "Alice"}],
            "product": [{"id": 10, "name": "First", "price": 5.0, "category": "books", "stock": 10}],
            "cart_item": [{"id": 101, "product_id": 99, "quantity": 4}],
            "order": [{"id": 201, "user_id": 99, "status": "pending", "total": 10.0}],
            "order_item": [{"order_item_id": 301, "order_id": 201, "product_id": 99, "quantity": 2}],
        },
        primary_keys={
            "user": ["id"],
            "product": ["id"],
            "cart_item": ["id"],
            "order": ["id"],
            "order_item": ["order_item_id"],
        },
        foreign_keys=[],
    )
    builder = RequestBuilder(
        module1_result,
        ValueGenerator(GenerationConfig(seed=simulation_config.seed)),
        simulation_config,
        dataset,
    )
    workflow = build_workflow(
        simulation_config.persona_by_name("shopping_user"),
        dependency_graph,
        simulation_config,
    ).workflow
    state = StateManager()
    state.set("auth_token", "target-token", provenance="target_api")
    state.set("user_id", 1, provenance="target_api")
    state.set("product_id", 1, provenance="target_api")
    state.set("api_product_ids", [1], provenance="target_api")
    state.set("cart_product_ids", [1], provenance="target_api")
    state.set("__dataset_record::user", {"id": 1})
    state.set("__dataset_record::product", {"id": 10})

    cart_step = next(s for s in workflow.steps if s.operation_key == "POST /cart/items")
    cart = builder.build(cart_step, dependency_graph.endpoint(cart_step.operation_key), state, workflow)
    assert cart.data_selections["cart_item"]["fk_match"] is False
    assert cart.data_selections["cart_item"]["expected_synthetic_product_id"] == 10

    order_step = next(s for s in workflow.steps if s.operation_key == "POST /orders")
    order = builder.build(order_step, dependency_graph.endpoint(order_step.operation_key), state, workflow)
    assert order.data_selections["order"]["fk_match"] is False
    assert order.data_selections["order"]["expected_synthetic_user_id"] == 1
    assert order.data_selections["order_item"]["fk_match"] is True

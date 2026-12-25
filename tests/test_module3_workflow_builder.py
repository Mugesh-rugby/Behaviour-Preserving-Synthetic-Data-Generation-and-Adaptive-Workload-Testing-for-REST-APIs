from __future__ import annotations

from app.module3_behaviour_engine.config import PersonaConfig, SimulationConfig
from app.module3_behaviour_engine.workflow_builder import build_workflow


def test_valid_workflow_is_generated_for_shopping_persona(dependency_graph, simulation_config):
    persona = simulation_config.persona_by_name("shopping_user")
    result = build_workflow(persona, dependency_graph, simulation_config)
    assert not result.skipped_roles
    keys = result.workflow.operation_keys()
    assert keys == ["POST /users", "POST /auth/login", "GET /products", "POST /cart/items", "POST /orders", "GET /orders/{order_id}"]


def test_register_is_implicitly_prepended_before_login(dependency_graph, simulation_config):
    persona = PersonaConfig(name="just_login", role_sequence=["login"])
    result = build_workflow(persona, dependency_graph, simulation_config)
    assert result.workflow.operation_keys()[0] == "POST /users"
    assert result.workflow.operation_keys()[1] == "POST /auth/login"


def test_login_step_is_marked_for_credential_reuse_from_register(dependency_graph, simulation_config):
    persona = PersonaConfig(name="just_login", role_sequence=["login"])
    result = build_workflow(persona, dependency_graph, simulation_config)
    login_step = result.workflow.steps[1]
    assert login_step.basis == "credential_reuse"
    assert result.workflow.credential_sources[login_step.operation_key] == "POST /users"


def test_login_extracts_the_bearer_token(dependency_graph, simulation_config):
    persona = PersonaConfig(name="just_login", role_sequence=["login"])
    result = build_workflow(persona, dependency_graph, simulation_config)
    login_step = result.workflow.steps[1]
    keys = {e.state_key for e in login_step.extracts}
    assert "auth_token" in keys


def test_order_step_consumes_user_and_product_ids(dependency_graph, simulation_config):
    persona = simulation_config.persona_by_name("shopping_user")
    result = build_workflow(persona, dependency_graph, simulation_config)
    order_step = next(s for s in result.workflow.steps if s.operation_key == "POST /orders")
    keys = {c.state_key for c in order_step.consumes}
    assert "user_id" in keys
    assert "product_id" in keys


def test_invalid_role_sequence_is_rejected_not_silently_reordered(dependency_graph, simulation_config):
    """create_order before any login/browsing is not a valid transition and must be skipped, not executed out of order."""
    persona = PersonaConfig(name="broken", role_sequence=["create_order"])
    result = build_workflow(persona, dependency_graph, simulation_config)
    assert result.workflow.operation_keys() == []
    assert any(issue.role == "create_order" for issue in result.skipped_roles)


def test_missing_dependency_information_is_handled_safely(dependency_graph):
    """registration_entity that doesn't exist must drop the role with a reason, never crash the builder."""
    config = SimulationConfig(base_url="http://test", registration_entity="nonexistent_entity")
    persona = PersonaConfig(name="just_login", role_sequence=["login"])
    result = build_workflow(persona, dependency_graph, config)
    assert any(issue.role == "register" for issue in result.skipped_roles)
    # login still resolves and is attempted (it just won't have fresh credentials to reuse)
    assert "POST /auth/login" in result.workflow.operation_keys()


def test_think_time_and_iterations_are_configurable():
    persona = PersonaConfig(name="x", role_sequence=["login"], think_time_min_seconds=0.1, think_time_max_seconds=0.2, iterations=5)
    assert persona.think_time_min_seconds == 0.1
    assert persona.think_time_max_seconds == 0.2
    assert persona.iterations == 5

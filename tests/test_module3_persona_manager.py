from __future__ import annotations

from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver


def test_every_default_role_resolves_on_the_sample_spec(dependency_graph, simulation_config):
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    for role in resolver.known_roles():
        resolution = resolver.resolve(role)
        assert resolution.endpoint is not None, f"Role '{role}' failed to resolve: {resolution.reason}"


def test_register_resolves_to_user_creation(dependency_graph, simulation_config):
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    assert resolver.resolve("register").endpoint.operation_key == "POST /users"


def test_login_resolves_to_the_authentication_operation(dependency_graph, simulation_config):
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    assert resolver.resolve("login").endpoint.operation_key == "POST /auth/login"


def test_add_to_cart_and_create_order_are_correctly_disambiguated(dependency_graph, simulation_config):
    """Both POST /cart/items and POST /orders are fed by GET /products; the
    resolver must tell them apart by producer-entity count, not by name."""
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    add_to_cart = resolver.resolve("add_to_cart").endpoint
    create_order = resolver.resolve("create_order").endpoint
    assert add_to_cart.operation_key == "POST /cart/items"
    assert create_order.operation_key == "POST /orders"


def test_read_order_prefers_documented_link(dependency_graph, simulation_config):
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    assert resolver.resolve("read_order").endpoint.operation_key == "GET /orders/{order_id}"


def test_unknown_registration_entity_fails_gracefully_not_a_crash(dependency_graph):
    config = SimulationConfig(base_url="http://test", registration_entity="nonexistent_entity")
    resolver = PersonaRoleResolver(dependency_graph, config)
    resolution = resolver.resolve("register")
    assert resolution.endpoint is None
    assert "nonexistent_entity" in resolution.reason


def test_unknown_role_name_is_reported_not_a_keyerror(dependency_graph, simulation_config):
    resolver = PersonaRoleResolver(dependency_graph, simulation_config)
    resolution = resolver.resolve("teleport_to_checkout")
    assert resolution.endpoint is None
    assert "Unknown role" in resolution.reason

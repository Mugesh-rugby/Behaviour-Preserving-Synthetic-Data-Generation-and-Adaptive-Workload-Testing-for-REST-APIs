"""Unit tests for the naming heuristics (used by dependency inference)."""
from __future__ import annotations

from app.module1_spec_analyser.naming import (
    analyse_path,
    classify_operation,
    entity_for_path_param,
    parse_identifier_name,
    singularize,
    tokenize,
)


def test_tokenize_handles_snake_camel_and_kebab() -> None:
    assert tokenize("user_id") == ["user", "id"]
    assert tokenize("userId") == ["user", "id"]
    assert tokenize("UserID") == ["user", "id"]
    assert tokenize("user-id") == ["user", "id"]


def test_singularize_common_cases() -> None:
    assert singularize("orders") == "order"
    assert singularize("categories") == "category"
    assert singularize("addresses") == "address"
    assert singularize("status") == "status"


def test_parse_identifier_name() -> None:
    assert parse_identifier_name("user_id").entity == "user"
    assert parse_identifier_name("id").is_generic is True
    assert parse_identifier_name("username") is None
    assert parse_identifier_name("product_ids").is_plural is True


def test_analyse_path_item_endpoint() -> None:
    info = analyse_path("/orders/{order_id}")
    assert info.resource_entity == "order"
    assert info.is_item is True


def test_analyse_path_collection_endpoint() -> None:
    info = analyse_path("/orders")
    assert info.resource_entity == "order"
    assert info.is_item is False


def test_analyse_path_nested_resource() -> None:
    info = analyse_path("/users/{user_id}/orders/{order_id}")
    assert info.resource_entity == "order"
    assert info.qualified_entity == "user_order"


def test_analyse_path_action_verb() -> None:
    info = analyse_path("/orders/{order_id}/cancel")
    assert info.action == "cancel"
    assert info.acted_entity == "order"


def test_analyse_path_ignores_version_prefix() -> None:
    info = analyse_path("/v1/orders/{order_id}")
    assert info.resource_entity == "order"


def test_entity_for_path_param() -> None:
    assert entity_for_path_param("/orders/{order_id}/items/{id}", "id") == "item"
    assert entity_for_path_param("/orders/{order_id}", "order_id") == "order"


def test_classify_operation() -> None:
    assert classify_operation("POST", "/orders") == "create"
    assert classify_operation("GET", "/orders") == "list"
    assert classify_operation("GET", "/orders/{order_id}") == "read"
    assert classify_operation("PUT", "/orders/{order_id}") == "update"
    assert classify_operation("DELETE", "/orders/{order_id}") == "delete"
    assert classify_operation("POST", "/orders/{order_id}/cancel") == "action"
    assert classify_operation("POST", "/auth/login") == "authentication"

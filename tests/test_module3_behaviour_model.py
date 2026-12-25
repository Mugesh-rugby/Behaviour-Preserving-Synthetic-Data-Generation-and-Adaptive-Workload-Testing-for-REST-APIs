from __future__ import annotations

from app.module3_behaviour_engine.behaviour_model import BehaviourStateMachine, next_state_for, validate_role_sequence
from app.module3_behaviour_engine.models import BehaviourState


def test_valid_sequence_reaches_completed():
    assert validate_role_sequence(["register", "login", "list_products", "add_to_cart", "create_order", "read_order"]) == []


def test_order_before_login_is_an_invalid_transition():
    invalid = validate_role_sequence(["create_order"])
    assert invalid == ["create_order"]


def test_cart_before_any_product_selection_is_still_valid_from_browsing():
    """Browsing a list is sufficient precondition for add_to_cart (picking an item from a
    page doesn't require having viewed its detail page first)."""
    assert validate_role_sequence(["register", "login", "list_products", "add_to_cart"]) == []


def test_abandoning_workflow_stops_at_a_legitimate_abandon_point():
    machine = BehaviourStateMachine()
    for role in ["register", "login", "list_products", "add_to_cart"]:
        result = machine.apply(role)
        assert result.allowed
    assert machine.can_abandon_here()
    machine.abandon()
    assert machine.state == BehaviourState.WORKFLOW_ABANDONED
    assert machine.is_terminal()


def test_failed_workflow_state_is_terminal_and_distinct_from_abandonment():
    machine = BehaviourStateMachine()
    machine.fail()
    assert machine.state == BehaviourState.WORKFLOW_FAILED
    assert machine.is_terminal()


def test_next_state_for_unknown_transition_is_none():
    assert next_state_for(BehaviourState.UNAUTHENTICATED, "create_order") is None


def test_machine_does_not_mutate_state_on_invalid_transition():
    machine = BehaviourStateMachine()
    result = machine.try_transition("create_order")
    assert not result.allowed
    assert machine.state == BehaviourState.UNAUTHENTICATED

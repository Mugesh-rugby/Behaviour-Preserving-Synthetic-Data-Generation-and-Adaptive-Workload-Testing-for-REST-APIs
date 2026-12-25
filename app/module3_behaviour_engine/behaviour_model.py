"""A finite-state machine over :class:`BehaviourState` (Feature 5).

Why a finite-state machine rather than a general Markov chain: the set of
*legal* next actions at any point in a shopping session is determined by
preconditions (do we have a token yet? a selected product? a cart item?),
not by probability - creating an order before a user and a product exist is
not "unlikely", it is invalid, and must be structurally impossible rather
than merely rare. An FSM encodes that directly as a transition table. A
Markov chain is reintroduced only where randomness is actually appropriate
and easy to validate afterwards (see ``config.PersonaConfig.continue_probability``
and the think-time range) - this keeps the design "deterministic first,
probabilistic only where validated", as the brief asks for.

The transition table is keyed by *role* (the same role names
``persona_manager`` resolves), not by operation path, so it stays valid for
any spec the roles can be resolved against.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.module3_behaviour_engine.models import BehaviourState

# (current_state, role) -> state reached on a *successful* step.
# A role attempted from a state not present here is an invalid transition.
_TRANSITIONS: dict[tuple[BehaviourState, str], BehaviourState] = {
    (BehaviourState.UNAUTHENTICATED, "register"): BehaviourState.UNAUTHENTICATED,
    (BehaviourState.UNAUTHENTICATED, "login"): BehaviourState.AUTHENTICATED,
    (BehaviourState.AUTHENTICATED, "list_products"): BehaviourState.BROWSING,
    (BehaviourState.BROWSING, "list_products"): BehaviourState.BROWSING,
    (BehaviourState.BROWSING, "read_product"): BehaviourState.PRODUCT_SELECTED,
    (BehaviourState.PRODUCT_SELECTED, "read_product"): BehaviourState.PRODUCT_SELECTED,
    (BehaviourState.PRODUCT_SELECTED, "add_to_cart"): BehaviourState.CART_UPDATED,
    (BehaviourState.BROWSING, "add_to_cart"): BehaviourState.CART_UPDATED,  # browsing a list is enough to pick an item to add
    (BehaviourState.CART_UPDATED, "add_to_cart"): BehaviourState.CART_UPDATED,
    (BehaviourState.CART_UPDATED, "create_order"): BehaviourState.ORDER_CREATED,
    (BehaviourState.ORDER_CREATED, "read_order"): BehaviourState.WORKFLOW_COMPLETED,
    (BehaviourState.WORKFLOW_COMPLETED, "read_order"): BehaviourState.WORKFLOW_COMPLETED,
}

# States from which a workflow may legitimately end without having completed
# (Persona D: "Abandoning User" stops here, not a failure).
_ABANDONABLE_STATES = {
    BehaviourState.AUTHENTICATED,
    BehaviourState.BROWSING,
    BehaviourState.PRODUCT_SELECTED,
    BehaviourState.CART_UPDATED,
}


@dataclass
class TransitionResult:
    allowed: bool
    next_state: BehaviourState | None
    reason: str


class BehaviourStateMachine:
    """Tracks one session's state and validates each attempted role transition."""

    def __init__(self, initial_state: BehaviourState = BehaviourState.UNAUTHENTICATED) -> None:
        self.state = initial_state

    def try_transition(self, role: str) -> TransitionResult:
        """Check (without applying) whether ``role`` may be attempted from the current state."""
        next_state = _TRANSITIONS.get((self.state, role))
        if next_state is None:
            return TransitionResult(False, None, f"No transition defined for role '{role}' from state '{self.state.value}'.")
        return TransitionResult(True, next_state, f"'{role}' from '{self.state.value}' -> '{next_state.value}'.")

    def apply(self, role: str) -> TransitionResult:
        """Validate and, if allowed, move into the resulting state."""
        result = self.try_transition(role)
        if result.allowed:
            assert result.next_state is not None
            self.state = result.next_state
        return result

    def abandon(self) -> None:
        self.state = BehaviourState.WORKFLOW_ABANDONED

    def fail(self) -> None:
        self.state = BehaviourState.WORKFLOW_FAILED

    def can_abandon_here(self) -> bool:
        return self.state in _ABANDONABLE_STATES

    def is_terminal(self) -> bool:
        return self.state in {
            BehaviourState.WORKFLOW_COMPLETED,
            BehaviourState.WORKFLOW_ABANDONED,
            BehaviourState.WORKFLOW_FAILED,
        }


def next_state_for(state: BehaviourState, role: str) -> BehaviourState | None:
    """Public lookup used by ``workflow_builder`` to assign each step's target
    state without reaching into the private transition table directly."""
    return _TRANSITIONS.get((state, role))


def validate_role_sequence(role_sequence: list[str]) -> list[str]:
    """Replay a role sequence from ``UNAUTHENTICATED`` and return every role that
    would be an invalid transition (empty list = the whole sequence is valid)."""
    machine = BehaviourStateMachine()
    invalid: list[str] = []
    for role in role_sequence:
        result = machine.apply(role)
        if not result.allowed:
            invalid.append(role)
    return invalid

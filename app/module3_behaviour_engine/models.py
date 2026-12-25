"""Module 3's own intermediate model: workflow definitions, steps and results.

Kept as plain dataclasses, deliberately distinct from Module 1's Pydantic
contract and Module 2's relational model, for the same reason Module 2 keeps
its own model: this is a new kind of object (an executable workflow plan /
its execution outcome), not a re-shaped copy of either upstream model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal


# ---------------------------------------------------------------------------
# Behaviour model (Feature 5)
# ---------------------------------------------------------------------------
class BehaviourState(str, Enum):
    """States a simulated user session can be in.

    A finite-state machine (rather than e.g. a free-form Markov chain over
    raw endpoints) is the right fit here because the legal *next actions* at
    any point are determined by a small, enumerable set of preconditions
    (do we have a token? a selected product? a cart item?) rather than by
    probability alone - an order cannot be created before a product and a
    user exist, no matter how the dice land. A Markov chain over states would
    additionally need a transition *probability* table; this project starts
    deterministic (every legal transition the persona's step list calls for
    is taken), and reserves randomness for exactly two decisions that are
    safe to randomise and easy to validate afterwards: whether an
    "abandoning" persona stops at its configured state, and realistic
    think-time between requests. See ``behaviour_model.py`` for the transition
    table itself.
    """

    UNAUTHENTICATED = "unauthenticated"
    AUTHENTICATED = "authenticated"
    BROWSING = "browsing"
    PRODUCT_SELECTED = "product_selected"
    CART_UPDATED = "cart_updated"
    ORDER_CREATED = "order_created"
    WORKFLOW_COMPLETED = "workflow_completed"
    WORKFLOW_ABANDONED = "workflow_abandoned"
    WORKFLOW_FAILED = "workflow_failed"


# ---------------------------------------------------------------------------
# Workflow definition (Feature 3)
# ---------------------------------------------------------------------------
@dataclass
class StateExtraction:
    """One rule for pulling a value out of a step's HTTP response into session state.

    ``source_path`` uses the same dotted/bracket-index syntax Module 1 already
    reports in ``IdentifierBinding.produced_field`` (e.g. ``"id"``,
    ``"items[].id"``), so a binding Module 1 computed can be turned directly
    into an extraction rule without re-deriving anything.
    """

    state_key: str  # e.g. "user_id", "auth_token", "order_id"
    source_path: str
    required: bool = True  # if True and extraction fails, the step is a failure


@dataclass
class StateConsumption:
    """One rule for injecting a session-state value into a step's request."""

    state_key: str
    param_name: str
    location: Literal["path_parameter", "query_parameter", "request_body", "header"]
    required: bool = True


@dataclass
class WorkflowStep:
    """One HTTP call inside a workflow, plus what it needs from / gives to session state."""

    operation_key: str  # "POST /orders" - Module 1's node id, used verbatim
    method: str
    path: str
    operation_kind: str
    resource_entity: str | None
    consumes: list[StateConsumption] = field(default_factory=list)
    extracts: list[StateExtraction] = field(default_factory=list)
    target_state: BehaviourState | None = None  # the state reached on success
    basis: str = "dependency_edge"  # "dependency_edge" | "entry_point" | "credential_reuse"
    evidence_kind: str | None = None  # "documented" | "inferred" | None (entry points have none)
    confidence_score: float | None = None


@dataclass
class WorkflowDefinition:
    """A concrete, ordered sequence of steps for one persona."""

    persona_name: str
    steps: list[WorkflowStep] = field(default_factory=list)
    # operation_key (of a "credential_reuse" step, e.g. login) -> the operation_key
    # of the earlier step (e.g. register) whose request-body fields it should reuse.
    credential_sources: dict[str, str] = field(default_factory=dict)

    def operation_keys(self) -> list[str]:
        return [s.operation_key for s in self.steps]


# ---------------------------------------------------------------------------
# Execution results (Features 6-8)
# ---------------------------------------------------------------------------
@dataclass
class RequestResult:
    """The real, observed outcome of sending one HTTP request. Never fabricated:
    every field here is either read from an actual ``httpx`` response/exception
    or explicitly marked as not applicable."""

    operation_key: str
    method: str
    url: str
    status_code: int | None  # None when the request did not complete (timeout/connection error)
    response_time_ms: float
    success: bool  # 2xx/3xx status *and* no transport error
    sent: bool = True  # False when request validation prevented an HTTP call
    http_success: bool | None = None  # HTTP status outcome, separate from response parsing/extraction
    error_type: str | None = None  # "timeout" | "connection_error" | "invalid_json" | "missing_credential" | None
    error_detail: str | None = None
    extracted: dict[str, Any] = field(default_factory=dict)  # state_key -> value, for the report
    extraction_failures: list[str] = field(default_factory=list)  # state_keys that could not be extracted
    data_selections: dict[str, Any] = field(default_factory=dict)


@dataclass
class WorkflowExecutionResult:
    persona_name: str
    workflow_steps: list[str]  # all planned operation_keys, retained for compatibility
    request_results: list[RequestResult] = field(default_factory=list)
    executed_steps: list[str] = field(default_factory=list)
    skipped_steps: list[str] = field(default_factory=list)
    final_state: BehaviourState = BehaviourState.UNAUTHENTICATED
    completed: bool = False  # reached WORKFLOW_COMPLETED
    abandoned: bool = False  # persona chose to stop early (Persona D), not a failure
    failed: bool = False  # a required step could not be completed
    failure_reason: str | None = None
    abandonment_reason: str | None = None
    total_time_ms: float = 0.0

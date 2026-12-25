"""Turn a resolved persona role-sequence into a concrete :class:`WorkflowDefinition` (Feature 3).

This is where "stateful" becomes concrete: for every step, it works out
(from Module 1's *real* dependency bindings - never invented) which prior
step's response an identifier must come from, and which later step(s) need
it. A role that could not be resolved to any operation (``persona_manager``
returned ``None``) is dropped with its reason recorded, rather than the
workflow silently skipping ahead or crashing.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models.api_models import EndpointInfo
from app.module3_behaviour_engine.behaviour_model import next_state_for
from app.module3_behaviour_engine.config import PersonaConfig, SimulationConfig
from app.module3_behaviour_engine.dependency_processor import DependencyGraph
from app.module3_behaviour_engine.models import BehaviourState, StateConsumption, StateExtraction, WorkflowDefinition, WorkflowStep
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver

_TOKEN_FIELD_NAMES = {"access_token", "token", "id_token", "jwt", "auth_token"}


@dataclass
class BuildIssue:
    role: str
    reason: str


@dataclass
class BuildResult:
    workflow: WorkflowDefinition
    skipped_roles: list[BuildIssue]


def _find_token_field(endpoint: EndpointInfo) -> str | None:
    """Static (spec-time) search for a bearer-token-looking field in the endpoint's
    success response, so the extraction rule is visible in the built workflow
    definition itself rather than discovered ad hoc at execution time."""
    for response in endpoint.responses:
        if not response.status_code.startswith("2"):
            continue
        for schema in response.content.values():
            if schema is None:
                continue
            for name in schema.properties:
                if name.lower() in _TOKEN_FIELD_NAMES:
                    return name
    return None


def _entity_extractions(graph: DependencyGraph, operation_key: str) -> list[StateExtraction]:
    """Every (entity -> id) extraction this operation's *real* dependency edges justify,
    deduplicated by entity (the highest-confidence binding wins if more than one edge
    names the same entity)."""
    best: dict[str, tuple[float, StateExtraction]] = {}
    for edge in graph.edges_by_source.get(operation_key, []):
        for binding in edge.bindings:
            key = f"{binding.entity}_id"
            candidate = StateExtraction(state_key=key, source_path=binding.produced_field, required=False)
            if key not in best or binding.confidence_score > best[key][0]:
                best[key] = (binding.confidence_score, candidate)
    return [v[1] for v in best.values()]


def _entity_consumptions(graph: DependencyGraph, operation_key: str) -> list[StateConsumption]:
    best: dict[str, tuple[float, StateConsumption]] = {}
    for edge in graph.edges_by_target.get(operation_key, []):
        for binding in edge.bindings:
            key = f"{binding.entity}_id"
            candidate = StateConsumption(
                state_key=key,
                param_name=binding.consumed_field,
                location=binding.consumed_location,
                required=binding.consumer_required,
            )
            if key not in best or binding.confidence_score > best[key][0]:
                best[key] = (binding.confidence_score, candidate)
    return [v[1] for v in best.values()]


def build_workflow(
    persona: PersonaConfig, graph: DependencyGraph, config: SimulationConfig, resolver: PersonaRoleResolver | None = None
) -> BuildResult:
    """Build one :class:`WorkflowDefinition` for ``persona`` against ``graph``."""
    resolver = resolver or PersonaRoleResolver(graph, config)
    steps: list[WorkflowStep] = []
    skipped: list[BuildIssue] = []
    state = BehaviourState.UNAUTHENTICATED
    register_op_key: str | None = None

    # Every persona's example behaviour (Feature 4) starts at "login", but a
    # login needs credentials from *somewhere*: the brief's own worked example
    # (Feature 3) registers a user first. So a "register" step is implicitly
    # prepended whenever a persona's sequence logs in without having listed its
    # own registration step - the registered account's own email/password are
    # then reused for that login via "credential_reuse" below, since Module 2
    # cannot supply a password for an already-generated user (write-only
    # fields are never part of a persisted entity; see docs/module2_documentation.md).
    role_sequence = persona.role_sequence
    if "login" in role_sequence and "register" not in role_sequence:
        role_sequence = ["register", *role_sequence]

    for role in role_sequence:
        resolution = resolver.resolve(role)
        if resolution.endpoint is None:
            skipped.append(BuildIssue(role, resolution.reason))
            continue
        endpoint = resolution.endpoint
        next_state = next_state_for(state, role)
        if next_state is None:
            skipped.append(BuildIssue(role, f"No valid behaviour-model transition for role '{role}' from state '{state.value}'."))
            continue

        extracts = _entity_extractions(graph, endpoint.operation_key)
        consumes = _entity_consumptions(graph, endpoint.operation_key)

        credential_source_step: str | None = None
        if role == "login" and register_op_key is not None:
            credential_source_step = register_op_key
        if role == "register":
            register_op_key = endpoint.operation_key

        if role == "login":
            token_field = _find_token_field(endpoint)
            if token_field is not None:
                extracts.append(StateExtraction(state_key="auth_token", source_path=token_field, required=True))

        steps.append(
            WorkflowStep(
                operation_key=endpoint.operation_key,
                method=endpoint.method,
                path=endpoint.path,
                operation_kind=endpoint.operation_kind,
                resource_entity=endpoint.resource_entity,
                consumes=consumes,
                extracts=extracts,
                target_state=next_state,
                basis="credential_reuse" if credential_source_step else ("entry_point" if endpoint.operation_key in graph.entry_points else "dependency_edge"),
                evidence_kind=None,
            )
        )
        state = next_state

    credential_sources = {s.operation_key: register_op_key for s in steps if s.basis == "credential_reuse" and register_op_key is not None}
    workflow = WorkflowDefinition(persona_name=persona.name, steps=steps, credential_sources=credential_sources)
    return BuildResult(workflow=workflow, skipped_roles=skipped)

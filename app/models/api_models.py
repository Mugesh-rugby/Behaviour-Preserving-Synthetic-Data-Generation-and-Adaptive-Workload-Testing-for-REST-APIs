"""Pydantic models describing the Module 1 output (the *API model*).

The top-level :class:`AnalysisResult` is the versioned JSON contract consumed
by Modules 2-5. Keys whose value is ``None`` are omitted when serialised, and
:class:`SchemaNode` additionally omits empty/false defaults to stay compact.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
class Severity(str, Enum):
    ERROR = "error"  # fatal
    WARNING = "warning"  # non-fatal


class ValidationStatus(str, Enum):
    VALID = "valid"
    VALID_WITH_WARNINGS = "valid_with_warnings"
    INVALID = "invalid"


class Issue(BaseModel):
    """A single validation / analysis finding."""

    severity: Severity
    code: str
    message: str
    location: str | None = None  # JSON Pointer into the specification

    def key(self) -> tuple[str, str, str | None, str]:
        return (self.severity.value, self.code, self.location, self.message)


class ReferenceStats(BaseModel):
    total: int = 0
    resolved: int = 0
    unresolved: int = 0
    external: int = 0

    @property
    def resolution_rate(self) -> float | None:
        local = self.resolved + self.unresolved
        return round(self.resolved / local, 4) if local else None


class ValidationReport(BaseModel):
    status: ValidationStatus
    is_valid: bool
    errors: list[Issue] = Field(default_factory=list)
    warnings: list[Issue] = Field(default_factory=list)
    reference_stats: ReferenceStats = Field(default_factory=ReferenceStats)


class ServerInfo(BaseModel):
    url: str
    description: str | None = None


class TagInfo(BaseModel):
    name: str
    description: str | None = None


class ApiMetadata(BaseModel):
    openapi_version: str | None = None
    title: str | None = None
    description: str | None = None
    version: str | None = None
    servers: list[ServerInfo] = Field(default_factory=list)
    tags: list[TagInfo] = Field(default_factory=list)
    security_scheme_names: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
_FLAG_KEYS = {"nullable", "read_only", "write_only", "deprecated", "circular", "truncated", "unresolved"}


class SchemaNode(BaseModel):
    """A resolved (``$ref``-expanded) JSON Schema / OpenAPI Schema Object."""

    type: str | None = None
    types: list[str] | None = None  # only when several non-null types are declared (3.1)
    format: str | None = None
    description: str | None = None
    ref: str | None = None  # original $ref string
    ref_name: str | None = None  # last segment of $ref
    nullable: bool = False
    read_only: bool = False
    write_only: bool = False
    deprecated: bool = False
    enum: list[Any] | None = None
    default: Any = None
    example: Any = None
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: bool | float | None = None
    exclusive_maximum: bool | float | None = None
    multiple_of: float | None = None
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    min_items: int | None = None
    max_items: int | None = None
    unique_items: bool | None = None
    properties: dict[str, "SchemaNode"] = Field(default_factory=dict)
    required_fields: list[str] = Field(default_factory=list)
    items: "SchemaNode | None" = None
    additional_properties: "bool | SchemaNode | None" = None
    all_of: list["SchemaNode"] = Field(default_factory=list)
    one_of: list["SchemaNode"] = Field(default_factory=list)
    any_of: list["SchemaNode"] = Field(default_factory=list)
    discriminator: str | None = None
    circular: bool = False  # recursion stopped: schema refers back to itself
    truncated: bool = False  # recursion stopped: depth limit reached
    unresolved: bool = False  # $ref could not be resolved
    extensions: dict[str, Any] = Field(default_factory=dict)  # x-* vendor extensions

    @model_serializer(mode="wrap")
    def _compact(self, handler):  # type: ignore[no-untyped-def]
        data = handler(self)
        compact: dict[str, Any] = {}
        for key, value in data.items():
            if value is None or value == [] or value == {}:
                continue
            if key in _FLAG_KEYS and value is False:
                continue
            compact[key] = value
        return compact


SchemaNode.model_rebuild()


class FlatField(BaseModel):
    """One property of a schema, flattened to a dotted path (``items[].product_id``)."""

    path: str
    name: str
    type: str | None = None
    item_type: str | None = None
    format: str | None = None
    required: bool = False
    nullable: bool = False
    read_only: bool = False
    write_only: bool = False
    in_array: bool = False
    identifier_entity: str | None = None  # entity hinted by the field name, e.g. "user"
    is_generic_identifier: bool = False  # plain "id"/"uuid"


class SchemaCatalogueEntry(BaseModel):
    schema_id: str
    kind: Literal["component", "request_body", "response"]
    name: str | None = None
    operation_key: str | None = None
    operation_id: str | None = None
    status_code: str | None = None
    media_type: str | None = None
    schema_node: SchemaNode
    raw_definition: dict[str, Any] | None = None  # original, unresolved definition (components only)
    used_by: list[str] = Field(default_factory=list)  # operation keys referencing the component
    fields: list[FlatField] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
class ParameterInfo(BaseModel):
    name: str
    location: str  # path | query | header | cookie
    required: bool = False
    description: str | None = None
    deprecated: bool = False
    schema_node: SchemaNode | None = None


class RequestBodyInfo(BaseModel):
    required: bool = False
    description: str | None = None
    content: dict[str, SchemaNode | None] = Field(default_factory=dict)


class LinkInfo(BaseModel):
    """An OpenAPI Link Object: an *explicitly documented* relationship."""

    name: str
    operation_id: str | None = None
    operation_ref: str | None = None
    parameters: dict[str, str] = Field(default_factory=dict)
    request_body: Any = None
    description: str | None = None


class ResponseInfo(BaseModel):
    status_code: str
    description: str | None = None
    content: dict[str, SchemaNode | None] = Field(default_factory=dict)
    headers: dict[str, SchemaNode | None] = Field(default_factory=dict)
    links: list[LinkInfo] = Field(default_factory=list)


class SecuritySchemeInfo(BaseModel):
    """Declared security scheme. Only metadata - never credentials."""

    name: str
    type: str  # http | apiKey | oauth2 | openIdConnect | mutualTLS
    category: str  # http_bearer | http_basic | http_other | api_key | oauth2 | openid_connect | mutual_tls | unknown
    scheme: str | None = None
    bearer_format: str | None = None
    api_key_in: str | None = None
    api_key_name: str | None = None
    oauth_flows: dict[str, dict[str, Any]] = Field(default_factory=dict)
    openid_connect_url: str | None = None
    description: str | None = None


class OperationSecurity(BaseModel):
    mode: Literal["inherited", "overridden", "disabled", "none"]
    auth_required: bool
    allows_anonymous: bool = False
    requirements: list[dict[str, list[str]]] = Field(default_factory=list)  # OR of ANDs
    schemes_used: list[str] = Field(default_factory=list)
    scheme_categories: list[str] = Field(default_factory=list)


class EndpointInfo(BaseModel):
    operation_key: str  # "POST /orders" - unique node id used throughout the model
    operation_id: str
    operation_id_generated: bool = False
    path: str
    method: str
    summary: str | None = None
    description: str | None = None
    tags: list[str] = Field(default_factory=list)
    deprecated: bool = False
    operation_kind: str = "other"
    resource_entity: str | None = None
    parameters: list[ParameterInfo] = Field(default_factory=list)
    request_body: RequestBodyInfo | None = None
    responses: list[ResponseInfo] = Field(default_factory=list)
    security: OperationSecurity


# ---------------------------------------------------------------------------
# Dependencies and graph
# ---------------------------------------------------------------------------
class EvidenceItem(BaseModel):
    kind: str  # producer | consumer | type_check | ambiguity | documented_link | note
    description: str


class IdentifierBinding(BaseModel):
    """One concrete identifier flowing from a producer operation to a consumer operation."""

    entity: str
    produced_field: str | None = None  # JSON path in the producer response, if documented
    consumed_field: str
    consumed_location: Literal["path_parameter", "query_parameter", "request_body"]
    consumer_required: bool = False
    producer_basis: Literal[
        "documented_link",
        "response_schema_field",
        "response_schema_ref",
        "collection_listing",
        "resource_naming",
    ]
    confidence_score: float
    evidence: list[EvidenceItem] = Field(default_factory=list)


class DependencyEdge(BaseModel):
    source: str  # producer operation_key
    target: str  # consumer operation_key
    source_operation_id: str
    target_operation_id: str
    relationship_type: str
    evidence_kind: Literal["documented", "inferred"]
    identifiers: list[str] = Field(default_factory=list)
    bindings: list[IdentifierBinding] = Field(default_factory=list)
    confidence_score: float
    confidence_level: Literal["high", "medium", "low"]
    ambiguous: bool = False
    explanation: str


class AmbiguousRelation(BaseModel):
    consumer: str
    entity: str
    consumed_field: str
    candidate_producers: list[str]
    note: str


class UnresolvedRelation(BaseModel):
    """An identifier that could not be tied to a producer (and why)."""

    operation_key: str
    field: str
    location: str
    entity: str | None = None
    reason: str


class DependencyReport(BaseModel):
    edges: list[DependencyEdge] = Field(default_factory=list)
    ambiguous: list[AmbiguousRelation] = Field(default_factory=list)
    unresolved: list[UnresolvedRelation] = Field(default_factory=list)


class GraphNode(BaseModel):
    id: str
    operation_id: str
    method: str
    path: str
    summary: str | None = None
    tags: list[str] = Field(default_factory=list)
    operation_kind: str
    resource_entity: str | None = None
    auth_required: bool = False


class GraphEdge(BaseModel):
    source: str
    target: str
    relationship_type: str
    evidence_kind: str
    confidence_level: str
    confidence_score: float
    ambiguous: bool
    identifiers: list[str] = Field(default_factory=list)
    explanation: str


class GraphModel(BaseModel):
    directed: bool = True
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


class GraphAnalysis(BaseModel):
    node_count: int
    edge_count: int
    independent_operations: list[str]
    operations_without_incoming: list[str]
    operations_without_outgoing: list[str]
    workflow_entry_points: list[str]
    workflow_completion_points: list[str]
    weakly_connected_components: int
    is_dag: bool
    cycles: list[list[str]]
    cycle_count: int
    cycles_truncated: bool = False
    cyclic_groups: list[list[str]]  # strongly connected components with >1 operation
    documented_edge_count: int
    inferred_edge_count: int
    ambiguous_edge_count: int
    confidence_distribution: dict[str, int]
    execution_layers: list[list[str]]  # suggested ordering for Module 3 (cycles collapsed)
    longest_path: list[str] | None = None  # only for acyclic graphs


# ---------------------------------------------------------------------------
# Top level result
# ---------------------------------------------------------------------------
class AuthSchemeSummary(BaseModel):
    name: str
    type: str
    category: str


class ApiSummary(BaseModel):
    api_title: str | None = None
    api_version: str | None = None
    openapi_version: str | None = None
    endpoint_count: int = 0
    http_method_distribution: dict[str, int] = Field(default_factory=dict)
    component_schema_count: int = 0
    schema_catalogue_count: int = 0
    authentication_schemes: list[AuthSchemeSummary] = Field(default_factory=list)
    validation_status: ValidationStatus
    error_count: int = 0
    warning_count: int = 0
    dependency_count: int = 0
    reference_resolution_rate: float | None = None


class SourceInfo(BaseModel):
    type: Literal["upload", "path", "url", "inline"] = "inline"
    name: str | None = None
    format: Literal["json", "yaml"] | None = None
    size_bytes: int | None = None


class AnalysisOptions(BaseModel):
    continue_on_error: bool = False
    min_dependency_confidence: float


class AnalysisMeta(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    analysis_id: str
    generated_at: str
    processing_time_ms: float
    analyser_version: str
    analysis_performed: bool  # False when fatal validation errors stopped the analysis
    source: SourceInfo
    options: AnalysisOptions


class AnalysisResult(BaseModel):
    """Versioned output contract of Module 1."""

    contract_name: str
    contract_version: str
    meta: AnalysisMeta
    summary: ApiSummary
    api_metadata: ApiMetadata
    validation: ValidationReport
    security_schemes: list[SecuritySchemeInfo] = Field(default_factory=list)
    endpoints: list[EndpointInfo] = Field(default_factory=list)
    schemas: list[SchemaCatalogueEntry] = Field(default_factory=list)
    dependencies: list[DependencyEdge] = Field(default_factory=list)
    ambiguous_relations: list[AmbiguousRelation] = Field(default_factory=list)
    unresolved_relations: list[UnresolvedRelation] = Field(default_factory=list)
    graph: GraphModel = Field(default_factory=GraphModel)
    graph_analysis: GraphAnalysis | None = None

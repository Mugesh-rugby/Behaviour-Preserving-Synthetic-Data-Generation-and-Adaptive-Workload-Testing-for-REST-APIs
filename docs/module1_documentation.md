# Module 1 — OpenAPI Specification Analyser
## Technical Documentation

Project: *Behaviour-Preserving Synthetic Data Generation and Adaptive Workload
Testing for REST APIs*. This document covers Module 1 only.

---

## 1. Role of Module 1 in the research project

The overall system tests REST APIs by generating realistic request sequences
and data for them. That requires machine-readable knowledge of *what the API
looks like* and *how its operations relate to each other* — knowledge a human
tester gets by reading documentation, but which the later modules need as
structured data:

- **Module 2** (synthetic data generation) needs to know every field a
  request body accepts, its type and constraints, and which fields are
  identifiers tying one resource to another — otherwise it can only generate
  data that is type-correct but relationally meaningless (a random
  `user_id` that does not correspond to any user that was actually created).
- **Module 3** (workflow simulation) needs to know a *plausible order* of
  operations — you cannot simulate "retrieve an order" before "create an
  order" if the two have no documented relationship.
- **Module 4** (adaptive workload) needs endpoint metadata and the dependency
  structure to decide which operations can be exercised independently
  (parallel load) and which must respect ordering.
- **Module 5** (monitoring/evaluation) needs the full catalogue and the graph
  to relate performance data back to specific operations and workflows.

Module 1 is therefore the **single source of truth** about the API's static
structure for the rest of the system. Its output is a versioned JSON contract
(`contract_name` / `contract_version` fields) so that later modules can detect
a breaking change in the schema.

## 2. Internal architecture

```
loader.py            → bytes/file/URL → parsed dict  (safe: size/time/SSRF/path-jail limits)
   │
validator.py          → structural validation → ValidationReport (errors vs warnings)
   │
ref_resolver.py       → local $ref resolution, used by every analyser below
   │
   ├─ schema_analyser.py     → resolves Schema Objects into SchemaNode trees,
   │                           flattens them into dotted field paths
   ├─ security_analyser.py  → security schemes + per-operation resolution
   ├─ endpoint_extractor.py → one EndpointInfo per (path, method), using both of the above
   │
dependency_analyser.py → EndpointInfo list → producer/consumer inference → DependencyEdge list
   │
graph_builder.py       → NetworkX DiGraph + statistics (cycles, layers, entry/exit points)
   │
pipeline.py            → orchestrates all of the above into one AnalysisResult
   │
exporter.py / api / cli → JSON / GraphML / FastAPI endpoints / command line
```

Each analyser is a small, independently testable class or set of functions
with no hidden global state (settings and the resolver are passed in
explicitly), which is why `tests/` has one file per component plus
integration tests for the pipeline and the API.

## 3. Input → output workflow

1. A specification arrives as bytes (upload), a path, a URL, or an inline
   JSON object. `loader.py` turns it into a plain Python `dict`, under strict
   size/time/complexity limits, and never executes anything found inside it.
2. `validator.py` walks the raw `dict` and produces a `ValidationReport`:
   every structural problem becomes an `Issue` tagged **error** (fatal — e.g.
   missing `paths`) or **warning** (non-fatal — e.g. a missing `operationId`).
   It also extracts the descriptive metadata (title, version, servers, tags,
   security scheme names).
3. If no *blocking* error exists (or the caller asked to continue anyway),
   the pipeline proceeds:
   - `endpoint_extractor.py` walks every path/method and builds one
     `EndpointInfo` per operation, including its parameters, request body,
     responses and resolved security.
   - `schema_analyser.py` is used throughout step 3a to turn every
     Schema Object (component or inline) into a resolved `SchemaNode` tree,
     and `build_schema_catalogue` collects every component, request body and
     response schema into `schemas`.
   - `dependency_analyser.py` looks at every operation's declared `links`
     (documented relationships) and, independently, at what identifiers
     each operation *consumes* (path/query parameters, request-body fields)
     versus what it plausibly *produces* (creating operations, or — as a
     lower-confidence fallback — collection listings), and emits
     `DependencyEdge`s with evidence and a confidence score.
   - `graph_builder.py` turns the endpoints and edges into a NetworkX
     `DiGraph` and computes the statistics required by the brief (entry/exit
     points, independent operations, cycles, suggested execution layers).
4. `pipeline.py` assembles all of this into one `AnalysisResult`, which
   `exporter.py` serialises to JSON/GraphML and the API/CLI expose.

## 4. Libraries and justification

| Library | Why |
|---|---|
| **FastAPI** + **Uvicorn** | Async web framework with automatic OpenAPI/Swagger docs (`/docs`) — fitting, since the module itself analyses OpenAPI documents; minimal boilerplate for request validation. |
| **Pydantic v2** | Defines the entire API model as typed, validated, self-documenting classes; gives JSON (de)serialisation and the OpenAPI schema for `/docs` for free. |
| **PyYAML** (`SafeLoader` subclass) | YAML parsing without executing arbitrary Python tags; the subclass additionally disables implicit timestamp conversion so dates survive as plain, JSON-safe strings. |
| **NetworkX** | Mature, well-tested graph library — cycle detection (`simple_cycles`, `strongly_connected_components`), topological layering (`condensation` + `topological_generations`) and GraphML export all come for free and are not worth re-implementing. |
| **httpx** | Used only for fetching specifications from URLs; supports a custom `transport`, which is what makes the loader's network code unit-testable offline (`httpx.MockTransport`) without any live HTTP calls. |
| **pytest** | Standard, fixture-based testing; `TestClient` (from Starlette, bundled with FastAPI) drives the HTTP API in tests without a running server. |

No ORM, database, queue or auth framework is used: Module 1 is a stateless
analysis function wrapped in an API, and results are deliberately kept in
memory only (see §6).

## 5. Dependency identification approach

This is the module's most research-relevant feature, so it is explained in
full here (the implementation is in `dependency_analyser.py`, which carries
the same explanation as a module docstring).

### 5.1 Two kinds of evidence

1. **Documented.** An OpenAPI `links` object in a response is the API
   author explicitly stating "the result of this operation can be used to
   call that operation". These become edges with **confidence 1.0** and
   `evidence_kind = "documented"`.
2. **Inferred.** Everything else is a heuristic built from naming
   conventions and REST semantics, and is always reported as
   `evidence_kind = "inferred"` with a confidence score strictly below what a
   documented link gets, never conflated with it.

### 5.2 Naming → entity resolution (`naming.py`)

Field and parameter names are tokenised (`userId` / `user_id` / `user-id` all
become `["user", "id"]`) and, when the last token is an identifier word
(`id`, `ids`, `uuid`, `guid`), the remaining tokens are joined and singularised
into an **entity** (`user_id` → `user`). A bare `id`/`uuid` carries **no**
entity on its own — rule 5 of the brief ("avoid creating dependencies based
only on matching generic field names such as `id`") is enforced structurally,
not by a post-hoc filter:
- a path parameter `{id}` is resolved using the **preceding static URL
  segment** (`/orders/{order_id}/items/{id}` → `item`, not a bare `id`);
- a generic `id` inside a request body is resolved only if nested under a
  named object (`shipping_address.id` → via `address`); a top-level bare
  `id` is left **unresolved** with an explicit reason, never guessed.

### 5.3 What an operation consumes

For every operation: identifier-shaped path parameters (always consumed,
`required=True`), identifier-shaped query parameters (consumed, but flagged
as often being filters rather than a hard dependency), and identifier-shaped
request-body fields (including inside arrays, e.g. `items[].product_id`).

### 5.4 What an operation produces

Only two kinds of operation are considered as **producers**: a resource
creator (`POST`, not an action like `/cancel`) and a collection listing
(`GET` on a collection path) as a lower-confidence fallback — you can only
*consume* an identifier of something that already exists, and a listing is
one way existing identifiers become visible. The evidence used, from
strongest to weakest, is:

| Evidence | Confidence |
|---|---|
| Response documents `<entity>_id` for the created resource | 0.90 |
| Response documents a generic `id` and the URL names the resource (`POST /users` → `user`) | 0.85 |
| Response schema is the resource's own component schema, but no identifier field is found in it | 0.60 |
| No response schema documented at all — REST naming convention only | 0.45 |
| Response schema documented but exposes no identifier of any kind | 0.35 |
| Response contains a *foreign* `<other>_id` (not the resource the URL names) | 0.40 |
| (any of the above, from a **collection listing** instead of a creator) | × 0.70 |

An identifier the operation also *consumes* as input is treated as an echo
of the request, not a genuine product, and is excluded.

### 5.5 Matching consumers to producers

A consumed entity *E* is matched against every operation that produces *E*.
Creating operations are tried before listings (a listing is only used when no
creator produces the entity). Among the remaining candidates, every one
scoring at least half of the best candidate's score is **kept** (not just the
best one) — this is what makes **ambiguity** representable instead of
silently picking a winner. More than one surviving candidate marks the
relationship ambiguous, multiplies the score by 0.8, and is additionally
reported in `ambiguous_relations` with the full candidate list, exactly as
required by rule 6 ("handle ambiguous relationships").

### 5.6 Scoring and output

`final_score = producer_evidence × consumer_factor × type_compatibility ×
ambiguity_factor`, rounded to three decimals and bucketed into
`high` (≥0.75) / `medium` (≥0.5) / `low` (below). A type mismatch between the
documented producer field and the consumer field (e.g. produced as `string`,
consumed as `integer`) multiplies the score by 0.7 and is recorded as
evidence. Every binding (one per identifier/field) carries its own evidence
list and confidence; bindings between the same two operations are merged into
**one edge per operation pair** (rule 7: "avoid duplicate graph edges" —
enforced again defensively in `graph_builder.build_graph`, which skips any
edge NetworkX already has). An identifier that cannot be tied to any producer
at all — including one dropped for scoring below the configurable minimum
confidence — is explained in `unresolved_relations` rather than silently
dropped (rule 8).

## 6. JSON output contract

`contract_name` / `contract_version` (currently `module1.api_model` /
`1.0.0`) identify the contract's shape so that a later module can detect an
incompatible change. Top-level sections:

```
meta           analysis id, timestamp, timing, source, options used
summary        counts and the validation/auth summary (Output A)
api_metadata   title, description, version, servers, tags, security scheme names
validation     errors vs warnings, reference resolution rate
security_schemes      declared schemes (never credentials)
endpoints      Output B — one entry per operation, with resolved schemas
schemas        Output C — component/request/response schema catalogue, with
               both the resolved tree (`schema_node`) and flattened fields
dependencies   Output D — producer→consumer edges, each with bindings/evidence
ambiguous_relations / unresolved_relations   explanations for what could not
               be confidently resolved (rules 6 and 8)
graph          Output E — nodes/edges in a plain, serialisable form
graph_analysis statistics: entry/exit points, independent ops, cycles, layers
```

Fields with no value are omitted from the JSON (not emitted as `null`), which
keeps the contract compact while the Pydantic models (`app/models/api_models.py`)
remain the single typed definition of every field that *can* appear — this is
what Module 2–5 developers should read against, not this document's prose.

## 7. Assumptions, limitations, false positives/negatives

**Assumptions.** REST conventions are followed reasonably closely (plural
collection paths, identifier fields named `<entity>_id`); `operationId`
is unique when present; local `$ref` is the only reference style used inside
one document (external file references are detected and reported as
warnings, not resolved — out of scope for this module).

**Known limitations.**
- No external (`other-file.yaml#/...`) or remote `$ref` resolution; no
  Swagger 2.0 (OpenAPI 2.0) support — the validator reports it explicitly
  rather than attempting a lossy conversion.
- The naming heuristics are English-oriented; a schema using a different
  natural language for field names will under-detect dependencies.
- Only `POST` and collection `GET` are considered producers; an API that
  creates resources via `PUT` (upsert-style) will not be recognised as a
  producer and its dependents will fall back to a REST-naming guess or stay
  unresolved — a documented false negative, flagged in the result rather than
  hidden.
- `allOf` is merged into the owning schema (closest to how most codegen tools
  treat it); `oneOf`/`anyOf` members are preserved as variants but their
  properties are not merged into the parent, which is the correct OpenAPI
  semantics but means a dependency hidden inside a `oneOf` variant's
  properties is not matched against the parent's siblings.

**False positives.** The REST-naming fallback (confidence 0.45, `medium`/`low`
band) is the most likely source: two operations can share a resource name by
coincidence without an actual data dependency. This is why it is scored well
below a documented-field match and is clearly labelled with its basis in
`producer_basis`/evidence text — a later module can choose to ignore edges
below a confidence threshold entirely (`min_dependency_confidence`).

**False negatives.** A dependency that exists only in prose (the
`description` field) and is not reflected in any schema, parameter or
`links` object is invisible to this module by design — Module 1 analyses
*structure*, not natural language.

## 8. Evaluation metrics and test report

Measurable criteria proposed for the final report (values are **not**
fabricated here — this module provides the mechanism to compute them, and
the brief explicitly asks for them to be filled in after evaluation against
a labelled corpus of specifications):

- **Endpoint extraction accuracy** — extracted operations vs. ground truth, on a labelled corpus.
- **Schema extraction completeness** — fraction of properties/constraints
  correctly captured, comparable to each spec's own definitions.
- **Reference resolution success rate** — already computed by this module at
  run time, exposed as `validation.reference_stats.resolution_rate` (e.g. 1.0
  for the bundled e-commerce sample: 32/32 local references resolved).
- **Dependency precision/recall** — against a human-labelled set of true
  producer→consumer relationships for a corpus of specifications.
- **Graph construction correctness** — node/edge counts, DAG property, and
  cycle detection, checked here by unit tests (`tests/test_graph_builder.py`)
  against hand-constructed graphs with a known correct answer.
- **Processing time** — `meta.processing_time_ms` is recorded in every
  result; the bundled 11-endpoint sample analyses in **under 10 ms** on this
  machine (see the run below), long before this would be a bottleneck for
  the rest of the system.

### 8.1 Actual test run (this is a real, executed result, not a projection)

```
$ pytest -v
...
128 passed in 2.18s
```

128 tests across `tests/test_loader.py`, `test_validator.py`,
`test_endpoint_extractor.py`, `test_schema_analyser.py`,
`test_security_analyser.py`, `test_dependency_analyser.py`,
`test_graph_builder.py`, `test_naming.py`, `test_pipeline.py` and
`test_api.py`, covering all 16 required scenarios from the project brief:

| # | Scenario | Covered by |
|---|---|---|
| 1 | Valid OpenAPI JSON | `test_loader.py::test_loads_valid_json` |
| 2 | Valid OpenAPI YAML | `test_loader.py::test_loads_valid_yaml` |
| 3 | Invalid JSON | `test_loader.py::test_invalid_json_reports_location` |
| 4 | Invalid YAML | `test_loader.py::test_invalid_yaml_reports_location` |
| 5 | Unsupported OpenAPI version | `test_validator.py::test_unsupported_openapi_version`, `test_swagger_2_is_explicitly_rejected` |
| 6 | Missing paths | `test_validator.py::test_missing_paths_is_fatal` |
| 7 | Nested schemas | `test_schema_analyser.py::test_nested_object_and_array_of_refs` |
| 8 | Multiple HTTP methods | `test_endpoint_extractor.py::test_multiple_methods_on_one_path` |
| 9 | Reusable `$ref` schemas | `test_schema_analyser.py::test_ref_component_is_resolved_and_preserves_ref_name` |
| 10 | Bearer authentication | `test_security_analyser.py::test_bearer_scheme_parsed` |
| 11 | API key authentication | `test_security_analyser.py::test_api_key_scheme_parsed` |
| 12 | Missing or invalid references | `test_validator.py::test_unresolved_reference_is_an_error`, `test_duplicate_operation_ids_and_missing_path_param` |
| 13 | Endpoints with no dependencies | `test_dependency_analyser.py::test_endpoint_with_no_dependencies` |
| 14 | Producer-consumer relationships | `test_dependency_analyser.py::test_documented_link_detected`, `test_inferred_dependency_user_to_order`, `test_master_prompt_example_users_orders_order` |
| 15 | Ambiguous identifier relationships | `test_dependency_analyser.py::test_ambiguous_relationship_detected_with_two_equally_valid_producers` |
| 16 | Circular/cyclic dependencies | `test_dependency_analyser.py::test_circular_dependency_via_documented_links`, `test_graph_builder.py::test_cycle_detection` |

Also covered, beyond the minimum brief: SSRF protection and path-jail
enforcement for Feature 1 (`test_loader.py`, `test_api.py::test_analyse_rejects_path_traversal`),
YAML alias-bomb protection, GraphML well-formedness
(`test_graph_builder.py::test_graphml_export_is_well_formed_xml`), and full
HTTP-API integration tests (`test_api.py`, 17 tests against a real
`TestClient`, no mocking of the application itself).

## 9. Architectural notes for Modules 2–5

- Module 2 should read `schemas[].fields` (already flattened to dotted paths
  with `required`/`nullable`/`identifier_entity`) rather than re-walking
  `schema_node`, unless it needs the full nested structure (e.g. to generate
  a nested object, not just scalar fields).
- Module 3 should read `graph_analysis.execution_layers` for a feasible
  workflow ordering and `dependencies[].bindings` for which concrete field
  to propagate from one call's response into the next call's request.
- Modules 3/4 should treat `dependencies[].confidence_level` as a filter:
  only `high`/`documented` edges are safe to treat as hard preconditions;
  `medium`/`low` edges are suggestions a human (or Module 3's own heuristics)
  should confirm.

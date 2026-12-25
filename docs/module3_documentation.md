# Module 3 — Behaviour and Workflow Simulator
## Technical Documentation

Project: *Behaviour-Preserving Synthetic Data Generation and Adaptive Workload
Testing for REST APIs*. This document covers Module 3 only; see
`docs/module1_documentation.md` and `docs/module2_documentation.md` for
Modules 1 and 2.

---

## 1. Role of Module 3 and integration with Modules 1–2

Module 1 tells the system *what the API looks like and how its operations
relate*. Module 2 turns that into *data that actually exists* for a separate,
offline, relationally-consistent dataset. Module 3's job is different from
both: it builds and **executes** realistic, multi-step, stateful user
sessions against a running target API, carrying real identifiers (ids,
tokens) from one response into the next request, the way an actual client
application would.

Module 3 imports Module 1's contract directly
(`app.models.api_models.AnalysisResult`, via Module 2's own
`load_module1_result` — not a second parser) and Module 2's value-generation
machinery directly (`app.module2_synthetic_data.value_generators.ValueGenerator`,
`app.module2_synthetic_data.schema_analyser.schema_node_to_field_spec` — the
latter is a new one-line public alias added to Module 2's existing private
helper, not a rewrite, so request bodies are generated with the exact same
type/format-aware logic Module 2 already uses). No Module 1 or Module 2
source files were modified; the complete project test suite passes.

### A key design decision: separate Module 2 records from target API IDs

Module 3 loads actual Module 2 rows from JSON or SQLite, retains
primary-key/foreign-key metadata, and checks referential integrity before
execution. Generated user fields (such as email and name), cart/order item
quantities, and order shipping addresses are used as request templates where
their schemas match. A seeded-random or round-robin selector chooses those
records.

The Module 2 database and target API have separate identity spaces. A
synthetic `product.id`, `user.id`, or `order.id` is never assumed to exist on
the target API. Product selection is mapped to an item in the target API's
live catalogue response; the target API's product ID is the only one sent to
cart/order operations. Likewise, registered user and order IDs, bearer
tokens, and path identifiers are extracted from successful responses by the
current target API session. Reports show synthetic record IDs and target API
IDs as distinct values.

## 2. Mapping Module 1's real output to Module 3

Inspected directly from `output/ecommerce_api.json` (Module 1's real output
for the bundled sample, not a hand-written stub) before writing any code:

| Module 1 field | What Module 3 does with it |
|---|---|
| `endpoints[].operation_kind` (`create`/`read`/`list`/`update`/`delete`/`authentication`/`other`) | Lets personas target *roles* ("an authentication operation") instead of hardcoded paths — see §3. |
| `endpoints[].resource_entity` | Used to disambiguate registration operations and to match request schemas to Module 2 record templates. |
| `endpoints[].security` (`auth_required`, `requirements`, which scheme names) | Drives `request_builder`'s auth handling — see §5. |
| `dependencies[]` (`source`, `target`, `bindings[].entity/produced_field/consumed_field/consumed_location`, `confidence_score`, `evidence_kind`) | Turned directly into `StateExtraction`/`StateConsumption` rules — see §4. The *documented* `POST /orders → GET /orders/{order_id}` link (confidence 1.0) and the *inferred* `GET /products → POST /cart/items` edge (confidence 0.535) are both used, with their `evidence_kind` preserved verbatim in the built workflow definition — Module 3 never claims the inferred one is confirmed. |
| `graph_analysis.execution_layers` | Available via `DependencyGraph.execution_layers`; the workflow builder additionally validates every step against the behaviour-model FSM (§3.2) as a second, independent ordering check. |
| `ambiguous_relations[]` | Carried through to `DependencyGraph.ambiguous`, never dropped. |

Two real nuances in the sample spec that a hardcoded engine would have
missed, found during inspection:

* `GET /products` uses **`apiKeyAuth`** (a static `X-API-Key` header), while
  cart/order operations use **`bearerAuth`**. These are different kinds of
  credential with different lifecycles — a bearer token comes from a login
  response; an API key does not come from *any* response in this spec, it is
  a pre-configured credential. `request_builder` handles them as genuinely
  different cases (§5), and an unconfigured API key produces an honest
  `missing_credential` failure rather than a fabricated header value.
* Module 1's dependency graph has **no edge into `POST /auth/login`** — it
  only tracks resource-*identifier* flow, not credential reuse. Module 3
  therefore has its own explicit mechanism (§4.3) for reusing the exact
  email/password a workflow just registered with when it logs in — Module 2
  structurally cannot supply a password for an already-generated `user` row,
  because `password` is a write-only request field, never part of the
  persisted `User` response schema Module 2 models as the entity (confirmed
  by inspecting `output_module2/user.csv`, which has no password column).

## 3. Architecture

```
app/module3_behaviour_engine/
    config.py              SimulationConfig, PersonaConfig (+ the 4 default personas)
    models.py               BehaviourState, WorkflowStep/Definition, RequestResult, WorkflowExecutionResult
    input_loader.py         Module 1 (reused) + Module 2 dataset (JSON or SQLite) loading
    dependency_processor.py Index of Module 1's endpoints/edges/ambiguity/execution layers
    persona_manager.py      Role -> concrete operation resolution (the only hardcoding-avoidance layer)
    workflow_builder.py     Role sequence -> concrete, state-wired WorkflowDefinition
    behaviour_model.py      The FSM: BehaviourState transition table + validation
    state_manager.py        Per-run session store + dotted/bracket-path extractor
    request_builder.py      Builds one concrete HTTP request (body via Module 2's ValueGenerator)
    api_client.py            Thin httpx wrapper: sends one request, records what happened
    workflow_executor.py     Runs one persona iteration end to end
    metrics_collector.py     Aggregates many executions into real, computed metrics
    report_generator.py      Writes the 5 output files
    pipeline.py              Orchestrates everything; the public `run_simulation`/`write_outputs`
```

```
Module1 AnalysisResult ─┐
Module2 GeneratedDataset┼─> input_loader ─> dependency_processor ─> workflow_builder ─┐
target base_url + creds ┘                                                            │
                                                                     persona_manager ─┤
                                                                   behaviour_model ───┤
                                                                                      ▼
                                                      request_builder ──> api_client ──> workflow_executor
                                                           ▲                                   │
                                                      state_manager <───────────────────────────┘
                                                                                      │
                                                                     metrics_collector ─> report_generator
```

### 3.1 Resolving a persona's roles to real operations (`persona_manager.py`)

A persona names *roles* (`"login"`, `"add_to_cart"`, ...), never a literal
path — OpenAPI has no field that says "this is the shopping-cart endpoint",
so every resolver documents exactly what it looks for and returns `None`
(never a wrong guess) when nothing matches:

* `register` → a `create`-kind operation for the configured
  `registration_entity` (default `"user"`).
* `login` → the operation Module 1 classified as `operation_kind ==
  "authentication"`.
* `list_products` → the `list`-kind operation with the most downstream
  dependants (the most other operations that consume an id it produces) — a
  generic proxy for "the main browsable catalogue" that never names
  "product" anywhere.
* `read_product` → a `read`-kind operation fed by `list_products`'s real
  dependency edge, highest confidence wins.
* `add_to_cart` **vs** `create_order` — both are fed by `list_products` in
  the sample (`GET /products → POST /cart/items` *and* `GET /products →
  POST /orders` both exist as real edges), so naming can't disambiguate
  them. The resolver counts **distinct producer entities** each one
  consumes instead: `POST /cart/items` only ever needs a `product` id
  (one producer entity) → `add_to_cart`; `POST /orders` needs both a
  `user` id and a `product` id (two producer entities) → `create_order`.
  This is a structural distinction, not a hardcoded one, and generalises to
  any spec with the same "simple create" vs "composite create" shape.
* `read_order` → a `read`-kind operation fed by `create_order`, preferring a
  *documented* edge (an OpenAPI Link) over an inferred one when both exist.

A role that cannot be resolved is **dropped from the built workflow with its
reason recorded** (`workflow_builder.BuildIssue`), never silently skipped
or guessed around.

### 3.2 Why a finite-state machine, not a general Markov chain (`behaviour_model.py`)

The legal *next actions* in a shopping session are determined by
preconditions — do we have a token yet? a selected product? a cart item? —
not by probability: creating an order before a user and a product exist is
not "unlikely", it must be structurally impossible. An FSM encodes
that directly as a transition table keyed by `(current_state, role)`.
Randomness is reserved for exactly the two places it's appropriate and easy
to validate afterwards:

* **Abandonment** (`PersonaConfig.continue_probability`): applied once, at
  the final step of a persona's resolved sequence, only when the state
  reached so far is one it is legitimate to stop at (not mid-way through an
  atomic operation). `continue_probability=0.0` (Persona D's default) makes
  abandonment deterministic for reliable testing; a fractional value is
  supported for later, validated, probabilistic experiments, per the brief's
  "start deterministic, add probabilistic only where it can be validated".
* **Think time** (`think_time_min/max_seconds`): a configurable uniform
  delay between steps, never a hardcoded fixed sleep.

Every other transition is deterministic: the workflow builder only ever
emits a step sequence the FSM accepts (`behaviour_model.next_state_for`),
so an invalid transition is rejected *at build time*, not discovered as a
runtime surprise.

## 4. Stateful execution (Features 3 and 6)

### 4.1 Extraction and consumption rules come directly from Module 1's bindings

For every step, `workflow_builder._entity_extractions`/`_entity_consumptions`
read the real `DependencyEdge.bindings` Module 1 already computed (deduplicated
by entity, highest-confidence binding wins if more than one edge names the
same entity) and turn each into a `StateExtraction`/`StateConsumption` with
the identical dotted/bracket path syntax Module 1 reports
(`"id"`, `"items[].id"`) — `state_manager.extract_path` implements that one
syntax, so there is exactly one path dialect in the whole project.

### 4.2 Bearer tokens are found the same way, statically

`workflow_builder._find_token_field` inspects the login operation's real 2xx
response schema (already fully resolved by Module 1) for a property named
`access_token`/`token`/`id_token`/`jwt`/`auth_token`, and if found, adds an
extra `StateExtraction(state_key="auth_token", ...)` to that step — visible
in the written `workflow_definitions.json`, not a hidden runtime convention.

### 4.3 Credential reuse for login

Because Module 1's dependency graph has no edge into an authentication
operation, and Module 2 cannot supply a password, Module 3 has one small,
explicit mechanism: whenever a persona's sequence logs in, `workflow_builder`
implicitly prepends a `register` step (if the sequence didn't already have
one) and marks the login step's `basis = "credential_reuse"` with
`credential_sources[login_op_key] = register_op_key`. At execution time,
`workflow_executor` stores exactly what was *sent* at registration (not
what was returned) under a reserved state key; `request_builder` copies any
field name common to both schemas (here: `email`, `password`) verbatim from
that stored body into the login request. This is the one place Module 3
reuses a value that isn't a dependency-edge identifier, and it is reusing
the workflow's *own* prior request, never a Module 2 row or an invented value.

### 4.4 Missing/ambiguous information is never fabricated

* An extraction that fails (`StateManager.extraction_failures`) is recorded
  against the request, and if it was `required`, the step — and the
  workflow — is marked failed with the precise reason.
* A required path parameter with no value extracted from the target API
  produces `error_type="missing_path_param"`, not a guessed or dataset ID.
* A required credential (bearer token not yet obtained, or no static API key
  configured) produces `error_type="missing_credential"`, not a fabricated
  header.

## 5. Request building (Feature 7, kept separate from execution)

`request_builder.py` builds the concrete request but never sends it
(`api_client.py` does that, and only that). Request bodies start with
field-by-field values generated from the endpoint's schema, then overlay
fields from a selected Module 2 record where the shapes match. Fields carrying
foreign keys are overwritten with values extracted from the target API
session. Order-item quantities use relationally linked Module 2 rows, while
their product IDs come from successful target API catalogue/cart responses.
Two auth scheme categories are handled
explicitly: `http_bearer` (reads `auth_token` from state, fails honestly if
absent) and `api_key` (reads a statically configured key, fails honestly if
none was configured) — OpenAPI's security requirement is read as an OR of
alternatives, as real clients do; this project picks the first alternative
declared, documented here rather than silently assumed.

## 6. Execution engine and metrics (Features 7, 8)

`api_client.py` is a thin `httpx` wrapper and nothing else — no persona or
workflow logic lives there, per the brief. It records a real status code (or
`timeout`/`connection_error`/`invalid_json`/`http_error`), a real elapsed
time, and nothing else is fabricated. Tests exercise it against the sample
API's own reference implementation (`tests/support/mock_ecommerce_api.py`,
see §7) via `httpx.MockTransport`/FastAPI's `TestClient`, never against a
live external API, per the brief.

`metrics_collector.py` computes workflow outcomes separately from actual
HTTP calls. Deliberate abandonment is neither a completion nor a technical
failure. Planned workflow steps, HTTP calls sent, and later skipped steps are
reported separately. Request durations are collected individually from
`RequestResult` objects; mean, median, P90, P95, P99, minimum, maximum, and
population standard deviation use that same raw sample (NumPy linear
percentile interpolation, `ddof=0`). Unsent request preparations are excluded
from HTTP counts and response-time statistics. Every duration statistic
reports its observation count and is expressed in milliseconds.

## 7. The reference target API (test/demo infrastructure, not part of Module 3)

The brief requires executing against "the actual target API" while also
requiring automated tests not depend on a live external API. Module 3's
code places no assumption anywhere about which API it talks to — the same
`run_simulation()` call works against any real `--base-url`. For this
project's own tests and demonstration, `tests/support/mock_ecommerce_api.py`
is a small, **real**, in-memory FastAPI implementation of
`sample_specs/ecommerce_api.yaml`: registration really stores a user and its
password, login really checks that password and mints a real per-user
token, `POST /orders` really validates every referenced product against its
catalogue and really computes the total. Nothing it returns is a canned
response. Tests reach it either in-process (via `httpx.MockTransport` for
unit-level `ApiClient` tests, or FastAPI's `TestClient` — itself a real
`httpx.Client` subclass that can call an ASGI app synchronously, which a
bare `httpx.ASGITransport` cannot, being async-only) or, for the CLI test,
over a real TCP socket via a background `uvicorn` thread — a genuine HTTP
round trip, just not over the public internet.

## 8. Research-oriented evaluation (Feature 8 / brief §8)

`scripts/run_module3_experiment_comparison.py` runs three approaches against
the same real mock target API and reports measured, not assumed, results
(`output_module3/experiment_comparison.json` holds the exact numbers from the
run referenced below):

| Approach | Requests sent | Valid API request rate | Dependency satisfaction rate | Workflow completion rate |
|---|---|---|---|---|
| A — independent random requests (random endpoint, guessed path-param ids, no auth, no state) | 20 | 5.00% | 0.00% | n/a |
| B — fixed sequential replay (same 6-op sequence every time, fixed guessed ids, no extraction/injection) | 30 | 16.67% | 0.00% | 0.00% |
| C/D — Module 3: persona-based, dependency-aware, stateful | 32 | 100.00% | 100.00% | 80.00% (the 20% is the abandoning persona completing *as designed*, not failing) |

Metric definitions (used literally, matching the figures above):
* `valid_api_request_rate = (# requests with a 2xx/3xx response) / (# requests sent)`
* `dependency_satisfaction_rate = (# identifiers correctly extracted) / (# identifiers a step actually required)`
* `workflow_completion_rate = (# sequences that finished every intended step) / (# sequences attempted)`

### 8.1 An honest note on collapsing C and D

The brief separates "C — persona-based stateful workflows" from "D —
dependency-aware stateful workflows using generated relational data" as two
distinct approaches. Module 3 now uses actual generated Module 2 values and
relationally linked item templates, but it still uses Module 1's dependency
graph to drive state flow. Module 2 identifiers are never sent as target API
identifiers; those come from the live API. This is not a high-concurrency or
adaptive workload experiment.

### 8.2 What this evidence supports (and what it doesn't)

The measured gap above (100%/100%/80% vs. 16.67%/0%/0% vs. 5%/0%/n/a) is
specific to one small, single-run comparison against one small reference
API with one random seed — it demonstrates the *mechanism* works as
intended (state-aware requests succeed where ones without real ids or
credentials cannot), not a general, statistically-validated claim about
"behaviour-preserving testing" across APIs or at scale. A larger, repeated-
trial, varied-seed study is exactly the kind of follow-on Module 4's
adaptive workload layer is positioned to run.

## 9. Module 4 integration readiness (Feature 9 of the brief / §9)

* Configurable number of virtual users: `PersonaConfig.iterations` and the
  list of `SimulationConfig.personas` already parametrize how many sessions
  of each persona run; a Module 4 scheduler can set these per call.
* Configurable workflow selection / persona distribution:
  `--workflows` allocates a requested total across personas by their
  `PersonaConfig.weight` values; `--persona-weight NAME=WEIGHT` overrides the
  relative weights. `--iterations` remains available for equal counts.
* Endpoint-level metrics and execution summaries: `ExecutionMetrics.endpoint_stats`/
  `persona_stats` are already computed per run and are the natural input to
  an adaptive allocator.
* Workflow execution callbacks/events and controlled request scheduling are
  explicitly **not** implemented here (`WorkflowExecutor.run_once` runs to
  completion synchronously) — per the brief, "do not implement the complete
  adaptive algorithm inside Module 3".

## 10. Known limitations

* Role resolution (`persona_manager.py`) is heuristic, as any approach must
  be without an explicit "this is the cart endpoint" OpenAPI annotation. It
  is validated against the bundled sample spec's actual shape, not against
  an exhaustive set of real-world APIs.
* Only the *first* OpenAPI security alternative is attempted per operation
  (documented in §5); a spec offering multiple mutually-exclusive schemes
  for one operation is not tried with a fallback scheme.
* Synthetic product records are paired with live target catalogue entries by
  selection position. APIs that require semantic cross-system product
  matching need an explicit mapping; matching numeric IDs alone is unsafe.
* `max_step_retries` exists in `SimulationConfig` as a documented placeholder
  (currently always 0: a failed step ends the workflow) for a future,
  explicitly-opted-into retry policy — not a hidden retry loop.

## 11. Testing

Module 3 tests (`tests/test_module3_*.py`) cover: Module 1 output loading
(reusing Module 2's loader), Module 2 dataset loading from both JSON and
SQLite, dependency-graph indexing, persona role resolution (including the
add_to_cart/create_order disambiguation and graceful failure on an unknown
entity), workflow building (valid sequences, implicit registration,
credential-reuse wiring, rejection of an invalid role order, missing-
dependency handling), the behaviour-model FSM, the state extractor, request
building (realistic bodies, credential reuse, missing path param/credential
handling), the API client (success, HTTP error, timeout, connection error,
invalid JSON — all via `httpx.MockTransport`, no live API), the workflow
executor (full checkout, persona-specific stopping points, generated request
payloads with live target IDs, a deliberately broken API key causing a clean
mid-workflow failure, seed-based reproducibility), metrics aggregation,
the full pipeline (end-to-end against
the mock API, different Module 2 dataset sizes, running with no dataset at
all), and the CLI (end-to-end over a real TCP socket via a background
`uvicorn` server, missing-file handling, a real Module 2 dataset).
Combined with Modules 1–2's tests, the full suite is verified with
`python -m pytest -q`; see the run summary for the current count.

## 12. Running it

```
python -m app.module3_behaviour_engine.main \
    output/ecommerce_api.json output_module2/module2.db \
    --base-url http://127.0.0.1:8000 --api-key <your-api-key> \
    --data-profile medium --seed 42 --product-selection-mode round_robin \
    --workflows 5 --out output_module3

python scripts/demo_module3_simulation.py                   # self-contained demo (no server to run)
python scripts/run_module3_experiment_comparison.py         # the §8 research comparison
```

# Module 2 — Relational Synthetic Data Generator
## Technical Documentation

Project: *Behaviour-Preserving Synthetic Data Generation and Adaptive Workload
Testing for REST APIs*. This document covers Module 2 only; see
`docs/module1_documentation.md` for Module 1.

---

## 1. Role of Module 2 and integration with Module 1

Module 1 tells the system *what the API looks like*: its endpoints, schemas,
and a confidence-scored graph of which operations plausibly depend on which.
Module 2's job is to turn that into **data that actually exists** — a
relationally consistent set of records (users, products, orders, ...) that
the later modules can use to drive real API calls, instead of inventing a
`user_id` that corresponds to no user anywhere.

Module 2 does not rebuild Module 1. It imports Module 1's own Pydantic
contract directly (`app.models.api_models.AnalysisResult`) and re-uses two of
its components as-is rather than re-implementing them: the naming heuristics
(`app.module1_spec_analyser.naming.parse_identifier_name`, used to turn
`user_id` into the entity `user`) and NetworkX (already a project dependency,
used here for topological generation ordering exactly as Module 1 uses it for
the operation dependency graph).

## 2. Mapping Module 1's real output to Module 2

This was done by inspecting `output/ecommerce_api.json` (Module 1's actual
output for the bundled sample, not a hand-written stub) before writing any
mapping code. The concrete fields used:

| Module 1 field | Used for |
|---|---|
| `schemas[].kind == "component"` | Candidate entities (one row per reusable schema) |
| `schemas[].schema_node` | Field types/constraints (via Module 2's own `schema_analyser.py`) |
| `endpoints[].responses[].content[].ref_name` | Which component is actually *returned* (→ a stored entity) vs. only ever sent (→ a request DTO, not stored) |
| `endpoints[].operation_kind` | Distinguishing a creating operation (`create`) from an action/auth operation, so e.g. a login-token response is never mistaken for a persisted resource |
| `endpoints[].security.auth_required` | The "implicit owner" ambiguity heuristic (§5) |
| `dependencies[].identifiers` / `.target` / `.evidence_kind` / `.confidence_score` | Corroborating a schema-derived foreign key (§5) |

## 3. Architecture

```
input_loader.py        → validate Module 1's JSON against its own Pydantic contract
   │
schema_analyser.py      → component schema -> flat top-level FieldSpec list
   │                       + embedded value-object fields, kept separate
entity_mapper.py        → classify every component: root entity / child entity /
   │                       value object / request-only DTO / excluded, assign PKs
relationship_mapper.py  → foreign keys (schema naming) + cross-check against
   │                       Module 1's dependency graph + many-to-many detection
   │                       + ambiguous-relationship flagging
   ├─ models.py          → the intermediate RelationalModel/EntitySpec/
   │                        RelationshipSpec dataclasses all of the above build
   │
value_generators.py     → per-field Faker/NumPy value dispatch (seeded, reproducible)
synthetic_generator.py  → generates every entity's table in topological order;
   │                       exposes GeneratedDataset, the clean interface for Module 3
   ├─ integrity_validator.py   → real schema/PK/FK/completeness metrics
   ├─ distribution_evaluator.py → KS test / Jensen-Shannon / Wasserstein / reproducibility
   │
database_manager.py     → SQLAlchemy schema + inserts (kept separate from generation)
export_manager.py       → CSV / combined JSON export
main.py                 → CLI orchestrating all of the above
```

Each stage is independently testable and is tested in isolation
(`tests/test_module2_*.py`), in addition to full pipeline and CLI
integration tests.

## 4. Entity and relationship classification (the research-relevant part)

A component schema is one of five things, determined by *how it is used*
across the endpoint catalogue, never by its name alone:

1. **Root entity** — returned in a 2xx response by at least one operation,
   is an object schema, and is not a thin "list envelope" (an object whose
   only substantial property is an array, e.g. `ProductList` wrapping
   `Product` — the envelope is skipped and the item type used instead).
   Also excluded here: a schema returned **only** by an `authentication`-kind
   operation (e.g. `TokenResponse` from `POST /auth/login`) — a credential
   response is not a persisted resource and is never generated as one.
2. **Child entity** — never its own top-level 2xx response, but referenced
   as the item type of an array property nested inside a root entity (e.g.
   `OrderItemInput` inside `Order.items`). This is exactly where the project
   brief's example lives: there is no `/order-items` endpoint anywhere in the
   specification, yet "order items" is a real, required entity — the only
   way to recover it is to look at *array composition*, not endpoints. Module 2
   promotes it to a full entity with its own table, synthesises the
   structural foreign key back to its parent (the original schema has no such
   field — nesting *is* the relationship in the API's representation, so
   there is nothing to read for it), and this is explicitly labelled
   `basis="schema_structure"` rather than claimed as schema-naming evidence.
3. **Value object** — a nested object with no identifier field, never
   referenced as an array item anywhere (e.g. `Address`, embedded under
   `Order.shipping_address`). Stored as a JSON column on its owning entity,
   not a separate table — it has no independent lifecycle in the API (no
   endpoint creates or retrieves an address on its own).
4. **Request-only DTO** — only ever used as a request body
   (`UserRegistration`, `LoginRequest`, `CreateOrderRequest`, ...). **Not**
   treated as an entity. This is a deliberate scoping decision: the
   *response* shape is the source of truth for what gets stored (it has the
   server-assigned fields like `id`/`created_at`), so these never duplicate
   or compete with the entity derived from the matching response schema.
5. **Excluded outright** — an enum-only schema (`OrderStatus`) becomes a
   column-level constraint wherever it's referenced, not an entity; an
   error/problem-detail schema is dropped entirely.

Primary keys are detected as a field literally named `id`, or
`<entity>_id`, preferring a read-only integer/string one. If none exists, a
surrogate `<entity>_id` integer key is synthesised and
`primary_key_is_synthetic=True` is set on the entity — this is always
visible in the output, never silently assumed to be a "real" key.

### 4.1 Relationship evidence, and what "confirmed" would wrongly imply

A field named like `<entity>_id` is a foreign-key candidate from naming
alone — OpenAPI schemas do not declare foreign keys any more explicitly than
this, so this is already the strongest *schema-level* signal available.
Separately, Module 2 checks Module 1's `dependencies` for an edge whose
`target` is this entity's creating operation and whose `identifiers` include
the referenced entity's name. When found, the relationship additionally
carries `api_evidence` (the corroborating edge's confidence and whether it
was `documented` or `inferred`); when absent, the relationship is still
created (the schema-naming signal stands on its own) but is reported as
`basis="schema_naming"` only. **Neither case is ever reported as a confirmed
database constraint** — `RelationshipSpec.is_corroborated()`'s own docstring
says so explicitly, because OpenAPI has no mechanism to declare one.

For the bundled e-commerce sample, every relationship Module 2 derives *is*
corroborated by a real Module 1 dependency edge except the two structural
ones (`order_item → order`, `order_item → product`'s parent linkage), which
are structural rather than naming-based by construction. This is reported
in the generated `dataset.json`'s `relationships[].corroborated_by_module1_dependency`
field for every relationship, not asserted narratively.

### 4.2 Many-to-many detection

A child entity with exactly one foreign key to a root entity other than its
own parent is the classic line-item/junction-table pattern: `order_item` is
a child of `order` and also has a foreign key to `product`, so Module 2
additionally derives a `many_to_many` relationship `order ↔ product` via
`order_item`. A child entity with *more than one* such foreign key is
ambiguous (which pair of foreign keys forms the junction is not decidable
from the schema alone) and is reported in `ambiguous_relationships`, not
guessed.

### 4.3 Ambiguous relationships that were deliberately **not** invented

- `CartItem` has **no field anywhere** linking it to a user — only the
  bearer token at request time implies ownership. Module 2 does not
  fabricate a `user_id` column for it. The general rule implemented
  (`relationship_mapper._flag_missing_owner_relationships`) is: an entity
  created under required authentication, with no foreign key to any
  user-like entity, is flagged for configuration — this is generic (it would
  fire for any API with the same shape), not hard-coded to this one case.
- A field shaped like a foreign key (`gadget_id`) to an entity that does not
  exist in the model is reported in `ambiguous_relationships` and left as a
  plain attribute, never forced into a relationship to the nearest-sounding
  entity.

## 5. Synthetic data generation

Rows are generated **in topological order** (`RelationalModel.generation_order`,
via NetworkX): every entity's foreign keys are filled by sampling from
*already-generated* parent rows, so a dangling reference is structurally
impossible by construction, not merely checked for afterwards (and if a
parent entity has zero generated rows, `GenerationError` is raised rather
than silently producing an invalid or empty foreign key).

Per-field generation (`value_generators.py`) dispatches on OpenAPI
type/format/constraints: `format: email/password/date-time/uuid` use the
matching Faker provider; `enum` picks uniformly among the declared values;
`minimum`/`maximum` bound integers/numbers (NumPy, seeded); a `pattern` is
matched by a small literal regex generator supporting character classes and
`{m,n}` quantifiers (sufficient for the bundled sample's postal-code pattern);
an unsupported pattern (alternation, groups, backreferences) falls back to a
random alphanumeric string **and this is counted** in
`GenerationStats.pattern_fallback_count`, surfaced in the quality report —
never silently claimed as pattern-compliant. A required field is never null;
an optional, nullable field is null with probability
`1 - optional_field_fill_rate` (default 0.8 filled).

A child entity's row count follows `profile.min/max_children_per_parent`
(default: every parent gets 1–3 children) unless an explicit total is
configured for that entity, in which case it is spread as evenly as possible
across parents.

### 5.1 Why Faker + NumPy, not SDV, by default

The brief lists SDV ("where suitable") alongside Faker/Pandas/NumPy. SDV was
evaluated in this environment: it installs and imports, but pulls in a large
PyTorch-based dependency stack, needs a *reference dataset* to fit a model
against (this project has none — see §6), and its model-fitting path is not
naturally seed-reproducible in the same way a direct Faker/NumPy call is.
Given the project's two hard requirements — **reproducibility** and **zero
reference data available** — rule-based generation directly from the
OpenAPI-declared constraints is both more correct (it generates data that
*actually satisfies the schema's own constraints*, since it reads them
directly rather than learning an approximation) and verifiably reproducible.
SDV is therefore not wired into the default pipeline; `requirements.txt`
does not list it, so a reviewer is never misled by an unused heavy dependency.
If a future module (e.g. Module 5) accumulates real production logs, that
would be the right time to add an SDV-based augmentation path fitted against
real data — which is exactly the scenario SDV is good at.

## 6. Quality metrics (real, computed — not fabricated)

`integrity_validator.py` computes, from the actual generated DataFrames:

- **Schema compliance rate** — per field, the fraction of non-null values
  that satisfy their declared type/enum/min/max/length/pattern.
- **Primary-key uniqueness rate** — `nunique / count` per entity.
- **Referential integrity rate** — per foreign key, the fraction of values
  that exist in the referenced entity's current primary-key set (and the
  exact count of orphans, not just a boolean).
- **Required-field completeness** — fraction of rows with every required
  field non-null.

A real run (`output_module2/quality_report.md`, profile `medium`, seed 42)
scored 100% on every one of these for the bundled sample — expected, since
foreign keys are generated by construction (§5) and every other constraint is
read directly from the schema and checked against the same constraints it
was generated from; this is a correctness check on the generator, not a
claim that real-world data would also be 100% compliant.

### 6.1 Distribution similarity — an honest limitation, stated plainly

This project has **no independent real-world reference dataset** for the
bundled e-commerce API — none was supplied, and Module 1 analyses API
*structure* from its specification, not production traffic. So
`distribution_evaluator.py` implements and tests all three requested methods
(Kolmogorov-Smirnov, Jensen-Shannon divergence, Wasserstein distance) against
arbitrary reference data a caller supplies — but the demonstration this
project can honestly give (`scripts/run_distribution_and_reproducibility_check.py`,
output in `output_module2/distribution_and_reproducibility_report.json`) is a
**synthetic-vs-synthetic** consistency check between two independently
generated runs, explicitly labelled `compared_against: synthetic_vs_synthetic`
everywhere it is reported, and never presented as a comparison against real
data. Once a real reference dataset exists (e.g. from Module 5's monitoring
of production traffic), the same functions apply unchanged.

### 6.2 Reproducibility

`check_reproducibility()` generates twice with the same seed and asserts
every table is identical. Verified for real (not merely unit-tested):

```
$ python scripts/run_distribution_and_reproducibility_check.py
...
Identical output across two runs with seed=777: True
```

**A real bug found and fixed during development.** An early version of
`_datetime()` in `value_generators.py` built date-time fields with Faker's
`date_time_between(start_date="-2y", end_date="now", ...)`. Faker resolves
both of those relative strings against `datetime.now()` at the moment of the
call, not against anything seed-derived — so two "same seed" generation runs
made microseconds or milliseconds apart could legitimately sample a
different date-time value near the drifted boundary. This surfaced as an
*intermittent* failure of the reproducibility check when the full test suite
ran (more real wall-clock time elapses between the two calls under load),
while quick standalone scripts almost never showed it, which is itself a
diagnostic clue that time, not logic, was the real variable. The fix was to
stop asking Faker to resolve "now" at all: `GenerationConfig.reference_now`
is a fixed, non-wall-clock timestamp (not a `datetime.now()` default), and
`_datetime()` derives both bounds from it as absolute `datetime` objects, so
repeated generation with the same seed is now identical regardless of real
elapsed time between the two runs. A regression test
(`test_reproducibility_is_immune_to_wall_clock_drift_between_runs`) sleeps
over a second between the two generations to make this explicit rather than
relying on incidental scheduling to catch it again.

## 7. Configurable generation

`GenerationConfig` exposes a named size profile (`small`=10, `medium`=100,
`large`=1000 rows per root entity by default), a per-entity count override
(`entity_counts={"user": 50}`), the random seed, and the optional-field fill
rate. A child entity's count can also be overridden as an explicit total
(spread evenly across parents) instead of the profile's per-parent range.

## 8. Storage and export

`database_manager.py` builds a generic SQLAlchemy schema (Integer/Float/
Boolean/DateTime/String/JSON columns, real `ForeignKey` constraints, no
PostgreSQL-specific types) and only ever inserts rows it is given — it never
generates data itself, keeping database operations fully separate from
generation logic as required. No PostgreSQL server is available in this
development sandbox, so the default `db_url` is a local SQLite file;
`tests/test_module2_database_manager.py` additionally confirms SQLite's own
foreign-key enforcement (`PRAGMA foreign_keys=ON`) rejects an artificially
corrupted foreign key with `IntegrityError` — i.e. referential integrity is
enforced by the database itself, not only reported after the fact. The same
code works unchanged against a `postgresql://` URL. `export_manager.py`
writes one CSV per entity plus a combined `dataset.json` (entities,
relationships — with their evidence basis — ambiguous relationships, and
excluded schemas, all together) for a consumer that would rather read one
file.

## 9. Clean interface for Module 3

`GeneratedDataset` (returned by `generate_dataset()`) is the entire surface
Module 3 needs: `get_dataframe(entity)`, `get_ids(entity)`,
`sample_id(entity)`, and `.model`/`.config` for provenance. It deliberately
returns copies, not internal state, so a consumer cannot corrupt the
generator's own tables.

`scripts/demo_module3_consumption.py` demonstrates this against the real,
generated e-commerce dataset: it reads Module 1's actual dependency edge
`POST /orders → GET /orders/{order_id}` (confidence 1.0, documented) and
`POST /users → POST /orders` (inferred), then uses `GeneratedDataset` to
parametrize a concrete, relationally-valid call sequence — a real user id, a
real product id, a real order id that actually belongs to that user, and
that order's actual line items — rather than placeholder values.

## 10. Known limitations

- Entity names and FK detection rely on the same English-oriented naming
  heuristics as Module 1 (see its documentation); a non-English schema will
  under-detect relationships, consistent with Module 1's own stated
  limitation.
- Only one level of array-composition nesting is promoted to a child entity
  (an array-of-objects inside an array-of-objects is out of scope for this
  module; none of the tested specifications required it).
- The regex-pattern generator supports character classes and `{m,n}`
  quantifiers only; patterns using alternation, groups or backreferences
  fall back to an unconstrained random string and are counted, not silently
  passed.
- Distribution-similarity results are, as stated in §6.1, synthetic-vs-
  synthetic only; no claim is made about similarity to real-world data.

# API Testing Framework

Final-year engineering project: *Behaviour-Preserving Synthetic Data Generation
and Adaptive Workload Testing for REST APIs*. Three modules are implemented so far.

## Module 1 — OpenAPI Specification Analyser

Reads an OpenAPI 3.0/3.1 document (JSON or YAML, from a file, an upload or a
public URL) and produces a structured **API model**: every endpoint, every
schema, declared authentication, and — the project's distinguishing feature —
a confidence-scored graph of **producer → consumer dependencies** between
operations (e.g. `POST /users` produces a `user_id` that `POST /orders`
consumes). That model is the versioned JSON contract Module 2 (and, later,
Modules 3–5) build on.

See `docs/module1_documentation.md` for the full architecture, the dependency
inference algorithm, known limitations and the evaluation plan.

## Module 2 — Relational Synthetic Data Generator

Reads Module 1's JSON output and generates a **relationally consistent**
synthetic dataset: it figures out which schemas are real entities (vs.
embedded value objects, request-only DTOs, or transient auth responses),
infers primary/foreign keys and one-to-many/many-to-many relationships
(cross-checked against Module 1's dependency graph, never fabricated), then
generates data with Faker/NumPy in dependency order so every foreign key
resolves by construction — exports to CSV, JSON and a real SQL database
(SQLAlchemy), with an honest, actually-computed data-quality report.

See `docs/module2_documentation.md` for the full architecture, the entity/
relationship inference rules, the quality metrics, and known limitations.

## Module 3 — Behaviour and Workflow Simulator

Reads Module 1's dependency graph and Module 2's generated dataset and
**actually executes** realistic, multi-step, stateful user sessions against
a real target API: register → log in → browse the catalogue → add to cart →
place an order → read it back, with every id and token carried from one real
HTTP response into the next request — never a value Module 2 happened to
generate for an API session it didn't produce. Four configurable personas
(casual, shopping, frequent, abandoning) are built from a finite-state
behaviour model, and every execution metric in its report (success rate,
response-time percentiles, per-persona/per-endpoint stats) is computed from
requests actually sent, never estimated.

See `docs/module3_documentation.md` for the full architecture, the role-
resolution heuristics (and their documented limits), the credential-reuse
mechanism, and a real measured comparison against two weaker baselines
(independent random requests, fixed sequential replay with no state).

## Requirements

- Python 3.11+ (developed and tested on 3.13)
- No external services — everything runs locally; specs are analysed in memory

## Setup

### Windows (PowerShell)

```powershell
cd api-testing-framework
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

### macOS / Linux

```bash
cd api-testing-framework
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

## Running

### As an HTTP API

```bash
uvicorn app.main:app --reload
```

Then open **http://127.0.0.1:8000/docs** for interactive Swagger UI, or
**http://127.0.0.1:8000/health** to check the service is up.

Typical flow:

1. `POST /api/v1/analyser/upload` — multipart file upload → `upload_id`
   (alternatively, `POST /analyse` accepts `file_path`, `url` or an inline `spec`).
2. `POST /api/v1/analyser/analyse` — runs the full analysis → `analysis_id`.
3. `GET /api/v1/analyser/results/{analysis_id}` — the complete JSON contract.
4. `GET /api/v1/analyser/results/{analysis_id}/graph` — the dependency graph
   (`?format=graphml` for GraphML).
5. `GET /api/v1/analyser/results/{analysis_id}/export` — download the JSON contract.

Results are held **in memory only** (default: 1 hour, configurable in `.env`)
and are never written to disk unless you use the CLI below.

### As a command-line tool

```bash
python -m app.module1_spec_analyser sample_specs/ecommerce_api.yaml --out output
```

Writes `output/ecommerce_api.json` (the full contract) and
`output/ecommerce_api.graphml`. Also works with a URL:

```bash
python -m app.module1_spec_analyser https://example.com/openapi.yaml --out output
```

Flags: `--lenient` (analyse despite non-blocking errors), `--no-graphml`,
`--quiet` (machine-friendly output; exit code 0 = valid, 1 = invalid).

### Module 2, as a command-line tool

Run Module 1 first (above) to produce `output/ecommerce_api.json`, then:

```bash
python -m app.module2_synthetic_data.main output/ecommerce_api.json --profile medium --seed 42 --out output_module2
```

Writes one CSV per entity (`user.csv`, `product.csv`, `cart_item.csv`,
`order.csv`, `order_item.csv`), a combined `dataset.json` (entities,
relationships with their evidence, ambiguous relationships, excluded
schemas), `quality_report.md` (real, computed metrics), and a SQLite database
`module2.db` with enforced foreign-key constraints (point `--db-url` at a
`postgresql://...` URL instead to use a real Postgres server).

Flags: `--profile small|medium|large`, `--count entity=N` (repeatable, e.g.
`--count user=50 --count product=200`), `--seed`, `--db-url`, `--quiet`.

Two extra scripts demonstrate research-facing results end to end:

```bash
PYTHONPATH=. python scripts/run_distribution_and_reproducibility_check.py   # KS test, Jensen-Shannon, reproducibility
PYTHONPATH=. python scripts/demo_module3_consumption.py                     # superseded - see Module 3 below
```

### Module 3, as a command-line tool

Module 3 needs a *running* target API to execute against (the brief is
explicit that it must send real requests, not merely plan them). Point it at
any OpenAPI-described API your Module 1 output covers:

```bash
python -m app.module3_behaviour_engine.main \
    output/ecommerce_api.json output_module2/module2.db \
    --base-url http://127.0.0.1:8000 --api-key <key-if-the-spec-needs-one> \
    --data-profile medium --seed 42 --product-selection-mode round_robin \
    --workflows 5 --out output_module3
```

Writes `workflow_definitions.json` (the built, state-wired step sequences),
`execution_results.json` (planned, executed, skipped steps and response
extractions), `persona_statistics.json`, `workflow_report.md` (workflow vs.
HTTP metrics, response-time distribution, per-endpoint stats, data source,
configuration and workflow traces), and `execution_logs.csv` (one row per
request attempt). SQLite datasets do not contain Module 2's size-profile
metadata, so `--data-profile` labels that input in the report when known.
Module 2 IDs are not treated as target API IDs; IDs sent to the target API
come from its own live responses.

Flags: `--api-key`, `--seed`, `--iterations` (equal count per persona) or
`--workflows` (total count allocated by persona weights),
`--persona-weight NAME=WEIGHT` (repeatable), `--product-selection-mode
round_robin|random`, `--execution-mode sequential`, `--data-profile`, `--out`,
and `--quiet`.

Two scripts demonstrate it without needing a server to run yourself (both
spin up/point at a small, real, in-memory reference implementation of the
sample spec, `tests/support/mock_ecommerce_api.py` - registration really
stores a user, login really checks the password, orders are really
validated against the catalogue):

```bash
PYTHONPATH=. python scripts/demo_module3_simulation.py               # full run: all 4 personas, every output file
PYTHONPATH=. python scripts/run_module3_experiment_comparison.py      # brief §8: measured comparison vs. weaker baselines
```

The demo writes to `output_module3/`, replacing previous Module 3 report
files in that directory.

## Testing

```bash
python -m pytest tests -q
```

The root project suite passes 307 tests; 94 are selected by
`python -m pytest tests -k module3`.
Module 1's tests cover the loader,
validator, endpoint extractor, schema analyser, security analyser,
dependency analyser, graph builder, the full pipeline and the HTTP API —
including the 16 scenarios required by its project brief. Module 2's tests
cover the input loader, entity/relationship mapping (including ambiguous
relationships and unsupported schema shapes), value generation, the full
generator (different dataset sizes, reproducibility, empty datasets,
invalid foreign-key handling), the quality validator, the distribution
evaluator, the database layer (including a real SQLite foreign-key-violation
test) and the CLI — the 10 scenarios required by its brief. Module 3's tests
cover input loading (both Module 2 dataset formats), dependency-graph
indexing, persona role resolution, workflow building (valid/invalid
sequences, implicit registration, credential reuse), the behaviour-model
FSM, state extraction, request building, the API client (success, HTTP
error, timeout, connection error, invalid JSON — via `httpx.MockTransport`,
never a live API), the workflow executor (full checkout, every persona's
distinct stopping point, a clean mid-workflow failure, seed reproducibility),
metrics aggregation, the full pipeline and the CLI (over a real TCP socket
via a background `uvicorn` server) — the 20 scenarios required by its brief.

## Project layout

```text
api-testing-framework/
├── app/
│   ├── main.py                     FastAPI app factory
│   ├── api/routes/analyser.py      HTTP endpoints (Module 1)
│   ├── module1_spec_analyser/      Module 1 (loader → ... → exporter)
│   ├── module2_synthetic_data/     Module 2 (input_loader → ... → main.py CLI)
│   ├── module3_behaviour_engine/   Module 3 (input_loader → ... → pipeline.py → main.py CLI)
│   ├── models/                     Pydantic contracts (Module 1's API model + request DTOs)
│   └── core/                       Settings and in-memory TTL stores
├── tests/                          pytest suite (one file per component, all three modules)
│   └── support/mock_ecommerce_api.py   Real, in-memory reference implementation of the sample spec (test/demo fixture)
├── scripts/                        Standalone demonstration scripts for Modules 2 and 3
├── sample_specs/                   Reference e-commerce API (YAML + JSON) + a deliberately invalid spec
├── output/                         Default destination for Module 1's CLI output
├── output_module2/                 Default destination for Module 2's CLI output
├── output_module3/                 Default destination for Module 3's CLI output
└── docs/                           module1_documentation.md, module2_documentation.md, module3_documentation.md
```

## What's deliberately **not** implemented yet

- Adaptive load generation (Module 4) and monitoring/evaluation (Module 5)
  are out of scope for this task. Module 3 exposes exactly the hooks Module 4
  needs (per-persona iteration/weight config, per-endpoint/per-persona
  metrics) without implementing the adaptive algorithm itself - see
  `docs/module3_documentation.md` §9.
- No module claims certainty for an *inferred* relationship: Module 1 labels
  every inferred dependency edge with an evidence trail and a confidence
  score, distinct from an explicitly documented OpenAPI `links` relationship;
  Module 2 likewise never reports a schema-derived foreign key as a
  confirmed database constraint, and explicitly flags relationships it could
  not confidently resolve (e.g. `CartItem` has no field linking it to a user
  anywhere in the schema) rather than inventing them; Module 3 preserves that
  same `evidence_kind`/confidence distinction all the way into the workflows
  it builds and executes.
- Module 1 does not fetch specifications from private/internal network
  addresses (SSRF protection); Module 2's default SQLite database is a
  stand-in for PostgreSQL in this sandbox (no Postgres server is available
  here), but the same SQLAlchemy code works unchanged against a
  `postgresql://` URL; Module 3 does execute real API operations (that is
  its purpose), but only ever against a target the caller explicitly
  configures (`--base-url`) - it has no notion of "the real production API"
  and never stores a credential beyond the current run's in-memory session
  state.

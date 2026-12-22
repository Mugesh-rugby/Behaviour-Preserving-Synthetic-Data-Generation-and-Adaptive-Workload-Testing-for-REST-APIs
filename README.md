# API Testing Framework

Final-year engineering project: *Behaviour-Preserving Synthetic Data Generation
and Adaptive Workload Testing for REST APIs*. Two modules are implemented so far.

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

## Requirements

- Python 3.11+ (developed and tested on 3.13)
- No external services — everything runs locally; specs are analysed in memory

## Setup

### Quick start (Windows)

Double-click `run_project.bat`, or run it from PowerShell:

```powershell
.\run_project.bat
```

The launcher creates `.venv` if needed, installs every dependency in
`requirements.txt`, and opens a menu. Choose **4** to run both modules on the
bundled e-commerce specification, **1** to start the web API, or **5** to run
the tests. Module 1 writes to `output/`; Module 2 writes CSV, JSON, report,
and SQLite files to `output_module2/`.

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
python -m app.module2_synthetic_data output/ecommerce_api.json --profile medium --seed 42 --out output_module2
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
PYTHONPATH=. python scripts/demo_module3_consumption.py                     # how Module 3 would consume the generated ids
```

## Testing

```bash
pytest -v
```

214 tests, all passing (128 for Module 1, see `docs/module1_documentation.md`
§8; 86 for Module 2, see `docs/module2_documentation.md`). Module 1's tests
cover the loader, validator, endpoint extractor, schema analyser, security
analyser, dependency analyser, graph builder, the full pipeline and the HTTP
API — including the 16 scenarios required by its project brief. Module 2's
tests cover the input loader, entity/relationship mapping (including
ambiguous relationships and unsupported schema shapes), value generation,
the full generator (different dataset sizes, reproducibility, empty
datasets, invalid foreign-key handling), the quality validator, the
distribution evaluator, the database layer (including a real SQLite
foreign-key-violation test) and the CLI — the 10 scenarios required by its
brief.

## Project layout

```text
api-testing-framework/
├── app/
│   ├── main.py                     FastAPI app factory
│   ├── api/routes/analyser.py      HTTP endpoints (Module 1)
│   ├── module1_spec_analyser/      Module 1 (loader → ... → exporter)
│   ├── module2_synthetic_data/     Module 2 (input_loader → ... → main.py CLI)
│   ├── models/                     Pydantic contracts (Module 1's API model + request DTOs)
│   └── core/                       Settings and in-memory TTL stores
├── tests/                          pytest suite (one file per component, both modules)
├── scripts/                        Standalone demonstration scripts for Module 2
├── sample_specs/                   Reference e-commerce API (YAML + JSON) + a deliberately invalid spec
├── output/                         Default destination for Module 1's CLI output
├── output_module2/                 Default destination for Module 2's CLI output
└── docs/                           module1_documentation.md, module2_documentation.md
```

## What's deliberately **not** implemented yet

- Workflow simulation (Module 3), adaptive load generation (Module 4) and
  monitoring/evaluation (Module 5) are out of scope for this task.
- Neither module claims certainty for an *inferred* relationship: Module 1
  labels every inferred dependency edge with an evidence trail and a
  confidence score, distinct from an explicitly documented OpenAPI `links`
  relationship; Module 2 likewise never reports a schema-derived foreign key
  as a confirmed database constraint, and explicitly flags relationships it
  could not confidently resolve (e.g. `CartItem` has no field linking it to
  a user anywhere in the schema) rather than inventing them.
- Neither module executes an API operation or stores real credentials.
  Module 1 does not fetch specifications from private/internal network
  addresses (SSRF protection); Module 2's default SQLite database is a
  stand-in for PostgreSQL in this sandbox (no Postgres server is available
  here), but the same SQLAlchemy code works unchanged against a
  `postgresql://` URL.

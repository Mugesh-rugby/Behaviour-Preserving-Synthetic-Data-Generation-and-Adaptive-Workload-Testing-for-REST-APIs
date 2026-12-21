# API Testing Framework — Module 1: OpenAPI Specification Analyser

Final-year engineering project: *Behaviour-Preserving Synthetic Data Generation
and Adaptive Workload Testing for REST APIs*.

Module 1 reads an OpenAPI 3.0/3.1 document (JSON or YAML, from a file, an
upload or a public URL) and produces a structured **API model**: every
endpoint, every schema, declared authentication, and — the project's
distinguishing feature — a confidence-scored graph of **producer → consumer
dependencies** between operations (e.g. `POST /users` produces a `user_id`
that `POST /orders` consumes). That model is the versioned JSON contract that
Modules 2–5 will build on.

See `docs/module1_documentation.md` for the full architecture, the dependency
inference algorithm, known limitations and the evaluation plan.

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

### Windows: one-click setup and run

Double-click `run_project.bat` in the project folder. It creates `.venv` if
needed, installs the dependencies from `requirements.txt`, and starts the API.
Open **http://127.0.0.1:8000/docs** to use it; press Ctrl+C in the launcher
window to stop the server.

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

## Testing

```bash
pytest -v
```

128 tests, all passing (see `docs/module1_documentation.md` §8 for the full
test report). Covers the loader, validator, endpoint extractor, schema
analyser, security analyser, dependency analyser, graph builder, the full
pipeline and the HTTP API — including the 16 scenarios required by the
project brief (valid/invalid JSON & YAML, unsupported versions, nested
schemas, `$ref` reuse, Bearer/API-key auth, ambiguous and circular
dependencies, and more).

## Project layout

```text
api-testing-framework/
├── app/
│   ├── main.py                     FastAPI app factory
│   ├── api/routes/analyser.py      HTTP endpoints
│   ├── module1_spec_analyser/      Module 1 itself (loader → ... → exporter)
│   ├── models/                     Pydantic contracts (API model + request DTOs)
│   └── core/                       Settings and in-memory TTL stores
├── tests/                          pytest suite (one file per component)
├── sample_specs/                   Reference e-commerce API (YAML + JSON) + a deliberately invalid spec
├── output/                         Default destination for the CLI's exported files
└── docs/module1_documentation.md   Architecture, algorithm, limitations, evaluation plan
```

## What Module 1 deliberately does **not** do

- It does not generate synthetic data (Module 2), simulate workflows (Module 3),
  generate load (Module 4) or monitor running systems (Module 5).
- It never claims certainty for an *inferred* dependency: every inferred edge
  carries an evidence trail and a confidence score, and is clearly
  distinguished from an *explicitly documented* OpenAPI `links` relationship.
- It does not execute any API operation, store credentials, or fetch
  specifications from private/internal network addresses (SSRF protection).

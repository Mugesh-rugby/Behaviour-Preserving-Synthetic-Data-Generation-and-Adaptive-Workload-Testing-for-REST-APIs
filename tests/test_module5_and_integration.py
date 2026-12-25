from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_full_five_module_pipeline_via_api(tmp_path: Path):
    app = create_app(db_path=tmp_path / "test_platform.db")
    with TestClient(app) as client:
        # 1. Create project from sample e-commerce OpenAPI spec (Module 1)
        proj_resp = client.post(
            "/api/v1/projects",
            json={
                "name": "Demo E-Commerce API",
                "description": "Integration test project",
                "base_url": "http://test",
                "source_type": "sample_ecommerce",
            },
        )
        assert proj_resp.status_code == 200
        project = proj_resp.json()
        project_id = project["id"]
        assert project["endpoint_count"] == 11
        assert project["dependency_count"] > 0

        # 2. Generate synthetic dataset preview (Module 2)
        ds_resp = client.post(
            f"/api/v1/projects/{project_id}/synthetic-data",
            json={"profile": "small", "seed": 42},
        )
        assert ds_resp.status_code == 200
        ds = ds_resp.json()
        assert ds["row_counts"]["user"] > 0
        assert ds["referential_integrity_errors"] == []

        # 3. Generate persona workflow plan (Module 3)
        wf_resp = client.post(f"/api/v1/projects/{project_id}/workflows")
        assert wf_resp.status_code == 200
        assert len(wf_resp.json()["personas"]) == 4

        # 4. External API requires explicit authorization
        unauth = client.post(
            "/api/v1/experiments/run",
            json={
                "project_id": project_id,
                "name": "Blocked External Run",
                "strategy": "fixed",
                "target_mode": "external_api",
                "base_url": "http://example.invalid",
                "authorized": False,
                "run_async": False,
            },
        )
        assert unauth.status_code == 403

        # 5. Execute full fixed vs adaptive experiment against demo reference API (Modules 3 + 4 + 5)
        exp_resp = client.post(
            "/api/v1/experiments/run",
            json={
                "project_id": project_id,
                "name": "Local Ecommerce Fixed vs Adaptive",
                "strategy": "fixed_vs_adaptive",
                "target_mode": "demo_reference_api",
                "base_url": "http://test",
                "profile": "low",
                "dataset_profile": "small",
                "seed": 42,
                "virtual_users": 2,
                "max_concurrency": 3,
                "duration_seconds": 30.0,
                "max_intervals": 6,
                "max_rps": 40.0,
                "run_async": False,
            },
        )
        assert exp_resp.status_code == 200
        exp = exp_resp.json()
        assert exp["status"] == "completed"
        assert exp["fixed_metrics"]["total_requests"] > 0
        assert exp["adaptive_metrics"]["total_requests"] > 0
        assert len(exp["ucb1_history"]["selections"]) == 6
        assert len(exp["intervals"]) == 12

        # 6. Dashboard reflects real persisted records
        dash = client.get("/api/v1/dashboard").json()
        assert dash["total_projects"] == 1
        assert dash["total_experiments"] == 1
        assert dash["latest_performance"]["total_requests"] > 0

        # 7. Report exports (Markdown, JSON, CSV)
        exp_id = exp["id"]
        md_resp = client.get(f"/api/v1/reports/{exp_id}?format=md")
        assert md_resp.status_code == 200
        assert "Fixed vs. Adaptive Workload Results" in md_resp.text

        csv_resp = client.get(f"/api/v1/reports/{exp_id}?format=csv")
        assert csv_resp.status_code == 200
        assert "throughput_rps" in csv_resp.text

        json_resp = client.get(f"/api/v1/reports/{exp_id}?format=json")
        assert json_resp.status_code == 200
        assert json_resp.json()["id"] == exp_id

        # 8. Experiment comparison endpoint works
        comp = client.get(f"/api/v1/experiments/compare?a={exp_id}&b={exp_id}")
        assert comp.status_code == 200
        assert comp.json()["delta_b_minus_a"]["total_requests"] == 0.0


def test_second_independent_api_spec_is_analysed_dynamically(tmp_path: Path):
    """Verify the platform is not hardcoded to /users, /products, /cart/items, /orders."""
    notes_spec = {
        "openapi": "3.0.3",
        "info": {"title": "Notes Management API", "version": "1.0.0"},
        "paths": {
            "/notebooks": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {
                                            "type": "object",
                                            "properties": {
                                                "id": {"type": "integer"},
                                                "title": {"type": "string"},
                                            },
                                        },
                                    }
                                }
                            },
                        }
                    }
                },
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["title"],
                                    "properties": {"title": {"type": "string"}},
                                }
                            }
                        },
                    },
                    "responses": {"201": {"description": "Created"}},
                },
            },
            "/notebooks/{notebook_id}": {
                "get": {
                    "parameters": [
                        {"name": "notebook_id", "in": "path", "required": True, "schema": {"type": "integer"}}
                    ],
                    "responses": {"200": {"description": "OK"}},
                }
            },
        },
    }
    app = create_app(db_path=tmp_path / "notes_platform.db")
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/projects",
            json={
                "name": "Notes API",
                "base_url": "http://notes.local",
                "source_type": "inline_spec",
                "spec": notes_spec,
            },
        )
        assert resp.status_code == 200
        project = resp.json()
        assert project["endpoint_count"] == 3
        detail = client.get(f"/api/v1/projects/{project['id']}").json()
        paths = [ep["path"] for ep in detail["analysis"]["endpoints"]]
        assert "/notebooks" in paths
        assert "/notebooks/{notebook_id}" in paths


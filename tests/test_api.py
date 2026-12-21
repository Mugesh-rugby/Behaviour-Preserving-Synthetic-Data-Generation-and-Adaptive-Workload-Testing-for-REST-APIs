"""Integration tests for the FastAPI application (Stage 11/3: endpoints)."""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture()
def client(settings: Settings) -> TestClient:
    return TestClient(create_app(settings))


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_docs_available(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_upload_valid_yaml(client: TestClient, ecommerce_yaml_bytes: bytes) -> None:
    response = client.post(
        "/api/v1/analyser/upload",
        files={"file": ("ecommerce_api.yaml", io.BytesIO(ecommerce_yaml_bytes), "application/yaml")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["format"] == "yaml"
    assert "upload_id" in body


def test_upload_rejects_bad_extension(client: TestClient) -> None:
    response = client.post(
        "/api/v1/analyser/upload", files={"file": ("spec.txt", io.BytesIO(b"openapi: 3.0.3"), "text/plain")}
    )
    assert response.status_code == 415
    assert response.json()["code"] == "UNSUPPORTED_EXTENSION"


def test_analyse_via_upload_id(client: TestClient, ecommerce_yaml_bytes: bytes) -> None:
    upload = client.post(
        "/api/v1/analyser/upload",
        files={"file": ("ecommerce_api.yaml", io.BytesIO(ecommerce_yaml_bytes), "application/yaml")},
    ).json()
    response = client.post("/api/v1/analyser/analyse", json={"upload_id": upload["upload_id"]})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "valid"
    assert body["summary"]["endpoint_count"] == 11
    assert body["analysis_id"]


def test_analyse_via_inline_spec(client: TestClient, ecommerce_spec: dict) -> None:
    response = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec})
    assert response.status_code == 200
    assert response.json()["summary"]["endpoint_count"] == 11


def test_analyse_via_file_path(client: TestClient) -> None:
    response = client.post("/api/v1/analyser/analyse", json={"file_path": "ecommerce_api.yaml"})
    assert response.status_code == 200
    assert response.json()["status"] == "valid"


def test_analyse_rejects_path_traversal(client: TestClient) -> None:
    response = client.post("/api/v1/analyser/analyse", json={"file_path": "../../../../etc/passwd"})
    assert response.status_code in {403, 404, 415}


def test_analyse_requires_exactly_one_source(client: TestClient, ecommerce_spec: dict) -> None:
    response = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec, "file_path": "x.yaml"})
    assert response.status_code == 422


def test_analyse_with_no_source_is_rejected(client: TestClient) -> None:
    response = client.post("/api/v1/analyser/analyse", json={})
    assert response.status_code == 422


def test_full_results_endpoint(client: TestClient, ecommerce_spec: dict) -> None:
    analysis_id = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec}).json()["analysis_id"]
    response = client.get(f"/api/v1/analyser/results/{analysis_id}")
    assert response.status_code == 200
    body = response.json()
    assert len(body["endpoints"]) == 11
    assert len(body["dependencies"]) >= 1


def test_results_not_found(client: TestClient) -> None:
    response = client.get("/api/v1/analyser/results/does-not-exist")
    assert response.status_code == 404
    assert response.json()["code"] == "ANALYSIS_NOT_FOUND"


def test_graph_endpoint_json(client: TestClient, ecommerce_spec: dict) -> None:
    analysis_id = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec}).json()["analysis_id"]
    response = client.get(f"/api/v1/analyser/results/{analysis_id}/graph")
    assert response.status_code == 200
    body = response.json()
    assert body["graph"]["nodes"]
    assert body["analysis"]["node_count"] == 11


def test_graph_endpoint_graphml(client: TestClient, ecommerce_spec: dict) -> None:
    analysis_id = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec}).json()["analysis_id"]
    response = client.get(f"/api/v1/analyser/results/{analysis_id}/graph", params={"format": "graphml"})
    assert response.status_code == 200
    assert "graphml" in response.headers["content-type"]


def test_export_endpoint_downloads_json(client: TestClient, ecommerce_spec: dict) -> None:
    analysis_id = client.post("/api/v1/analyser/analyse", json={"spec": ecommerce_spec}).json()["analysis_id"]
    response = client.get(f"/api/v1/analyser/results/{analysis_id}/export")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.json()["summary"]["endpoint_count"] == 11


def test_invalid_spec_returns_200_with_invalid_status(client: TestClient, invalid_yaml_bytes: bytes) -> None:
    import yaml

    spec = yaml.safe_load(invalid_yaml_bytes)
    response = client.post("/api/v1/analyser/analyse", json={"spec": spec})
    assert response.status_code == 200
    assert response.json()["status"] == "invalid"
    assert response.json()["analysis_performed"] is False

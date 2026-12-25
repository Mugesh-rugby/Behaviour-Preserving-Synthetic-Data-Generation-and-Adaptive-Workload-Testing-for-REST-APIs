from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from app.module3_behaviour_engine.main import main
from app.module3_behaviour_engine.config import SimulationConfig
from tests.support.mock_ecommerce_api import VALID_API_KEY, create_app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def live_mock_server():
    """Runs the mock e-commerce API over a real TCP socket in a background thread,
    so the CLI entry point can be exercised exactly as a real user would run it
    (a real --base-url, real HTTP, no in-process ASGI shortcut)."""
    port = _free_port()
    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not getattr(server, "started", False) and time.time() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture()
def module1_output_file(module1_result, tmp_path: Path) -> Path:
    """Module 1's real analysis of the sample spec, written out as its own JSON
    file for this test - generated fresh here rather than assumed to already
    exist at ``output/ecommerce_api.json`` (which is only present after running
    Module 1's own CLI, and must not be a hidden dependency of Module 3's tests)."""
    path = tmp_path / "module1_output.json"
    path.write_text(module1_result.model_dump_json(), encoding="utf-8")
    return path


def test_cli_end_to_end(tmp_path: Path, live_mock_server: str, module1_output_file: Path) -> None:
    module1_path = module1_output_file

    out_dir = tmp_path / "out"
    exit_code = main([
        str(module1_path), str(module1_path),  # second positional reused: dataset arg accepts Module 2 JSON; see below
        "--base-url", live_mock_server,
        "--api-key", VALID_API_KEY,
        "--seed", "123",
        "--iterations", "1",
        "--out", str(out_dir),
        "--quiet",
    ])
    # Using Module 1's own JSON as a (wrong-contract) "dataset" must be rejected cleanly, not crash:
    assert exit_code == 2
    assert not out_dir.exists()


def test_cli_rejects_missing_module1_file(tmp_path: Path, live_mock_server: str) -> None:
    exit_code = main([
        str(tmp_path / "missing.json"), str(tmp_path / "missing_dataset.json"),
        "--base-url", live_mock_server, "--quiet",
    ])
    assert exit_code == 2


def test_cli_runs_with_a_real_module2_dataset(
    tmp_path: Path, live_mock_server: str, relational_model, module1_output_file: Path
) -> None:
    from app.module2_synthetic_data.config import GenerationConfig
    from app.module2_synthetic_data.export_manager import dataset_to_dict
    from app.module2_synthetic_data.synthetic_generator import generate_dataset

    gen_config = GenerationConfig.from_profile_name("small", seed=5)
    dataset = generate_dataset(relational_model, gen_config)
    raw = dataset_to_dict(dataset, relational_model)
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps(raw), encoding="utf-8")

    out_dir = tmp_path / "out"
    exit_code = main([
        str(module1_output_file), str(dataset_path),
        "--base-url", live_mock_server,
        "--api-key", VALID_API_KEY,
        "--seed", "7",
        "--iterations", "1",
        "--out", str(out_dir),
        "--quiet",
    ])
    assert exit_code == 0
    assert (out_dir / "workflow_report.md").exists()
    assert (out_dir / "execution_results.json").exists()


def test_cli_runs_from_sqlite_and_records_dataset_provenance(
    tmp_path: Path,
    live_mock_server: str,
    relational_model,
    module1_output_file: Path,
):
    from app.module2_synthetic_data.config import GenerationConfig
    from app.module2_synthetic_data.database_manager import create_schema, write_tables
    from app.module2_synthetic_data.synthetic_generator import generate_dataset

    db_path = tmp_path / "module2.db"
    gen_config = GenerationConfig.from_profile_name(
        "small", seed=17, db_url=f"sqlite:///{db_path}"
    )
    generated = generate_dataset(relational_model, gen_config)
    engine, metadata = create_schema(gen_config.db_url, relational_model)
    tables = {name: generated.get_dataframe(name) for name in generated.entity_names}
    write_tables(engine, metadata, relational_model, tables)
    engine.dispose()

    out_dir = tmp_path / "sqlite-out"
    exit_code = main([
        str(module1_output_file),
        str(db_path),
        "--base-url", live_mock_server,
        "--api-key", VALID_API_KEY,
        "--workflows", "2",
        "--data-profile", "small",
        "--out", str(out_dir),
        "--quiet",
    ])
    assert exit_code == 0
    report = (out_dir / "workflow_report.md").read_text(encoding="utf-8")
    assert "Format: **sqlite**" in report
    assert "Profile: **small**" in report
    assert "Target mode: **external_api**" in report
    assert "Synthetic entity IDs belong to the Module 2 dataset." in report


def test_cli_fails_fast_when_target_server_is_unreachable(
    tmp_path: Path,
    relational_model,
    module1_output_file: Path,
    capsys,
):
    from app.module2_synthetic_data.config import GenerationConfig
    from app.module2_synthetic_data.export_manager import dataset_to_dict
    from app.module2_synthetic_data.synthetic_generator import generate_dataset

    gen_config = GenerationConfig.from_profile_name("small", seed=5)
    dataset = generate_dataset(relational_model, gen_config)
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps(dataset_to_dict(dataset, relational_model)), encoding="utf-8")

    unused_port = _free_port()
    out_dir = tmp_path / "unreachable-out"
    exit_code = main([
        str(module1_output_file),
        str(dataset_path),
        "--base-url",
        f"http://127.0.0.1:{unused_port}",
        "--out",
        str(out_dir),
        "--quiet",
    ])
    assert exit_code == 3
    err = capsys.readouterr().err
    assert "TARGET_API_UNREACHABLE" in err
    assert not out_dir.exists()


def test_cli_fails_fast_when_target_api_is_missing_required_endpoints(
    tmp_path: Path,
    relational_model,
    module1_output_file: Path,
    capsys,
):
    from fastapi import FastAPI
    from app.module2_synthetic_data.config import GenerationConfig
    from app.module2_synthetic_data.export_manager import dataset_to_dict
    from app.module2_synthetic_data.synthetic_generator import generate_dataset

    wrong_app = FastAPI(title="Wrong Target Service")

    @wrong_app.get("/health")
    def health():
        return {"status": "ok"}

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(wrong_app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not getattr(server, "started", False) and time.time() < deadline:
        time.sleep(0.02)

    try:
        gen_config = GenerationConfig.from_profile_name("small", seed=5)
        dataset = generate_dataset(relational_model, gen_config)
        dataset_path = tmp_path / "dataset.json"
        dataset_path.write_text(json.dumps(dataset_to_dict(dataset, relational_model)), encoding="utf-8")

        out_dir = tmp_path / "wrong-target-out"
        exit_code = main([
            str(module1_output_file),
            str(dataset_path),
            "--base-url",
            f"http://127.0.0.1:{port}",
            "--out",
            str(out_dir),
            "--quiet",
        ])
    finally:
        server.should_exit = True
        thread.join(timeout=5)

    assert exit_code == 4
    err = capsys.readouterr().err
    assert "MISSING_REQUIRED_ENDPOINTS" in err
    assert "POST /users" in err
    assert not out_dir.exists()


def test_total_workflows_are_distributed_by_configured_persona_weights():
    from app.module3_behaviour_engine.main import _distribute_workflows

    config = SimulationConfig(base_url="http://target")
    weights = {
        "casual_user": 3.0,
        "shopping_user": 1.0,
        "frequent_user": 0.0,
        "abandoning_user": 0.0,
    }
    for persona in config.personas:
        persona.weight = weights[persona.name]

    _distribute_workflows(config, 8)
    assert {persona.name: persona.iterations for persona in config.personas} == {
        "casual_user": 6,
        "shopping_user": 2,
        "frequent_user": 0,
        "abandoning_user": 0,
    }


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--iterations", "-1"], "--iterations cannot be negative."),
        (["--persona-weight", "shopping_user=2"], "--persona-weight requires --workflows."),
    ],
)
def test_cli_rejects_invalid_workflow_options(options, message, capsys):
    with pytest.raises(SystemExit) as error:
        main(["missing.json", "missing.db", "--base-url", "http://target", *options])

    assert error.value.code == 2
    assert message in capsys.readouterr().err

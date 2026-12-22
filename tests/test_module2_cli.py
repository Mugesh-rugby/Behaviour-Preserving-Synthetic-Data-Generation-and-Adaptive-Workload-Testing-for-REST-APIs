"""Integration test for app.module2_synthetic_data.main (the CLI)."""
from __future__ import annotations

from pathlib import Path

from app.module1_spec_analyser.exporter import result_to_json
from app.module2_synthetic_data.main import main


def test_cli_end_to_end(module1_result, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    m1_path = tmp_path / "module1.json"
    m1_path.write_text(result_to_json(module1_result))
    out_dir = tmp_path / "out"

    exit_code = main([str(m1_path), "--profile", "small", "--seed", "1", "--out", str(out_dir), "--quiet"])

    assert exit_code == 0
    assert (out_dir / "order.csv").exists()
    assert (out_dir / "dataset.json").exists()
    assert (out_dir / "quality_report.md").exists()
    assert (out_dir / "module2.db").exists()


def test_cli_rejects_missing_input_file(tmp_path: Path) -> None:
    exit_code = main([str(tmp_path / "nope.json"), "--out", str(tmp_path / "out"), "--quiet"])
    assert exit_code == 2


def test_cli_count_override(module1_result, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    m1_path = tmp_path / "module1.json"
    m1_path.write_text(result_to_json(module1_result))
    out_dir = tmp_path / "out"
    main([str(m1_path), "--profile", "small", "--count", "user=3", "--out", str(out_dir), "--quiet"])
    import pandas as pd

    assert len(pd.read_csv(out_dir / "user.csv")) == 3

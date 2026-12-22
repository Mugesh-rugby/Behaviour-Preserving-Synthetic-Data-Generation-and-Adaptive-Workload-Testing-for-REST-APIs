"""CSV/JSON export of a generated dataset."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.module2_synthetic_data.integrity_validator import QualityReport
from app.module2_synthetic_data.models import RelationalModel
from app.module2_synthetic_data.synthetic_generator import GeneratedDataset

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: str) -> str:
    return (_SAFE_NAME.sub("_", name).strip("._") or "entity")[:80]


def export_csv(dataset: GeneratedDataset, output_dir: Path) -> dict[str, Path]:
    """Write ``<entity>.csv`` for every entity. Returns entity name -> path written."""
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for name in dataset.entity_names:
        path = (output_dir / f"{_safe(name)}.csv").resolve()
        if output_dir not in path.parents:
            raise ValueError("Refusing to write outside the output directory.")
        dataset.get_dataframe(name).to_csv(path, index=False)
        written[name] = path
    return written


def dataset_to_dict(dataset: GeneratedDataset, model: RelationalModel) -> dict[str, Any]:
    """The combined JSON export: entities, relationships and generation metadata —
    a clean, serialisable description of what was generated and how, for anything
    (e.g. Module 3) that would rather read one file than several CSVs."""
    return {
        "contract_name": "module2.synthetic_dataset",
        "contract_version": "1.0.0",
        "source_api_title": model.source_api_title,
        "generation_meta": {
            "seed": dataset.config.seed,
            "profile": dataset.config.profile.name,
            "row_counts": dataset.summary(),
            "pattern_fallback_count": dataset.stats.pattern_fallback_count,
        },
        "entities": {
            name: {
                "kind": entity.kind.value,
                "primary_key": entity.primary_key,
                "primary_key_is_synthetic": entity.primary_key_is_synthetic,
                "parent_entity": entity.parent_entity,
                "fields": [f.name for f in entity.fields],
                "records": json.loads(dataset.get_dataframe(name).to_json(orient="records", date_format="iso")),
            }
            for name, entity in model.entities.items()
        },
        "relationships": [
            {
                "kind": r.kind, "from_entity": r.from_entity, "to_entity": r.to_entity,
                "fk_field": r.fk_field, "via_entity": r.via_entity, "basis": r.basis,
                "corroborated_by_module1_dependency": r.is_corroborated(),
            }
            for r in model.relationships
        ],
        "ambiguous_relationships": [
            {"entity": a.entity, "note": a.note, "candidates": a.candidates} for a in model.ambiguous
        ],
        "excluded_schemas": model.excluded_schemas,
    }


def export_json(dataset: GeneratedDataset, model: RelationalModel, output_path: Path) -> Path:
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(dataset_to_dict(dataset, model), indent=2, default=str), encoding="utf-8")
    return output_path


def export_quality_report(report: QualityReport, output_path: Path) -> Path:
    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report.to_markdown(), encoding="utf-8")
    return output_path

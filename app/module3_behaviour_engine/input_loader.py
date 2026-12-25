"""Load Module 1's analysis output and Module 2's generated dataset.

Module 1's result is loaded through Module 2's own ``load_module1_result``
(itself validated against ``app.models.api_models.AnalysisResult``) rather
than a second, parallel loader - there must be exactly one way this project
parses that contract.

Module 2's dataset can be read from either its combined JSON export or the
SQLite database it writes. The loaded records retain their source metadata
and relational keys so Module 3 can use generated values without confusing
their identifiers with identifiers created by the target API.
"""
from __future__ import annotations

import json
import random
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.models.api_models import AnalysisResult
from app.module2_synthetic_data.input_loader import InputLoadError, load_module1_result

__all__ = [
    "InputLoadError",
    "load_module1_result",
    "DatasetSource",
    "DatasetRecordSelection",
    "DatasetRecordSelector",
    "load_dataset_source",
]

SUPPORTED_DATASET_CONTRACT = "module2.synthetic_dataset"


@dataclass(frozen=True)
class DatasetRecordSelection:
    entity: str
    index: int
    record: dict[str, Any]


class DatasetSource:
    """Read-only view over Module 2's generated records, by entity name."""

    def __init__(
        self,
        records_by_entity: dict[str, list[dict[str, Any]]],
        *,
        source_path: str | None = None,
        source_format: str | None = None,
        profile: str | None = None,
        seed: int | None = None,
        primary_keys: dict[str, list[str]] | None = None,
        foreign_keys: list[dict[str, str]] | None = None,
    ) -> None:
        self._records = records_by_entity
        self.source_path = source_path
        self.source_format = source_format
        self.profile = profile
        self.seed = seed
        self.primary_keys = primary_keys or {}
        self.foreign_keys = foreign_keys or []

    @property
    def entity_names(self) -> list[str]:
        return list(self._records)

    @property
    def row_counts(self) -> dict[str, int]:
        return {name: len(rows) for name, rows in self._records.items()}

    def records(self, entity: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self._records.get(entity, [])]

    def records_for_foreign_key(self, entity: str, field_name: str, value: Any) -> list[dict[str, Any]]:
        return [
            row for row in self.records(entity)
            if row.get(field_name) == value
        ]

    def validate_referential_integrity(self) -> list[str]:
        """Return dataset FK violations, using Module 2's actual key metadata."""
        errors: list[str] = []
        for entity, fields in self.primary_keys.items():
            for field_name in fields:
                values = [row.get(field_name) for row in self._records.get(entity, [])]
                if len(values) != len(set(values)):
                    errors.append(f"{entity}.{field_name} contains duplicate primary-key values.")

        for foreign_key in self.foreign_keys:
            entity = foreign_key["entity"]
            field_name = foreign_key["field"]
            target_entity = foreign_key["target_entity"]
            target_field = foreign_key["target_field"]
            target_values = {
                row.get(target_field)
                for row in self._records.get(target_entity, [])
            }
            for row_index, row in enumerate(self._records.get(entity, [])):
                value = row.get(field_name)
                if value is not None and value not in target_values:
                    errors.append(
                        f"{entity}[{row_index}].{field_name}={value!r} does not reference "
                        f"{target_entity}.{target_field}."
                    )
        return errors

    def metadata(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "source_format": self.source_format,
            "profile": self.profile,
            "seed": self.seed,
            "row_counts": self.row_counts,
            "primary_keys": self.primary_keys,
            "foreign_keys": self.foreign_keys,
        }


class DatasetRecordSelector:
    """Select deterministic or seeded-random Module 2 rows for one simulation."""

    def __init__(self, dataset: DatasetSource | None, seed: int, mode: str = "round_robin") -> None:
        if mode not in {"round_robin", "random"}:
            raise ValueError("Dataset selection mode must be 'round_robin' or 'random'.")
        self.dataset = dataset
        self.mode = mode
        self._rng = random.Random(seed)
        self._cursors: dict[str, int] = {}
        self._seen_values: dict[str, set[str]] = {}
        self._unique_value_counters: dict[str, int] = {}

    def _select(self, entity: str, rows: list[dict[str, Any]], cursor_key: str) -> DatasetRecordSelection | None:
        if not rows:
            return None
        if self.mode == "random":
            index = self._rng.randrange(len(rows))
        else:
            index = self._cursors.get(cursor_key, 0) % len(rows)
            self._cursors[cursor_key] = self._cursors.get(cursor_key, 0) + 1
        return DatasetRecordSelection(entity=entity, index=index, record=dict(rows[index]))

    def select_record(self, entity: str) -> DatasetRecordSelection | None:
        if self.dataset is None:
            return None
        return self._select(entity, self.dataset.records(entity), entity)

    def select_record_for_fields(
        self,
        entity_hint: str | None,
        field_names: set[str],
    ) -> DatasetRecordSelection | None:
        """Choose an exact entity or the closest matching generated record shape."""
        if self.dataset is None:
            return None
        if entity_hint in self.dataset.entity_names and self.dataset.records(entity_hint):
            selection = self.select_record(entity_hint)
            if selection is not None and entity_hint == "user" and "email" in field_names:
                email = selection.record.get("email")
                if isinstance(email, str):
                    used = self._seen_values.setdefault("user.email", set())
                    if email in used:
                        counter = self._unique_value_counters.get("user.email", 1)
                        self._unique_value_counters["user.email"] = counter + 1
                        local, separator, domain = email.partition("@")
                        selection.record["email"] = (
                            f"{local}+m3-{counter}@{domain}" if separator else f"{email}-m3-{counter}"
                        )
                    used.add(selection.record["email"])
            return selection

        candidates: list[tuple[tuple[int, int], str]] = []
        for candidate in self.dataset.entity_names:
            rows = self.dataset.records(candidate)
            if not rows:
                continue
            primary_keys = set(self.dataset.primary_keys.get(candidate, []))
            fields = set(rows[0]) - primary_keys
            overlap = len(field_names & fields)
            if overlap:
                candidates.append(((overlap, -len(fields - field_names)), candidate))
        if not candidates:
            return None
        _, chosen_entity = max(candidates, key=lambda item: (item[0], item[1]))
        return self.select_record(chosen_entity)

    def select_related_record(
        self,
        entity: str,
        foreign_key: str,
        value: Any,
    ) -> DatasetRecordSelection | None:
        if self.dataset is None:
            return None
        rows = self.dataset.records_for_foreign_key(entity, foreign_key, value)
        return self._select(entity, rows, f"{entity}:{foreign_key}:{value!r}")

    def select_record_with_related(
        self,
        entity: str,
        child_entity: str,
        child_foreign_key: str,
    ) -> DatasetRecordSelection | None:
        """Select a parent record that has at least one FK-linked child record, if any exist."""
        if self.dataset is None:
            return None
        primary_keys = self.dataset.primary_keys.get(entity, [])
        pk_field = primary_keys[0] if primary_keys else "id"
        child_fk_values = {
            row.get(child_foreign_key)
            for row in self.dataset.records(child_entity)
            if row.get(child_foreign_key) is not None
        }
        rows = self.dataset.records(entity)
        eligible = [
            (index, row)
            for index, row in enumerate(rows)
            if row.get(pk_field) in child_fk_values
        ]
        if not eligible:
            return self.select_record(entity)
        cursor_key = f"{entity}:with:{child_entity}.{child_foreign_key}"
        if self.mode == "random":
            chosen_index, chosen_row = self._rng.choice(eligible)
        else:
            pos = self._cursors.get(cursor_key, 0) % len(eligible)
            self._cursors[cursor_key] = self._cursors.get(cursor_key, 0) + 1
            chosen_index, chosen_row = eligible[pos]
        return DatasetRecordSelection(entity=entity, index=chosen_index, record=dict(chosen_row))

    def select_live_index(self, count: int) -> int:
        if count < 1:
            raise ValueError("A live selection requires at least one target API record.")
        if self.mode == "random":
            return self._rng.randrange(count)
        cursor_key = "__target_api_product__"
        index = self._cursors.get(cursor_key, 0) % count
        self._cursors[cursor_key] = self._cursors.get(cursor_key, 0) + 1
        return index

    def select_live_value(self, values: list[Any], excluded: set[Any] | None = None) -> Any:
        candidates = [value for value in values if value not in (excluded or set())]
        if not candidates:
            candidates = values
        if not candidates:
            raise ValueError("A live selection requires at least one target API value.")
        if self.mode == "random":
            return self._rng.choice(candidates)
        cursor_key = "__target_api_cart_product__"
        index = self._cursors.get(cursor_key, 0) % len(candidates)
        self._cursors[cursor_key] = self._cursors.get(cursor_key, 0) + 1
        return candidates[index]


def _from_json_export(path: Path, data_profile: str | None = None) -> DatasetSource:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("contract_name") != SUPPORTED_DATASET_CONTRACT:
        actual = raw.get("contract_name") if isinstance(raw, dict) else type(raw).__name__
        raise InputLoadError(
            "UNSUPPORTED_DATASET_CONTRACT",
            f"Expected Module 2 dataset contract '{SUPPORTED_DATASET_CONTRACT}', got '{actual}'.",
        )
    entities = raw.get("entities", {})
    if not isinstance(entities, dict):
        raise InputLoadError("INVALID_DATASET_ENTITIES", "Module 2 dataset 'entities' must be an object.")
    records = {
        name: entity.get("records", [])
        for name, entity in entities.items()
        if isinstance(entity, dict)
    }
    primary_keys = {
        name: [entity["primary_key"]]
        for name, entity in entities.items()
        if isinstance(entity, dict) and entity.get("primary_key")
    }
    foreign_keys = [
        {
            "entity": relation["from_entity"],
            "field": relation["fk_field"],
            "target_entity": relation["to_entity"],
            "target_field": primary_keys.get(relation["to_entity"], ["id"])[0],
        }
        for relation in raw.get("relationships", [])
        if relation.get("from_entity") in entities and relation.get("to_entity") in entities
    ]
    generation_meta = raw.get("generation_meta", {})
    source = DatasetSource(
        records,
        source_path=str(path.resolve()),
        source_format="json",
        profile=data_profile or generation_meta.get("profile"),
        seed=generation_meta.get("seed"),
        primary_keys=primary_keys,
        foreign_keys=foreign_keys,
    )
    errors = source.validate_referential_integrity()
    if errors:
        raise InputLoadError("DATASET_REFERENTIAL_INTEGRITY", "; ".join(errors[:5]))
    return source


def _from_sqlite(path: Path, data_profile: str | None = None) -> DatasetSource:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        ]
        records: dict[str, list[dict[str, Any]]] = {}
        primary_keys: dict[str, list[str]] = {}
        foreign_keys: list[dict[str, str]] = []
        for table in tables:
            quoted = table.replace('"', '""')
            columns = connection.execute(f'PRAGMA table_info("{quoted}")').fetchall()
            primary_keys[table] = [row["name"] for row in columns if row["pk"]]
            rows = connection.execute(f'SELECT * FROM "{quoted}"').fetchall()
            records[table] = [dict(row) for row in rows]
            for foreign_key in connection.execute(f'PRAGMA foreign_key_list("{quoted}")').fetchall():
                foreign_keys.append({
                    "entity": table,
                    "field": foreign_key["from"],
                    "target_entity": foreign_key["table"],
                    "target_field": foreign_key["to"],
                })
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            details = ", ".join(
                f"{row['table']} row {row['rowid']} references missing {row['parent']}"
                for row in violations[:5]
            )
            raise InputLoadError("DATASET_REFERENTIAL_INTEGRITY", details)
        source = DatasetSource(
            records,
            source_path=str(path.resolve()),
            source_format="sqlite",
            profile=data_profile,
            primary_keys=primary_keys,
            foreign_keys=foreign_keys,
        )
        errors = source.validate_referential_integrity()
        if errors:
            raise InputLoadError("DATASET_REFERENTIAL_INTEGRITY", "; ".join(errors[:5]))
        return source
    finally:
        connection.close()


def load_dataset_source(source: str | Path, data_profile: str | None = None) -> DatasetSource:
    """Load a Module 2 dataset and validate its relational references.

    Raises :class:`InputLoadError` with a stable ``code`` on any problem.
    """
    path = Path(source)
    if not path.is_file():
        raise InputLoadError("DATASET_FILE_NOT_FOUND", f"Module 2 dataset file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            return _from_json_export(path, data_profile)
        except json.JSONDecodeError as exc:
            raise InputLoadError("INVALID_DATASET_JSON", f"Module 2 dataset is not valid JSON: {exc}") from exc
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        try:
            return _from_sqlite(path, data_profile)
        except sqlite3.Error as exc:
            raise InputLoadError("INVALID_DATASET_DB", f"Could not read Module 2 SQLite database: {exc}") from exc
    raise InputLoadError(
        "UNSUPPORTED_DATASET_FORMAT",
        f"Unsupported Module 2 dataset file extension '{suffix}'; expected .json, .db or .sqlite.",
    )


def load_both(module1_source: str | Path | dict, dataset_source: str | Path) -> tuple[AnalysisResult, DatasetSource]:
    """Convenience: load Module 1's output and Module 2's dataset together."""
    return load_module1_result(module1_source), load_dataset_source(dataset_source)

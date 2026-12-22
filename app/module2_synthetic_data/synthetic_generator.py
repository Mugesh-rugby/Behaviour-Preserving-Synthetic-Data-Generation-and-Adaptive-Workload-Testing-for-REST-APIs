"""Generate relationally-consistent synthetic rows for every entity.

Entities are generated in the model's topological order (parents/targets
before dependants, computed via NetworkX in ``RelationalModel.generation_order``)
so that every foreign key is filled from values that already exist — rows are
never generated in isolation and then patched up afterwards.
"""
from __future__ import annotations

import logging

import pandas as pd

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.models import EntityKind, EntitySpec, FieldRole, RelationalModel
from app.module2_synthetic_data.value_generators import GenerationStats, ValueGenerator

logger = logging.getLogger(__name__)


class GenerationError(Exception):
    """Raised when the model cannot be generated (e.g. a dangling parent reference)."""


class GeneratedDataset:
    """Clean, typed interface to a generation run — this is what Module 3 consumes.

    Only exposes read-only views (copies) of the generated tables, so a
    downstream consumer cannot accidentally corrupt the generator's own state.
    """

    def __init__(self, model: RelationalModel, tables: dict[str, pd.DataFrame], stats: GenerationStats, config: GenerationConfig) -> None:
        self.model = model
        self._tables = tables
        self.stats = stats
        self.config = config

    @property
    def entity_names(self) -> list[str]:
        return list(self._tables)

    def get_dataframe(self, entity: str) -> pd.DataFrame:
        if entity not in self._tables:
            raise KeyError(f"Unknown entity '{entity}'; known entities: {sorted(self._tables)}")
        return self._tables[entity].copy()

    def get_ids(self, entity: str) -> list:  # type: ignore[type-arg]
        pk = self.model.entities[entity].primary_key
        return self._tables[entity][pk].tolist()

    def sample_id(self, entity: str, rng=None) -> object:  # type: ignore[no-untyped-def]
        import random as _random

        ids = self.get_ids(entity)
        if not ids:
            raise GenerationError(f"Entity '{entity}' has no generated rows to sample an id from.")
        return (rng or _random).choice(ids)

    def row_count(self, entity: str) -> int:
        return len(self._tables[entity])

    def summary(self) -> dict[str, int]:
        return {name: len(df) for name, df in self._tables.items()}


class SyntheticGenerator:
    """Generates one table per entity, in topological (dependency-safe) order."""

    def __init__(self, model: RelationalModel, config: GenerationConfig) -> None:
        self.model = model
        self.config = config
        self.value_generator = ValueGenerator(config)
        self.tables: dict[str, pd.DataFrame] = {}

    def run(self) -> GeneratedDataset:
        for entity_name in self.model.generation_order():
            entity = self.model.entities[entity_name]
            rows = self._generate_root_rows(entity) if entity.kind == EntityKind.ROOT else self._generate_child_rows(entity)
            columns = [f.name for f in entity.fields] + list(entity.value_objects)
            df = pd.DataFrame(rows, columns=columns) if rows else pd.DataFrame(columns=columns)
            self.tables[entity_name] = _with_nullable_dtypes(df, entity)
            logger.info("Generated %d rows for entity '%s'", len(rows), entity_name)
        return GeneratedDataset(self.model, self.tables, self.value_generator.stats, self.config)

    # -- row construction -----------------------------------------------
    def _fk_value(self, references_entity: str, field_name: str) -> object:
        target_entity = self.model.entities[references_entity]
        target_table = self.tables.get(references_entity)
        if target_table is None or target_table.empty:
            raise GenerationError(
                f"Cannot generate foreign key '{field_name}' -> '{references_entity}': "
                f"'{references_entity}' has no generated rows yet (its configured count may be 0)."
            )
        return self.value_generator.random.choice(target_table[target_entity.primary_key].tolist())

    def _generate_root_rows(self, entity: EntitySpec) -> list[dict]:
        count = self.config.count_for(entity.name)
        return [self._generate_row(entity, index) for index in range(count)]

    def _generate_row(self, entity: EntitySpec, index: int, forced: dict | None = None) -> dict:
        row: dict = dict(forced or {})
        for f in entity.fields:
            if f.name in row:
                continue
            if f.role == FieldRole.PRIMARY_KEY:
                row[f.name] = index + 1
            elif f.role == FieldRole.FOREIGN_KEY:
                assert f.references_entity is not None
                row[f.name] = self._fk_value(f.references_entity, f.name)
            else:
                unique_key = f"{entity.name}.{f.name}" if f.format == "email" else None
                row[f.name] = self.value_generator.generate(f, unique_key=unique_key)
        for vo_name, vo_fields in entity.value_objects.items():
            row[vo_name] = {vf.name: self.value_generator.generate(vf) for vf in vo_fields}
        return row

    def _generate_child_rows(self, entity: EntitySpec) -> list[dict]:
        assert entity.parent_entity is not None
        parent_table = self.tables.get(entity.parent_entity)
        if parent_table is None:
            raise GenerationError(f"Child entity '{entity.name}' requires parent '{entity.parent_entity}' to be generated first.")
        parent_pk = self.model.entities[entity.parent_entity].primary_key
        parent_fk_field = next(f.name for f in entity.fields if f.role == FieldRole.FOREIGN_KEY and f.references_entity == entity.parent_entity)

        parent_ids = parent_table[parent_pk].tolist()
        if not parent_ids:
            return []

        total_target = self.config.entity_counts.get(entity.name)
        lo, hi = self.config.profile.min_children_per_parent, self.config.profile.max_children_per_parent
        per_parent_counts = self._distribute_child_counts(len(parent_ids), total_target, lo, hi)

        rows: list[dict] = []
        index = 0
        for parent_id, n in zip(parent_ids, per_parent_counts):
            for _ in range(n):
                rows.append(self._generate_row(entity, index, forced={parent_fk_field: parent_id}))
                index += 1
        return rows

    def _distribute_child_counts(self, num_parents: int, total_target: int | None, lo: int, hi: int) -> list[int]:
        """An explicit total is spread as evenly as possible (every parent gets >= ``lo``
        when there is at least that much to give out); otherwise each parent
        independently gets a random count in ``[lo, hi]``."""
        if total_target is None:
            return [self.value_generator.random.randint(lo, hi) for _ in range(num_parents)]
        base = max(total_target // num_parents, min(lo, total_target))
        counts = [base] * num_parents
        remainder = total_target - base * num_parents
        for i in range(max(remainder, 0)):
            counts[i % num_parents] += 1
        return counts


def _with_nullable_dtypes(df: pd.DataFrame, entity: EntitySpec) -> pd.DataFrame:
    """Use pandas' nullable Int64/boolean dtypes so an integer/boolean column with some
    ``None`` values (from an optional field) is not silently upcast to float64, which
    would otherwise make every value fail an "is this an int?" compliance check."""
    if df.empty:
        return df
    for f in entity.fields:
        if f.name not in df.columns:
            continue
        if f.type == "integer" and f.role == FieldRole.ATTRIBUTE and f.enum is None:
            df[f.name] = df[f.name].astype("Int64")
        elif f.type == "boolean":
            df[f.name] = df[f.name].astype("boolean")
    return df


def generate_dataset(model: RelationalModel, config: GenerationConfig) -> GeneratedDataset:
    """Generate every entity's table and return a :class:`GeneratedDataset`."""
    return SyntheticGenerator(model, config).run()

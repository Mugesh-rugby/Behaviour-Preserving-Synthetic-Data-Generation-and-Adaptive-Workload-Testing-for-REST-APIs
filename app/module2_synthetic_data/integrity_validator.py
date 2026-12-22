"""Compute real quality metrics on a generated dataset — never fabricated.

Every number in :class:`QualityReport` is computed by actually checking the
generated pandas DataFrames against the relational model's declared
constraints; nothing here is a placeholder or an assumed value.
"""
from __future__ import annotations

import numbers
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

from app.module2_synthetic_data.models import FieldRole, RelationalModel
from app.module2_synthetic_data.synthetic_generator import GeneratedDataset


@dataclass
class FieldComplianceResult:
    field: str
    checked: int
    passed: int

    @property
    def rate(self) -> float:
        return round(self.passed / self.checked, 4) if self.checked else 1.0


@dataclass
class EntityQuality:
    entity: str
    row_count: int
    primary_key_uniqueness_rate: float
    required_field_completeness: float
    referential_integrity_rate: float | None  # None when the entity has no foreign keys
    schema_compliance_rate: float
    field_compliance: list[FieldComplianceResult] = field(default_factory=list)
    foreign_key_orphans: dict[str, int] = field(default_factory=dict)  # fk field -> orphan count


@dataclass
class QualityReport:
    entities: dict[str, EntityQuality] = field(default_factory=dict)
    pattern_fallback_count: int = 0

    @property
    def overall_schema_compliance_rate(self) -> float:
        return _weighted_mean([(e.schema_compliance_rate, e.row_count) for e in self.entities.values()])

    @property
    def overall_referential_integrity_rate(self) -> float:
        pairs = [(e.referential_integrity_rate, e.row_count) for e in self.entities.values() if e.referential_integrity_rate is not None]
        return _weighted_mean(pairs) if pairs else 1.0

    @property
    def overall_required_field_completeness(self) -> float:
        return _weighted_mean([(e.required_field_completeness, e.row_count) for e in self.entities.values()])

    @property
    def overall_primary_key_uniqueness_rate(self) -> float:
        return _weighted_mean([(e.primary_key_uniqueness_rate, e.row_count) for e in self.entities.values()])

    def to_markdown(self) -> str:
        lines = [
            "# Module 2 — Data Quality Report", "",
            "All figures below are computed from an actual generated dataset (see the run metadata); "
            "none are placeholders.", "",
            "| Entity | Rows | PK uniqueness | Required-field completeness | Referential integrity | Schema compliance |",
            "|---|---|---|---|---|---|",
        ]
        for name, q in self.entities.items():
            ref = f"{q.referential_integrity_rate:.2%}" if q.referential_integrity_rate is not None else "n/a (no FKs)"
            lines.append(f"| {name} | {q.row_count} | {q.primary_key_uniqueness_rate:.2%} | "
                          f"{q.required_field_completeness:.2%} | {ref} | {q.schema_compliance_rate:.2%} |")
        lines += [
            "", "## Overall",
            f"- Primary-key uniqueness: **{self.overall_primary_key_uniqueness_rate:.2%}**",
            f"- Required-field completeness: **{self.overall_required_field_completeness:.2%}**",
            f"- Referential integrity: **{self.overall_referential_integrity_rate:.2%}**",
            f"- Schema compliance: **{self.overall_schema_compliance_rate:.2%}**",
            f"- Regex-pattern fields that fell back to a non-matching random string: **{self.pattern_fallback_count}** "
            "(reported honestly rather than silently claimed as compliant)",
        ]
        return "\n".join(lines)


def _weighted_mean(pairs: list[tuple[float, int]]) -> float:
    total_weight = sum(w for _, w in pairs)
    if total_weight == 0:
        return 1.0
    return round(sum(v * w for v, w in pairs) / total_weight, 4)


def validate_dataset(dataset: GeneratedDataset, model: RelationalModel) -> QualityReport:
    report = QualityReport(pattern_fallback_count=dataset.stats.pattern_fallback_count)
    for name, entity in model.entities.items():
        df = dataset.get_dataframe(name)
        report.entities[name] = _validate_entity(entity, df, dataset)
    return report


def _validate_entity(entity, df: pd.DataFrame, dataset: GeneratedDataset) -> EntityQuality:  # type: ignore[no-untyped-def]
    row_count = len(df)
    pk_rate = (df[entity.primary_key].nunique() / row_count) if row_count and entity.primary_key in df else 1.0

    required_fields = [f.name for f in entity.fields if f.required]
    if required_fields and row_count:
        completeness = float(df[required_fields].notna().all(axis=1).mean())
    else:
        completeness = 1.0

    fk_results: dict[str, int] = {}
    fk_rates: list[float] = []
    for f in entity.fields:
        if f.role != FieldRole.FOREIGN_KEY or not row_count:
            continue
        assert f.references_entity is not None
        valid_ids = set(dataset.get_ids(f.references_entity))
        orphans = int((~df[f.name].isin(valid_ids)).sum())
        fk_results[f.name] = orphans
        fk_rates.append(1 - orphans / row_count)
    referential_rate = (sum(fk_rates) / len(fk_rates)) if fk_rates else None

    field_results = [_check_field_compliance(f, df) for f in entity.fields if f.name in df.columns]
    schema_rate = _weighted_mean([(r.rate, r.checked) for r in field_results]) if field_results else 1.0

    return EntityQuality(
        entity=entity.name, row_count=row_count, primary_key_uniqueness_rate=round(pk_rate, 4),
        required_field_completeness=round(completeness, 4), referential_integrity_rate=round(referential_rate, 4) if referential_rate is not None else None,
        schema_compliance_rate=round(schema_rate, 4), field_compliance=field_results, foreign_key_orphans=fk_results,
    )


def _check_field_compliance(f, df: pd.DataFrame) -> FieldComplianceResult:  # type: ignore[no-untyped-def]
    series = df[f.name]
    non_null = series.dropna()
    checked = len(non_null)
    if checked == 0:
        return FieldComplianceResult(field=f.name, checked=0, passed=0)

    passed = 0
    compiled = re.compile(f.pattern) if f.pattern else None
    for value in non_null:
        ok = True
        if f.enum is not None:
            ok = value in f.enum
        else:
            if f.type == "integer":
                ok = isinstance(value, numbers.Integral) and not isinstance(value, bool)
            elif f.type == "number":
                ok = isinstance(value, numbers.Real) and not isinstance(value, bool)
            elif f.type == "string":
                ok = isinstance(value, (str, datetime, date, pd.Timestamp))
            if ok and f.minimum is not None and isinstance(value, (int, float)):
                ok = value >= f.minimum
            if ok and f.maximum is not None and isinstance(value, (int, float)):
                ok = value <= f.maximum
            if ok and f.min_length is not None and isinstance(value, str):
                ok = len(value) >= f.min_length
            if ok and f.max_length is not None and isinstance(value, str):
                ok = len(value) <= f.max_length
            if ok and compiled is not None and isinstance(value, str):
                ok = bool(compiled.fullmatch(value))
        passed += int(ok)
    return FieldComplianceResult(field=f.name, checked=checked, passed=passed)

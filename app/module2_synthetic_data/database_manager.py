"""SQLAlchemy storage: build tables from the relational model and write generated rows.

Kept entirely separate from generation logic (per the brief's requirement to
"keep database operations separate from the generation logic") — this module
only ever receives already-generated DataFrames; it never invents data.

The default ``db_url`` is a local SQLite file, since no PostgreSQL server is
available in this development sandbox. The table/column definitions use only
generic SQLAlchemy types (``Integer``, ``String``, ``Float``, ``Boolean``,
``DateTime``, ``JSON``), so the same code works unchanged against a
``postgresql://`` URL — nothing here is SQLite-specific except the default.
"""
from __future__ import annotations

import json
import logging

import pandas as pd
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    insert,
)
from sqlalchemy.engine import Engine

from app.module2_synthetic_data.models import EntityKind, FieldRole, RelationalModel

logger = logging.getLogger(__name__)

_TYPE_MAP = {"integer": Integer, "number": Float, "boolean": Boolean, "string": String(length=None)}


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record) -> None:  # type: ignore[no-untyped-def]
    """SQLite does not enforce foreign keys unless this pragma is set per-connection."""
    if type(dbapi_connection).__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _column_type(field):  # type: ignore[no-untyped-def]
    if field.format in {"date-time", "date_time", "date"}:
        return DateTime
    return _TYPE_MAP.get(field.type, String(length=None))


def build_metadata(model: RelationalModel) -> MetaData:
    """Build SQLAlchemy ``Table`` objects for every entity, with real FK constraints."""
    metadata = MetaData()
    tables: dict[str, Table] = {}

    # Tables are declared in generation order so every ForeignKey() target table object
    # already exists (SQLAlchemy accepts string refs too, but this is more explicit).
    for name in model.generation_order():
        entity = model.entities[name]
        columns: list[Column] = []
        for f in entity.fields:
            col_type = _column_type(f)
            if f.role == FieldRole.PRIMARY_KEY:
                columns.append(Column(f.name, col_type, primary_key=True))
            elif f.role == FieldRole.FOREIGN_KEY:
                assert f.references_entity is not None
                target_pk = model.entities[f.references_entity].primary_key
                columns.append(Column(f.name, col_type, ForeignKey(f"{f.references_entity}.{target_pk}"), nullable=not f.required))
            else:
                columns.append(Column(f.name, col_type, nullable=not f.required))
        for vo_name in entity.value_objects:
            columns.append(Column(vo_name, JSON, nullable=True))
        tables[name] = Table(name, metadata, *columns)
    return metadata


def create_schema(db_url: str, model: RelationalModel) -> tuple[Engine, MetaData]:
    """Create (or recreate) every entity's table at ``db_url``."""
    engine = create_engine(db_url)
    metadata = build_metadata(model)
    metadata.drop_all(engine)
    metadata.create_all(engine)
    logger.info("Created %d tables at %s", len(metadata.tables), db_url)
    return engine, metadata


def _row_for_insert(row: dict, columns: set[str]) -> dict:
    out = {}
    for key, value in row.items():
        if key not in columns:
            continue
        if isinstance(value, dict):
            out[key] = json.dumps(value)
        elif isinstance(value, pd.Timestamp):
            out[key] = value.to_pydatetime()
        elif value is None or (not isinstance(value, (list, dict)) and pd.isna(value)):
            out[key] = None
        else:
            out[key] = value
    return out


def write_tables(engine: Engine, metadata: MetaData, model: RelationalModel, tables: dict[str, pd.DataFrame]) -> dict[str, int]:
    """Insert every entity's rows, in dependency order, so foreign keys always resolve."""
    written: dict[str, int] = {}
    with engine.begin() as connection:
        for name in model.generation_order():
            df = tables.get(name)
            if df is None or df.empty:
                written[name] = 0
                continue
            sa_table = metadata.tables[name]
            columns = set(sa_table.c.keys())
            records = [_row_for_insert(r, columns) for r in df.to_dict(orient="records")]
            connection.execute(insert(sa_table), records)
            written[name] = len(records)
    logger.info("Wrote rows: %s", written)
    return written

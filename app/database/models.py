"""SQLAlchemy ORM models for projects, experiments, and live monitoring snapshots.

Plaintext API keys, bearer tokens, and passwords are NEVER stored in these tables.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ApiProject(Base):
    __tablename__ = "api_projects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    base_url: Mapped[str] = mapped_column(String(500), default="")
    spec_source: Mapped[str] = mapped_column(String(500), default="")
    endpoint_count: Mapped[int] = mapped_column(Integer, default=0)
    schema_count: Mapped[int] = mapped_column(Integer, default=0)
    dependency_count: Mapped[int] = mapped_column(Integer, default=0)
    analysis_json: Mapped[str] = mapped_column(Text, default="{}")
    auth_scheme_summary: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    experiments: Mapped[list["ExperimentRecord"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class ExperimentRecord(Base):
    __tablename__ = "experiments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("api_projects.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="created")
    strategy: Mapped[str] = mapped_column(String(40), default="fixed_vs_adaptive")
    target_mode: Mapped[str] = mapped_column(String(40), default="external_api")
    base_url: Mapped[str] = mapped_column(String(500), default="")
    stop_reason: Mapped[str] = mapped_column(String(300), default="")
    config_json: Mapped[str] = mapped_column(Text, default="{}")
    dataset_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    workflow_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    fixed_metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    adaptive_metrics_json: Mapped[str] = mapped_column(Text, default="{}")
    ucb1_history_json: Mapped[str] = mapped_column(Text, default="{}")
    comparison_json: Mapped[str] = mapped_column(Text, default="{}")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_dir: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[ApiProject | None] = relationship(back_populates="experiments")
    intervals: Mapped[list["IntervalSnapshot"]] = relationship(
        back_populates="experiment", cascade="all, delete-orphan"
    )


class IntervalSnapshot(Base):
    __tablename__ = "interval_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    experiment_id: Mapped[str] = mapped_column(ForeignKey("experiments.id"), index=True)
    strategy: Mapped[str] = mapped_column(String(40), nullable=False)
    interval_index: Mapped[int] = mapped_column(Integer, nullable=False)
    arm_id: Mapped[str] = mapped_column(String(100), nullable=False)
    elapsed_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    concurrent_users: Mapped[int] = mapped_column(Integer, default=1)
    total_requests: Mapped[int] = mapped_column(Integer, default=0)
    error_rate: Mapped[float] = mapped_column(Float, default=0.0)
    rps: Mapped[float] = mapped_column(Float, default=0.0)
    throughput_rps: Mapped[float] = mapped_column(Float, default=0.0)
    avg_response_time_ms: Mapped[float] = mapped_column(Float, default=0.0)
    p95_response_time_ms: Mapped[float] = mapped_column(Float, default=0.0)
    p99_response_time_ms: Mapped[float] = mapped_column(Float, default=0.0)
    reward: Mapped[float] = mapped_column(Float, default=0.0)
    ucb1_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    experiment: Mapped[ExperimentRecord] = relationship(back_populates="intervals")


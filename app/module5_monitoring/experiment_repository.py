"""SQLite repository for API projects, experiments, and interval snapshots."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import ApiProject, ExperimentRecord, IntervalSnapshot


def _loads(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except ValueError:
        return fallback


class ExperimentRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def create_project(
        self,
        *,
        project_id: str,
        name: str,
        description: str = "",
        base_url: str = "",
        spec_source: str = "",
        endpoint_count: int = 0,
        schema_count: int = 0,
        dependency_count: int = 0,
        analysis_dict: dict[str, Any] | None = None,
        auth_schemes: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            record = ApiProject(
                id=project_id,
                name=name,
                description=description,
                base_url=base_url,
                spec_source=spec_source,
                endpoint_count=endpoint_count,
                schema_count=schema_count,
                dependency_count=dependency_count,
                analysis_json=json.dumps(analysis_dict or {}, default=str),
                auth_scheme_summary=json.dumps(auth_schemes or [], default=str),
            )
            session.add(record)
            session.commit()
            return self.serialize_project(record, include_analysis=False)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            rows = session.scalars(select(ApiProject).order_by(desc(ApiProject.created_at))).all()
            return [self.serialize_project(row, include_analysis=False) for row in rows]

    def get_project(self, project_id: str, *, include_analysis: bool = True) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(ApiProject, project_id)
            if row is None:
                return None
            return self.serialize_project(row, include_analysis=include_analysis)

    def create_experiment(
        self,
        *,
        experiment_id: str,
        project_id: str | None,
        name: str,
        strategy: str,
        target_mode: str,
        base_url: str,
        config: dict[str, Any],
        status: str = "running",
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            record = ExperimentRecord(
                id=experiment_id,
                project_id=project_id,
                name=name,
                status=status,
                strategy=strategy,
                target_mode=target_mode,
                base_url=base_url,
                config_json=json.dumps(config, default=str),
            )
            session.add(record)
            session.commit()
            return self.serialize_experiment(record)

    def record_interval(
        self,
        experiment_id: str,
        strategy: str,
        metrics: dict[str, Any],
    ) -> None:
        with self._session_factory() as session:
            snap = IntervalSnapshot(
                experiment_id=experiment_id,
                strategy=strategy,
                interval_index=int(metrics.get("interval_index", 0)),
                arm_id=str(metrics.get("arm_id", "")),
                elapsed_seconds=float(metrics.get("elapsed_seconds", 0.0)),
                concurrent_users=int(metrics.get("concurrent_users", 1)),
                total_requests=int(metrics.get("total_requests", 0)),
                error_rate=float(metrics.get("error_rate", 0.0)),
                rps=float(metrics.get("rps", 0.0)),
                throughput_rps=float(metrics.get("throughput_rps", 0.0)),
                avg_response_time_ms=float(metrics.get("avg_response_time_ms", 0.0)),
                p95_response_time_ms=float(metrics.get("p95_response_time_ms", 0.0)),
                p99_response_time_ms=float(metrics.get("p99_response_time_ms", 0.0)),
                reward=float(metrics.get("reward", 0.0)),
                ucb1_score=metrics.get("ucb1_score"),
                payload_json=json.dumps(metrics, default=str),
            )
            session.add(snap)
            session.commit()

    def complete_experiment(
        self,
        experiment_id: str,
        *,
        status: str,
        stop_reason: str = "",
        dataset_summary: dict[str, Any] | None = None,
        workflow_summary: dict[str, Any] | None = None,
        fixed_metrics: dict[str, Any] | None = None,
        adaptive_metrics: dict[str, Any] | None = None,
        ucb1_history: dict[str, Any] | None = None,
        comparison: dict[str, Any] | None = None,
        output_dir: str = "",
        error_message: str | None = None,
    ) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(ExperimentRecord, experiment_id)
            if row is None:
                return None
            row.status = status
            row.stop_reason = stop_reason
            if dataset_summary is not None:
                row.dataset_summary_json = json.dumps(dataset_summary, default=str)
            if workflow_summary is not None:
                row.workflow_summary_json = json.dumps(workflow_summary, default=str)
            if fixed_metrics is not None:
                row.fixed_metrics_json = json.dumps(fixed_metrics, default=str)
            if adaptive_metrics is not None:
                row.adaptive_metrics_json = json.dumps(adaptive_metrics, default=str)
            if ucb1_history is not None:
                row.ucb1_history_json = json.dumps(ucb1_history, default=str)
            if comparison is not None:
                row.comparison_json = json.dumps(comparison, default=str)
            if output_dir:
                row.output_dir = output_dir
            row.error_message = error_message
            row.completed_at = datetime.now(timezone.utc)
            session.commit()
            return self.serialize_experiment(row)

    def list_experiments(self, project_id: str | None = None) -> list[dict[str, Any]]:
        with self._session_factory() as session:
            stmt = select(ExperimentRecord).order_by(desc(ExperimentRecord.created_at))
            if project_id:
                stmt = stmt.where(ExperimentRecord.project_id == project_id)
            rows = session.scalars(stmt).all()
            return [self.serialize_experiment(row) for row in rows]

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        with self._session_factory() as session:
            row = session.get(ExperimentRecord, experiment_id)
            if row is None:
                return None
            intervals = session.scalars(
                select(IntervalSnapshot)
                .where(IntervalSnapshot.experiment_id == experiment_id)
                .order_by(IntervalSnapshot.id)
            ).all()
            data = self.serialize_experiment(row)
            data["intervals"] = [
                {
                    "strategy": s.strategy,
                    **_loads(s.payload_json, {}),
                }
                for s in intervals
            ]
            return data

    @staticmethod
    def serialize_project(row: ApiProject, *, include_analysis: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": row.id,
            "name": row.name,
            "description": row.description,
            "base_url": row.base_url,
            "spec_source": row.spec_source,
            "endpoint_count": row.endpoint_count,
            "schema_count": row.schema_count,
            "dependency_count": row.dependency_count,
            "auth_schemes": _loads(row.auth_scheme_summary, []),
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        if include_analysis:
            payload["analysis"] = _loads(row.analysis_json, {})
        return payload

    @staticmethod
    def serialize_experiment(row: ExperimentRecord) -> dict[str, Any]:
        return {
            "id": row.id,
            "project_id": row.project_id,
            "name": row.name,
            "status": row.status,
            "strategy": row.strategy,
            "target_mode": row.target_mode,
            "base_url": row.base_url,
            "stop_reason": row.stop_reason,
            "config": _loads(row.config_json, {}),
            "dataset_summary": _loads(row.dataset_summary_json, {}),
            "workflow_summary": _loads(row.workflow_summary_json, {}),
            "fixed_metrics": _loads(row.fixed_metrics_json, {}),
            "adaptive_metrics": _loads(row.adaptive_metrics_json, {}),
            "ucb1_history": _loads(row.ucb1_history_json, {}),
            "comparison": _loads(row.comparison_json, {}),
            "error_message": row.error_message,
            "output_dir": row.output_dir,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        }


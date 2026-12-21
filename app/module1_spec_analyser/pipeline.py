"""Orchestration of the whole Module 1 analysis."""
from __future__ import annotations

import logging
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

from app.core.config import Settings
from app.models.api_models import (
    AnalysisMeta,
    AnalysisOptions,
    AnalysisResult,
    ApiMetadata,
    ApiSummary,
    AuthSchemeSummary,
    DependencyReport,
    GraphModel,
    Issue,
    SourceInfo,
)

from .constants import BLOCKING_ERROR_CODES
from .dependency_analyser import DependencyAnalyser
from .endpoint_extractor import EndpointExtractor
from .graph_builder import analyse_graph, build_graph, graph_to_model
from .loader import LoadedSpec
from .ref_resolver import RefResolver
from .schema_analyser import SchemaAnalyser, build_schema_catalogue
from .security_analyser import SecurityAnalyser
from .validator import SpecValidator, build_validation_report

logger = logging.getLogger(__name__)


def source_info(loaded: LoadedSpec | None) -> SourceInfo:
    if loaded is None:
        return SourceInfo(type="inline")
    return SourceInfo(
        type=loaded.source_type,  # type: ignore[arg-type]
        name=loaded.source_name,
        format=loaded.format,  # type: ignore[arg-type]
        size_bytes=loaded.size_bytes,
    )


def analyse_spec(
    spec: object,
    settings: Settings,
    *,
    source: SourceInfo | None = None,
    continue_on_error: bool = False,
    min_dependency_confidence: float | None = None,
) -> AnalysisResult:
    """Run validation, extraction, schema/security analysis, dependency inference and graphing.

    If fatal validation errors exist the analysis is not performed (result has
    ``meta.analysis_performed = False``) unless ``continue_on_error`` is set and
    none of the errors is *blocking* (e.g. missing ``paths``).
    """
    started = time.perf_counter()
    min_conf = settings.min_dependency_confidence if min_dependency_confidence is None else min_dependency_confidence
    source = source or SourceInfo(type="inline")

    validator = SpecValidator(spec, settings)
    report = validator.validate()
    metadata = validator.metadata

    blocking = any(e.code in BLOCKING_ERROR_CODES for e in report.errors)
    proceed = not blocking and (report.is_valid or continue_on_error)

    issues: list[Issue] = list(report.errors) + list(report.warnings)
    endpoints = []
    schemas = []
    scheme_list = []
    dependencies = DependencyReport()
    graph_model = GraphModel()
    graph_stats = None

    if proceed:
        assert isinstance(spec, dict)
        resolver = RefResolver(spec)
        schema_analyser = SchemaAnalyser(resolver, settings.schema_max_depth)
        security = SecurityAnalyser(spec, resolver)
        extraction = EndpointExtractor(spec, resolver, schema_analyser, security).extract()
        endpoints = extraction.endpoints
        scheme_list = list(security.schemes.values())
        schemas = build_schema_catalogue(spec, endpoints, schema_analyser)
        dependencies = DependencyAnalyser(endpoints, min_conf).analyse()

        graph = build_graph(endpoints, dependencies.edges)
        graph_model = graph_to_model(graph)
        graph_stats = analyse_graph(graph, dependencies.edges, settings.max_cycles_reported)
        issues.extend(security.issues)
        issues.extend(extraction.issues)

    final_report = build_validation_report(issues, report.reference_stats)

    components = spec.get("components") if isinstance(spec, dict) and isinstance(spec.get("components"), dict) else {}
    raw_schemas = components.get("schemas") if isinstance(components.get("schemas"), dict) else {}
    method_counts = Counter(ep.method for ep in endpoints)
    summary = ApiSummary(
        api_title=metadata.title,
        api_version=metadata.version,
        openapi_version=metadata.openapi_version,
        endpoint_count=len(endpoints),
        http_method_distribution=dict(sorted(method_counts.items())),
        component_schema_count=len(raw_schemas),
        schema_catalogue_count=len(schemas),
        authentication_schemes=[AuthSchemeSummary(name=s.name, type=s.type, category=s.category) for s in scheme_list],
        validation_status=final_report.status,
        error_count=len(final_report.errors),
        warning_count=len(final_report.warnings),
        dependency_count=len(dependencies.edges),
        reference_resolution_rate=final_report.reference_stats.resolution_rate,
    )

    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    result = AnalysisResult(
        contract_name=settings.contract_name,
        contract_version=settings.contract_version,
        meta=AnalysisMeta(
            analysis_id=uuid.uuid4().hex,
            generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            processing_time_ms=elapsed_ms,
            analyser_version=settings.app_version,
            analysis_performed=proceed,
            source=source,
            options=AnalysisOptions(continue_on_error=continue_on_error, min_dependency_confidence=min_conf),
        ),
        summary=summary,
        api_metadata=metadata if isinstance(metadata, ApiMetadata) else ApiMetadata(),
        validation=final_report,
        security_schemes=scheme_list,
        endpoints=endpoints,
        schemas=schemas,
        dependencies=dependencies.edges,
        ambiguous_relations=dependencies.ambiguous,
        unresolved_relations=dependencies.unresolved,
        graph=graph_model,
        graph_analysis=graph_stats,
    )
    logger.info(
        "Analysis %s finished: %d endpoints, %d dependencies, status=%s, %.1f ms",
        result.meta.analysis_id, len(endpoints), len(dependencies.edges), final_report.status.value, elapsed_ms,
    )
    return result


def analyse_loaded(loaded: LoadedSpec, settings: Settings, **kwargs) -> AnalysisResult:  # type: ignore[no-untyped-def]
    """Analyse a :class:`LoadedSpec` produced by the loader."""
    return analyse_spec(loaded.spec, settings, source=source_info(loaded), **kwargs)

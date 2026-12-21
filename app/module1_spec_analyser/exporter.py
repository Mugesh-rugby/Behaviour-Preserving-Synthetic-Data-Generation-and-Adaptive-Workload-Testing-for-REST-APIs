"""Export of the analysis result (JSON contract and GraphML)."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import networkx as nx

from app.models.api_models import AnalysisResult, GraphModel

from .graph_builder import build_graph, graph_to_graphml

logger = logging.getLogger(__name__)

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def result_to_dict(result: AnalysisResult) -> dict[str, Any]:
    """Serialise the full contract. Keys whose value is ``None`` are omitted."""
    return result.model_dump(mode="json", exclude_none=True)


def result_to_json(result: AnalysisResult, indent: int | None = 2) -> str:
    return json.dumps(result_to_dict(result), indent=indent, ensure_ascii=False)


def graph_model_to_dict(graph: GraphModel) -> dict[str, Any]:
    return graph.model_dump(mode="json", exclude_none=True)


def rebuild_graph(result: AnalysisResult) -> nx.DiGraph:
    """Re-create the NetworkX graph from a result (used for GraphML export)."""
    from app.models.api_models import EndpointInfo  # local import keeps the module light

    endpoints: list[EndpointInfo] = result.endpoints
    return build_graph(endpoints, result.dependencies)


def result_graphml(result: AnalysisResult) -> str:
    return graph_to_graphml(rebuild_graph(result))


def _safe_stem(name: str) -> str:
    stem = _SAFE_NAME.sub("_", name).strip("._") or "analysis"
    return stem[:80]


def write_outputs(result: AnalysisResult, output_dir: Path, stem: str | None = None, graphml: bool = True) -> dict[str, Path]:
    """Write ``<stem>.json`` (and ``<stem>.graphml``) into ``output_dir``.

    File names are sanitised so that no path can escape ``output_dir``.
    """
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    base = _safe_stem(stem or result.summary.api_title or result.meta.analysis_id)

    written: dict[str, Path] = {}
    json_path = (output_dir / f"{base}.json").resolve()
    if output_dir not in json_path.parents:
        raise ValueError("Refusing to write outside the output directory.")
    json_path.write_text(result_to_json(result), encoding="utf-8")
    written["json"] = json_path

    if graphml and result.meta.analysis_performed:
        graphml_path = (output_dir / f"{base}.graphml").resolve()
        graphml_path.write_text(result_graphml(result), encoding="utf-8")
        written["graphml"] = graphml_path
    logger.info("Wrote analysis outputs: %s", ", ".join(str(p) for p in written.values()))
    return written

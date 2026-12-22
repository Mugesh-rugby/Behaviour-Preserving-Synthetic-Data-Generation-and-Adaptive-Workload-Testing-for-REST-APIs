"""Module 2 - Relational Synthetic Data Generator.

Builds relationally-consistent synthetic data from Module 1's OpenAPI
analysis output. See ``docs/module2_documentation.md`` for the full pipeline,
the entity/relationship inference rules, and known limitations.
"""
from .config import GenerationConfig
from .entity_mapper import build_entity_candidates
from .input_loader import InputLoadError, load_module1_result
from .models import RelationalModel
from .relationship_mapper import map_relationships
from .synthetic_generator import GeneratedDataset, generate_dataset

__all__ = [
    "GenerationConfig",
    "GeneratedDataset",
    "InputLoadError",
    "RelationalModel",
    "build_entity_candidates",
    "generate_dataset",
    "load_module1_result",
    "map_relationships",
]


def build_model(module1_output) -> RelationalModel:  # type: ignore[no-untyped-def]
    """Convenience: load (if a path/dict) -> map entities -> map relationships."""
    from app.models.api_models import AnalysisResult

    result = module1_output if isinstance(module1_output, AnalysisResult) else load_module1_result(module1_output)
    model = build_entity_candidates(result)
    map_relationships(model, result)
    return model

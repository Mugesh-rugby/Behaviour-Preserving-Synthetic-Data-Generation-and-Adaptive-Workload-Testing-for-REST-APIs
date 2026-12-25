"""Module 3 - Behaviour and Workflow Simulator.

Consumes Module 1's analysis output and Module 2's generated dataset to build
and execute stateful, persona-driven API workflows against a target API, and
report real execution metrics. See ``docs/module3_documentation.md``.
"""
from .config import PersonaConfig, SimulationConfig
from .input_loader import DatasetSource, InputLoadError, load_dataset_source, load_module1_result
from .pipeline import SimulationRun, run_simulation, write_outputs

__all__ = [
    "DatasetSource",
    "InputLoadError",
    "PersonaConfig",
    "SimulationConfig",
    "SimulationRun",
    "load_dataset_source",
    "load_module1_result",
    "run_simulation",
    "write_outputs",
]

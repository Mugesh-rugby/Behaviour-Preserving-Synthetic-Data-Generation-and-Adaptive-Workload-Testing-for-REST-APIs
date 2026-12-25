"""Configuration for Module 3 (target API, credentials, personas, execution limits)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.module3_behaviour_engine.models import BehaviourState


@dataclass
class PersonaConfig:
    """One configurable user-behaviour persona (Feature 4).

    ``role_sequence`` names *roles*, not concrete endpoints, so the same
    persona definition works against any OpenAPI spec that has operations
    classified into these roles by Module 1 (``operation_kind``/
    ``resource_entity``) - see ``persona_manager.py`` for how a role resolves
    to an actual operation.
    """

    name: str
    role_sequence: list[str]
    think_time_min_seconds: float = 0.0
    think_time_max_seconds: float = 0.0
    continue_probability: float = 1.0  # chance of continuing after the configured abandonment state
    iterations: int = 1
    weight: float = 1.0  # relative share of virtual users assigned this persona (Module 4 readiness)
    abandon_after_state: BehaviourState | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.continue_probability <= 1.0:
            raise ValueError("continue_probability must be between 0 and 1.")
        if self.iterations < 0:
            raise ValueError("iterations cannot be negative.")
        if self.weight < 0:
            raise ValueError("persona weight cannot be negative.")


def _default_personas() -> list[PersonaConfig]:
    return [
        PersonaConfig(
            name="casual_user",
            role_sequence=["login", "list_products", "read_product"],
            think_time_min_seconds=0.0,
            think_time_max_seconds=0.05,
        ),
        PersonaConfig(
            name="shopping_user",
            role_sequence=["login", "list_products", "add_to_cart", "create_order", "read_order"],
            think_time_min_seconds=0.0,
            think_time_max_seconds=0.05,
        ),
        PersonaConfig(
            name="frequent_user",
            role_sequence=[
                "login", "list_products", "read_product", "list_products", "read_product",
                "add_to_cart", "add_to_cart", "create_order", "read_order",
            ],
            think_time_min_seconds=0.0,
            think_time_max_seconds=0.05,
            iterations=2,
        ),
        PersonaConfig(
            name="abandoning_user",
            role_sequence=["login", "list_products", "add_to_cart", "create_order"],
            think_time_min_seconds=0.0,
            think_time_max_seconds=0.05,
            continue_probability=0.0,  # stops after add_to_cart; never reaches create_order
            abandon_after_state=BehaviourState.CART_UPDATED,
        ),
    ]


@dataclass
class SimulationConfig:
    """Everything that controls one simulation run."""

    base_url: str
    personas: list[PersonaConfig] = field(default_factory=_default_personas)
    seed: int = 42
    request_timeout_seconds: float = 10.0
    api_key: str | None = None  # static credential for an "apiKeyAuth"-style scheme, if one exists
    registration_entity: str = "user"  # which Module-2 entity's shape to use for the registration-like step's body
    output_dir: Path = field(default_factory=lambda: Path("output_module3"))
    max_step_retries: int = 0  # deliberately 0: a failed step ends the workflow, it is not silently retried
    product_selection_mode: Literal["round_robin", "random"] = "round_robin"
    execution_mode: Literal["sequential"] = "sequential"
    target_mode: Literal["external_api", "demo_reference_api"] = "external_api"
    synthetic_data_profile: str | None = None

    def __post_init__(self) -> None:
        if self.product_selection_mode not in {"round_robin", "random"}:
            raise ValueError("product_selection_mode must be 'round_robin' or 'random'.")
        if self.execution_mode != "sequential":
            raise ValueError("Module 3 currently supports sequential execution only.")
        if self.target_mode not in {"external_api", "demo_reference_api"}:
            raise ValueError("target_mode must be 'external_api' or 'demo_reference_api'.")

    def persona_by_name(self, name: str) -> PersonaConfig:
        for persona in self.personas:
            if persona.name == name:
                return persona
        raise KeyError(f"Unknown persona '{name}'; known personas: {[p.name for p in self.personas]}")

"""Workload action (arm) definitions consumed by the UCB1 adaptive controller."""
from __future__ import annotations

from dataclasses import dataclass, field

from app.module4_adaptive_engine.config import WorkloadConfig


@dataclass(frozen=True)
class WorkloadArm:
    """One bounded workload action the adaptive engine can select for an interval."""

    arm_id: str
    label: str
    concurrency: int
    workflows_per_interval: int
    rps_limit: float
    persona_weights: dict[str, float] = field(default_factory=dict)
    description: str = ""


def default_workload_arms(config: WorkloadConfig) -> list[WorkloadArm]:
    """Build 5 bounded workload arms scaled safely to ``config.max_concurrency`` and ``config.max_rps``."""
    low_c = 1
    med_c = max(1, min(config.max_concurrency, max(2, config.max_concurrency // 2)))
    high_c = max(1, config.max_concurrency)

    low_rps = min(config.max_rps, max(5.0, config.max_rps * 0.4))
    med_rps = min(config.max_rps, max(8.0, config.max_rps * 0.7))
    high_rps = config.max_rps

    return [
        WorkloadArm(
            arm_id="low_concurrency",
            label="Low Concurrency",
            concurrency=low_c,
            workflows_per_interval=max(1, low_c),
            rps_limit=low_rps,
            persona_weights={"casual_user": 1.0, "shopping_user": 1.0, "frequent_user": 1.0, "abandoning_user": 1.0},
            description="Low-intensity balanced workload.",
        ),
        WorkloadArm(
            arm_id="medium_concurrency",
            label="Medium Concurrency",
            concurrency=med_c,
            workflows_per_interval=max(2, med_c),
            rps_limit=med_rps,
            persona_weights={"casual_user": 1.0, "shopping_user": 2.0, "frequent_user": 1.0, "abandoning_user": 1.0},
            description="Moderate concurrency with shopping emphasis.",
        ),
        WorkloadArm(
            arm_id="high_concurrency",
            label="High Concurrency",
            concurrency=high_c,
            workflows_per_interval=max(2, high_c),
            rps_limit=high_rps,
            persona_weights={"casual_user": 1.0, "shopping_user": 2.0, "frequent_user": 2.0, "abandoning_user": 1.0},
            description="Maximum configured concurrency within safety limits.",
        ),
        WorkloadArm(
            arm_id="browse_heavy_mix",
            label="Browse-Heavy Mix",
            concurrency=med_c,
            workflows_per_interval=max(2, med_c),
            rps_limit=med_rps,
            persona_weights={"casual_user": 4.0, "shopping_user": 1.0, "frequent_user": 0.5, "abandoning_user": 1.0},
            description="Alternative persona mix dominated by read/browse behaviour.",
        ),
        WorkloadArm(
            arm_id="checkout_heavy_mix",
            label="Checkout-Heavy Mix",
            concurrency=med_c,
            workflows_per_interval=max(2, med_c),
            rps_limit=med_rps,
            persona_weights={"casual_user": 0.5, "shopping_user": 3.0, "frequent_user": 2.0, "abandoning_user": 0.5},
            description="Alternative persona mix emphasising write/checkout paths.",
        ),
    ]


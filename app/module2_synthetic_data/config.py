"""Configuration for Module 2 (dataset size, seed, storage targets).

All counts are *targets*: an entity whose rows are generated as children of
another entity (e.g. order items, one or more per order) uses
``min_children_per_parent``/``max_children_per_parent`` instead of an exact
count, since the exact number depends on the parent rows actually generated.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass(frozen=True)
class SizeProfile:
    """A named dataset-size preset. Counts are defaults, not requirements:
    the config's ``entity_counts`` overrides, keyed by entity name, win."""

    name: str
    default_count: int
    min_children_per_parent: int = 1
    max_children_per_parent: int = 3


SMALL = SizeProfile("small", default_count=10)
MEDIUM = SizeProfile("medium", default_count=100)
LARGE = SizeProfile("large", default_count=1000)
PROFILES = {"small": SMALL, "medium": MEDIUM, "large": LARGE}


@dataclass
class GenerationConfig:
    """Everything that controls one generation run.

    ``entity_counts`` overrides the profile's default count for specific
    entities by name (e.g. ``{"user": 50, "product": 200}``); any entity not
    listed uses ``profile.default_count`` (or, for a child/junction entity,
    ``min_children_per_parent``/``max_children_per_parent`` per parent row).
    """

    profile: SizeProfile = field(default_factory=lambda: MEDIUM)
    entity_counts: dict[str, int] = field(default_factory=dict)
    seed: int = 42
    optional_field_fill_rate: float = 0.8
    locale: str = "en_US"
    default_integer_min: int = 1
    default_integer_max: int = 100_000
    default_number_min: float = 0.0
    default_number_max: float = 10_000.0
    default_string_min_length: int = 3
    default_string_max_length: int = 40
    output_dir: Path = field(default_factory=lambda: Path("output_module2"))
    db_url: str = "sqlite:///output_module2/module2.db"
    # Anchor point for "recent" synthetic timestamps (e.g. order placed dates).
    # Deliberately a *fixed* constant, not ``datetime.now()``: two independently
    # constructed ``GenerationConfig`` objects with the same seed must produce
    # byte-identical datetimes (reproducibility), which a wall-clock-based
    # default cannot guarantee (two calls microseconds apart can still land on
    # different values near the sampled boundary). Callers who want
    # timestamps anchored to the real current time can pass their own
    # ``datetime.now(timezone.utc)`` explicitly; that is their choice to make,
    # not something reproducibility should depend on implicitly.
    reference_now: datetime = field(
        default_factory=lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)
    )

    def count_for(self, entity_name: str) -> int:
        return self.entity_counts.get(entity_name, self.profile.default_count)

    @classmethod
    def from_profile_name(cls, name: str, **overrides) -> "GenerationConfig":  # type: ignore[no-untyped-def]
        if name not in PROFILES:
            raise ValueError(f"Unknown size profile '{name}'; choose one of {sorted(PROFILES)}.")
        return cls(profile=PROFILES[name], **overrides)

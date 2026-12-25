"""Configuration and safety limits for Module 4 (Adaptive Workload Engine)."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

WorkloadProfileName = Literal["baseline", "low", "medium", "high", "custom"]

# Hard upper bounds to prevent accidental uncontrolled load on a laptop or target API.
HARD_MAX_VIRTUAL_USERS = 20
HARD_MAX_CONCURRENCY = 10
HARD_MAX_RPS = 50.0
HARD_MAX_DURATION_SECONDS = 300.0


@dataclass
class RewardWeights:
    """Weights for the transparent, multi-objective UCB1 reward function."""

    throughput: float = 0.35
    latency: float = 0.35
    error_rate: float = 0.25
    concurrency_efficiency: float = 0.05

    def __post_init__(self) -> None:
        values = (self.throughput, self.latency, self.error_rate, self.concurrency_efficiency)
        if any(v < 0 for v in values):
            raise ValueError("Reward weights must be non-negative.")
        if sum(values) <= 0:
            raise ValueError("At least one reward weight must be positive.")


@dataclass
class StopConditions:
    """Configurable safety stop thresholds evaluated after each interval."""

    max_error_rate: float = 0.50
    max_consecutive_high_error_intervals: int = 2
    max_p95_latency_ms: float | None = None

    def __post_init__(self) -> None:
        if not 0.0 <= self.max_error_rate <= 1.0:
            raise ValueError("max_error_rate must be between 0 and 1.")
        if self.max_consecutive_high_error_intervals < 1:
            raise ValueError("max_consecutive_high_error_intervals must be >= 1.")


@dataclass
class WorkloadConfig:
    """Safe, bounded configuration for fixed and adaptive workload experiments."""

    base_url: str
    profile: WorkloadProfileName = "baseline"
    virtual_users: int = 2
    max_concurrency: int = 4
    spawn_rate: float = 1.0
    duration_seconds: float = 10.0
    interval_seconds: float = 2.0
    max_intervals: int = 6
    max_rps: float = 15.0
    think_time_min_seconds: float = 0.0
    think_time_max_seconds: float = 0.05
    request_timeout_seconds: float = 5.0
    latency_target_ms: float = 150.0
    ucb1_exploration_c: float = 1.414
    seed: int = 42
    api_key: str | None = None
    authorized: bool = False
    allow_destructive: bool = False
    target_mode: Literal["external_api", "demo_reference_api"] = "external_api"
    persona_weights: dict[str, float] = field(default_factory=dict)
    reward_weights: RewardWeights = field(default_factory=RewardWeights)
    stop_conditions: StopConditions = field(default_factory=StopConditions)
    output_dir: Path = field(default_factory=lambda: Path("output_module4"))

    def __post_init__(self) -> None:
        if self.virtual_users < 1 or self.virtual_users > HARD_MAX_VIRTUAL_USERS:
            raise ValueError(f"virtual_users must be between 1 and {HARD_MAX_VIRTUAL_USERS}.")
        if self.max_concurrency < 1 or self.max_concurrency > HARD_MAX_CONCURRENCY:
            raise ValueError(f"max_concurrency must be between 1 and {HARD_MAX_CONCURRENCY}.")
        if self.spawn_rate <= 0:
            raise ValueError("spawn_rate must be positive.")
        if self.duration_seconds <= 0 or self.duration_seconds > HARD_MAX_DURATION_SECONDS:
            raise ValueError(f"duration_seconds must be in (0, {HARD_MAX_DURATION_SECONDS}].")
        if self.interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive.")
        if self.max_intervals < 1:
            raise ValueError("max_intervals must be >= 1.")
        if self.max_rps <= 0 or self.max_rps > HARD_MAX_RPS:
            raise ValueError(f"max_rps must be in (0, {HARD_MAX_RPS}].")
        if self.ucb1_exploration_c < 0:
            raise ValueError("ucb1_exploration_c cannot be negative.")
        if self.latency_target_ms <= 0:
            raise ValueError("latency_target_ms must be positive.")
        if self.request_timeout_seconds <= 0:
            raise ValueError("request_timeout_seconds must be positive.")
        if self.think_time_min_seconds < 0 or self.think_time_max_seconds < self.think_time_min_seconds:
            raise ValueError("Invalid think_time range.")

    @classmethod
    def from_profile(
        cls,
        base_url: str,
        profile: WorkloadProfileName,
        **overrides: object,
    ) -> "WorkloadConfig":
        presets: dict[WorkloadProfileName, dict[str, object]] = {
            "baseline": {"virtual_users": 1, "max_concurrency": 1, "duration_seconds": 6.0, "max_intervals": 3, "max_rps": 10.0},
            "low": {"virtual_users": 2, "max_concurrency": 2, "duration_seconds": 8.0, "max_intervals": 4, "max_rps": 15.0},
            "medium": {"virtual_users": 3, "max_concurrency": 4, "duration_seconds": 12.0, "max_intervals": 6, "max_rps": 25.0},
            "high": {"virtual_users": 5, "max_concurrency": 6, "duration_seconds": 15.0, "max_intervals": 6, "max_rps": 40.0},
            "custom": {},
        }
        if profile not in presets:
            raise ValueError(f"Unknown workload profile '{profile}'.")
        params = {**presets[profile], **overrides, "base_url": base_url, "profile": profile}
        return cls(**params)  # type: ignore[arg-type]

    def to_safe_dict(self) -> dict[str, object]:
        """Serialize configuration without ever exposing credentials."""
        return {
            "base_url": self.base_url,
            "target_mode": self.target_mode,
            "profile": self.profile,
            "virtual_users": self.virtual_users,
            "max_concurrency": self.max_concurrency,
            "spawn_rate": self.spawn_rate,
            "duration_seconds": self.duration_seconds,
            "interval_seconds": self.interval_seconds,
            "max_intervals": self.max_intervals,
            "max_rps": self.max_rps,
            "think_time_min_seconds": self.think_time_min_seconds,
            "think_time_max_seconds": self.think_time_max_seconds,
            "request_timeout_seconds": self.request_timeout_seconds,
            "latency_target_ms": self.latency_target_ms,
            "ucb1_exploration_c": self.ucb1_exploration_c,
            "seed": self.seed,
            "api_key_configured": self.api_key is not None,
            "authorized": self.authorized,
            "allow_destructive": self.allow_destructive,
            "persona_weights": dict(self.persona_weights),
            "reward_weights": {
                "throughput": self.reward_weights.throughput,
                "latency": self.reward_weights.latency,
                "error_rate": self.reward_weights.error_rate,
                "concurrency_efficiency": self.reward_weights.concurrency_efficiency,
            },
            "stop_conditions": {
                "max_error_rate": self.stop_conditions.max_error_rate,
                "max_consecutive_high_error_intervals": self.stop_conditions.max_consecutive_high_error_intervals,
                "max_p95_latency_ms": self.stop_conditions.max_p95_latency_ms,
            },
        }


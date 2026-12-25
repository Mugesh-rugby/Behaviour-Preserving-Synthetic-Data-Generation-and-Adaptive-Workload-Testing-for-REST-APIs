"""Transparent multi-objective reward calculator for Module 4."""
from __future__ import annotations

from dataclasses import dataclass

from app.module4_adaptive_engine.config import RewardWeights


@dataclass(frozen=True)
class RewardBreakdown:
    reward: float
    throughput_score: float
    latency_score: float
    error_score: float
    concurrency_score: float
    client_4xx_penalty: float
    server_5xx_penalty: float
    timeout_penalty: float
    formula: str


def calculate_reward(
    *,
    throughput_rps: float,
    p95_latency_ms: float,
    total_requests: int,
    http_4xx: int,
    http_5xx: int,
    timeouts: int,
    connection_errors: int,
    concurrent_users: int,
    weights: RewardWeights,
    latency_target_ms: float,
    max_rps: float,
    max_concurrency: int,
) -> RewardBreakdown:
    """Compute a bounded reward in ``[0, 1]`` balancing throughput, latency, errors and concurrency.

    HTTP 4xx, HTTP 5xx, and timeouts/connection errors are penalised separately
    (server faults and timeouts weigh more heavily than client 4xx responses).
    An interval with zero sent requests receives reward ``0.0``.
    """
    if total_requests <= 0:
        return RewardBreakdown(
            reward=0.0,
            throughput_score=0.0,
            latency_score=0.0,
            error_score=0.0,
            concurrency_score=0.0,
            client_4xx_penalty=0.0,
            server_5xx_penalty=0.0,
            timeout_penalty=0.0,
            formula="no_requests_observed -> 0.0",
        )

    throughput_score = max(0.0, min(1.0, throughput_rps / max(max_rps, 1e-9)))
    latency_score = 1.0 / (1.0 + max(0.0, p95_latency_ms) / max(latency_target_ms, 1e-9))

    client_4xx_ratio = http_4xx / total_requests
    server_5xx_ratio = http_5xx / total_requests
    timeout_ratio = (timeouts + connection_errors) / total_requests

    client_4xx_penalty = min(1.0, client_4xx_ratio * 1.0)
    server_5xx_penalty = min(1.0, server_5xx_ratio * 2.0)
    timeout_penalty = min(1.0, timeout_ratio * 2.5)
    combined_penalty = min(1.0, client_4xx_penalty + server_5xx_penalty + timeout_penalty)
    error_score = max(0.0, 1.0 - combined_penalty)

    concurrency_score = max(0.0, min(1.0, 1.0 - (max(1, concurrent_users) - 1) / max(max_concurrency, 1)))

    total_weight = (
        weights.throughput
        + weights.latency
        + weights.error_rate
        + weights.concurrency_efficiency
    )
    reward = (
        weights.throughput * throughput_score
        + weights.latency * latency_score
        + weights.error_rate * error_score
        + weights.concurrency_efficiency * concurrency_score
    ) / total_weight

    return RewardBreakdown(
        reward=round(max(0.0, min(1.0, reward)), 6),
        throughput_score=round(throughput_score, 6),
        latency_score=round(latency_score, 6),
        error_score=round(error_score, 6),
        concurrency_score=round(concurrency_score, 6),
        client_4xx_penalty=round(client_4xx_penalty, 6),
        server_5xx_penalty=round(server_5xx_penalty, 6),
        timeout_penalty=round(timeout_penalty, 6),
        formula=(
            "weighted_avg(throughput/max_rps, 1/(1+p95/target), "
            "1-min(1, 4xx_rate + 2*5xx_rate + 2.5*timeout_conn_rate), concurrency_efficiency)"
        ),
    )


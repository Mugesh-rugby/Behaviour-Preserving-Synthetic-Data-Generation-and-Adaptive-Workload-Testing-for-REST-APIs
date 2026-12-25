"""Module 4 - Adaptive Workload Engine (UCB1 over ThreadPoolExecutor + httpx)."""
from app.module4_adaptive_engine.adaptive_runner import run_adaptive_workload
from app.module4_adaptive_engine.config import RewardWeights, StopConditions, WorkloadConfig
from app.module4_adaptive_engine.fixed_runner import WorkloadRunResult, run_fixed_workload
from app.module4_adaptive_engine.performance_monitor import IntervalMetrics, aggregate_interval_metrics
from app.module4_adaptive_engine.pipeline import Module4ExperimentResult, run_fixed_vs_adaptive_experiment
from app.module4_adaptive_engine.report_generator import build_comparison, write_module4_outputs
from app.module4_adaptive_engine.reward_calculator import RewardBreakdown, calculate_reward
from app.module4_adaptive_engine.ucb1 import UCB1Bandit
from app.module4_adaptive_engine.workload_actions import WorkloadArm, default_workload_arms

__all__ = [
    "IntervalMetrics",
    "Module4ExperimentResult",
    "RewardBreakdown",
    "RewardWeights",
    "StopConditions",
    "UCB1Bandit",
    "WorkloadArm",
    "WorkloadConfig",
    "WorkloadRunResult",
    "aggregate_interval_metrics",
    "build_comparison",
    "calculate_reward",
    "default_workload_arms",
    "run_adaptive_workload",
    "run_fixed_vs_adaptive_experiment",
    "run_fixed_workload",
    "write_module4_outputs",
]


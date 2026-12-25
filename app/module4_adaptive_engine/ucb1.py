"""Reproducible UCB1 multi-armed bandit for adaptive workload selection.

Formula:
    UCB1(i) = mean_reward(i) + c * sqrt(ln(total_selections) / selections(i))

Every arm is explored once before the UCB1 formula is evaluated, so division
by zero and ``ln(0)`` are structurally impossible.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field


@dataclass
class ArmStats:
    arm_id: str
    selections: int = 0
    total_reward: float = 0.0

    @property
    def mean_reward(self) -> float:
        return self.total_reward / self.selections if self.selections > 0 else 0.0


@dataclass
class SelectionRecord:
    step: int
    arm_id: str
    reason: str
    selections_before: int
    total_selections_before: int
    mean_reward_before: float
    exploration_bonus: float | None
    ucb1_score: float | None
    actual_reward: float = 0.0
    mean_reward_after: float = 0.0
    selections_after: int = 0


class UCB1Bandit:
    """Deterministic UCB1 bandit over a fixed list of workload arm IDs."""

    def __init__(self, arm_ids: list[str], exploration_c: float = 1.414) -> None:
        if not arm_ids:
            raise ValueError("UCB1Bandit requires at least one arm.")
        if len(arm_ids) != len(set(arm_ids)):
            raise ValueError("Arm IDs must be unique.")
        if exploration_c < 0:
            raise ValueError("exploration_c cannot be negative.")
        self.arm_ids = list(arm_ids)
        self.exploration_c = exploration_c
        self.stats: dict[str, ArmStats] = {arm_id: ArmStats(arm_id=arm_id) for arm_id in self.arm_ids}
        self.total_selections = 0
        self.history: list[SelectionRecord] = field(default_factory=list)  # type: ignore[assignment]
        self.history = []

    def compute_score(self, arm_id: str) -> tuple[float | None, float | None]:
        """Return ``(ucb1_score, exploration_bonus)``, or ``(None, None)`` if never selected."""
        stat = self.stats[arm_id]
        if stat.selections == 0 or self.total_selections == 0:
            return None, None
        bonus = self.exploration_c * math.sqrt(math.log(self.total_selections) / stat.selections)
        return stat.mean_reward + bonus, bonus

    def select_arm(self) -> SelectionRecord:
        step = self.total_selections + 1

        # Phase 1: Explore every arm at least once (avoids division by zero / ln(0)).
        for arm_id in self.arm_ids:
            stat = self.stats[arm_id]
            if stat.selections == 0:
                return SelectionRecord(
                    step=step,
                    arm_id=arm_id,
                    reason="initial_exploration",
                    selections_before=0,
                    total_selections_before=self.total_selections,
                    mean_reward_before=0.0,
                    exploration_bonus=None,
                    ucb1_score=None,
                )

        # Phase 2: Select arm with the highest UCB1 score (deterministic tie-break by arm order).
        best_arm = self.arm_ids[0]
        best_score = -math.inf
        best_bonus = 0.0
        for arm_id in self.arm_ids:
            score, bonus = self.compute_score(arm_id)
            assert score is not None and bonus is not None
            if score > best_score:
                best_score = score
                best_bonus = bonus
                best_arm = arm_id

        stat = self.stats[best_arm]
        return SelectionRecord(
            step=step,
            arm_id=best_arm,
            reason="ucb1_max",
            selections_before=stat.selections,
            total_selections_before=self.total_selections,
            mean_reward_before=stat.mean_reward,
            exploration_bonus=best_bonus,
            ucb1_score=best_score,
        )

    def update(self, record: SelectionRecord, reward: float) -> SelectionRecord:
        if not math.isfinite(reward):
            raise ValueError(f"Reward must be finite, got {reward!r}.")
        stat = self.stats[record.arm_id]
        stat.selections += 1
        stat.total_reward += reward
        self.total_selections += 1

        record.actual_reward = reward
        record.selections_after = stat.selections
        record.mean_reward_after = stat.mean_reward
        self.history.append(record)
        return record

    def summary(self) -> list[dict[str, object]]:
        items: list[dict[str, object]] = []
        for arm_id in self.arm_ids:
            stat = self.stats[arm_id]
            score, bonus = self.compute_score(arm_id)
            items.append({
                "arm_id": arm_id,
                "selections": stat.selections,
                "mean_reward": round(stat.mean_reward, 6),
                "total_reward": round(stat.total_reward, 6),
                "latest_exploration_bonus": round(bonus, 6) if bonus is not None else None,
                "latest_ucb1_score": round(score, 6) if score is not None else None,
            })
        return items


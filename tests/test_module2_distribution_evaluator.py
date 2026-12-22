"""Tests for app.module2_synthetic_data.distribution_evaluator."""
from __future__ import annotations

import pandas as pd

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.distribution_evaluator import (
    check_reproducibility,
    compare_categorical,
    compare_dataframes,
    compare_numeric,
)
from app.module2_synthetic_data.synthetic_generator import generate_dataset


def test_ks_test_identical_distributions_has_high_p_value() -> None:
    a = pd.Series([1, 2, 3, 4, 5] * 20)
    b = pd.Series([1, 2, 3, 4, 5] * 20)
    result = compare_numeric(a, b, field="x")
    assert result.statistic == 0.0
    assert result.p_value == 1.0


def test_ks_test_detects_clearly_different_distributions() -> None:
    a = pd.Series(range(100))
    b = pd.Series(range(1000, 1100))
    result = compare_numeric(a, b, field="x")
    assert result.statistic == 1.0
    assert result.p_value < 0.01


def test_wasserstein_distance_is_zero_for_identical_series() -> None:
    a = pd.Series([1.0, 2.0, 3.0])
    result = compare_numeric(a, a, field="x", method="wasserstein")
    assert result.statistic == 0.0


def test_jensen_shannon_zero_for_identical_categorical_distributions() -> None:
    a = pd.Series(["x", "y", "x", "y", "z"])
    result = compare_categorical(a, a, field="cat")
    assert result.divergence == 0.0


def test_jensen_shannon_positive_for_different_categorical_distributions() -> None:
    a = pd.Series(["x"] * 100)
    b = pd.Series(["y"] * 100)
    result = compare_categorical(a, b, field="cat")
    assert result.divergence > 0.9


def test_compare_dataframes_runs_on_real_generated_data(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    a = generate_dataset(relational_model, GenerationConfig.from_profile_name("medium", seed=1, output_dir=tmp_path))
    b = generate_dataset(relational_model, GenerationConfig.from_profile_name("medium", seed=2, output_dir=tmp_path))
    report = compare_dataframes(a.get_dataframe("product"), b.get_dataframe("product"),
                                 numeric_fields=["price"], categorical_fields=["category"])
    assert report.compared_against == "synthetic_vs_synthetic"
    assert len(report.numeric) == 1
    assert len(report.categorical) == 1


def test_reproducibility_check_true_for_same_seed(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    def gen_tables(seed: int):  # type: ignore[no-untyped-def]
        config = GenerationConfig.from_profile_name("small", seed=seed, output_dir=tmp_path)
        ds = generate_dataset(relational_model, config)
        return {name: ds.get_dataframe(name) for name in ds.entity_names}

    assert check_reproducibility(gen_tables, seed=7) is True


def test_reproducibility_is_immune_to_wall_clock_drift_between_runs(relational_model, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Regression test for a real, intermittent bug: date-time fields were
    generated with Faker's ``end_date="now"``/``start_date="-2y"``, which
    re-reads the wall clock on every call. Two "same seed" runs separated by
    any real elapsed time could then sample a different date-time value near
    the drifted boundary, breaking reproducibility non-deterministically
    (observed as an intermittent pytest failure inside the full suite, not
    reproducible in quick standalone scripts where the two calls happen
    microseconds apart). Sleeping between the two generations here makes that
    timing sensitivity explicit instead of relying on incidental scheduling.
    """
    import time

    def gen_tables(seed: int):  # type: ignore[no-untyped-def]
        config = GenerationConfig.from_profile_name("small", seed=seed, output_dir=tmp_path)
        ds = generate_dataset(relational_model, config)
        return {name: ds.get_dataframe(name) for name in ds.entity_names}

    first = gen_tables(99)
    time.sleep(1.1)
    second = gen_tables(99)
    assert set(first) == set(second)
    assert all(first[name].equals(second[name]) for name in first)


def test_reproducibility_check_false_when_generator_is_not_deterministic() -> None:
    import random

    def flaky(seed: int):  # type: ignore[no-untyped-def]
        return {"t": pd.DataFrame({"x": [random.random()]})}

    assert check_reproducibility(flaky, seed=1) is False

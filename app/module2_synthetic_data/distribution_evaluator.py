"""Distribution-similarity and reproducibility checks.

Honesty note: this project has no independent real-world reference dataset
for the bundled e-commerce API (none was supplied, and Module 1 analyses API
*structure*, not production traffic logs). So "distribution similarity to a
reference dataset" is implemented and tested generically — it accepts any
reference ``pandas.Series``/DataFrame a user supplies (e.g. from production
logs once available to Module 5) — but the quality report in this project
demonstrates it the only honest way available right now: by comparing two
independently generated synthetic runs (same config, different seeds) for
consistency, which is explicitly labelled as such and never reported as a
comparison against real data.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.spatial.distance import jensenshannon
from scipy.stats import ks_2samp, wasserstein_distance


@dataclass
class NumericComparison:
    field: str
    method: str  # "kolmogorov_smirnov" | "wasserstein"
    statistic: float
    p_value: float | None = None


@dataclass
class CategoricalComparison:
    field: str
    method: str  # "jensen_shannon_divergence"
    divergence: float  # 0 = identical distributions, 1 = maximally different


@dataclass
class DistributionReport:
    numeric: list[NumericComparison]
    categorical: list[CategoricalComparison]
    compared_against: str  # "synthetic_vs_synthetic" | "synthetic_vs_reference"
    reproducible: bool | None = None


def compare_numeric(a: pd.Series, b: pd.Series, field: str, method: str = "kolmogorov_smirnov") -> NumericComparison:
    a_clean, b_clean = a.dropna().astype(float), b.dropna().astype(float)
    if method == "kolmogorov_smirnov":
        result = ks_2samp(a_clean, b_clean)
        return NumericComparison(field=field, method=method, statistic=float(result.statistic), p_value=float(result.pvalue))
    if method == "wasserstein":
        return NumericComparison(field=field, method=method, statistic=float(wasserstein_distance(a_clean, b_clean)))
    raise ValueError(f"Unknown numeric comparison method '{method}'.")


def compare_categorical(a: pd.Series, b: pd.Series, field: str) -> CategoricalComparison:
    categories = sorted(set(a.dropna()) | set(b.dropna()))
    if not categories:
        return CategoricalComparison(field=field, method="jensen_shannon_divergence", divergence=0.0)
    a_counts = a.value_counts(normalize=True).reindex(categories, fill_value=0.0)
    b_counts = b.value_counts(normalize=True).reindex(categories, fill_value=0.0)
    divergence = float(jensenshannon(a_counts.to_numpy(), b_counts.to_numpy(), base=2))
    divergence = 0.0 if np.isnan(divergence) else divergence
    return CategoricalComparison(field=field, method="jensen_shannon_divergence", divergence=divergence)


def compare_dataframes(a: pd.DataFrame, b: pd.DataFrame, numeric_fields: list[str], categorical_fields: list[str],
                        compared_against: str = "synthetic_vs_synthetic") -> DistributionReport:
    numeric = [compare_numeric(a[f], b[f], f) for f in numeric_fields if f in a.columns and f in b.columns]
    categorical = [compare_categorical(a[f], b[f], f) for f in categorical_fields if f in a.columns and f in b.columns]
    return DistributionReport(numeric=numeric, categorical=categorical, compared_against=compared_against)


def check_reproducibility(generate_fn, seed: int) -> bool:  # type: ignore[no-untyped-def]
    """Run ``generate_fn(seed)`` twice and confirm the two datasets are identical.

    ``generate_fn`` must be a zero-argument-apart-from-seed callable returning
    a ``dict[str, pandas.DataFrame]`` (e.g. ``GeneratedDataset.summary`` keys).
    """
    first = generate_fn(seed)
    second = generate_fn(seed)
    if set(first) != set(second):
        return False
    return all(first[name].equals(second[name]) for name in first)

#!/usr/bin/env python3
"""Real, executed distribution-similarity + reproducibility check (Section 8/9 of the brief).

Honesty note: no independent real-world reference dataset exists for this
project (see docs/module2_documentation.md §6), so the distribution-similarity
methods (KS test, Jensen-Shannon divergence, Wasserstein distance) are
demonstrated the only honest way available: by comparing two *independently
generated synthetic runs* (same config, different seeds) for consistency, and
separately confirming the same seed reproduces an identical dataset. Nothing
here is compared against real production data, and the printed numbers are
never described as such.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.module2_synthetic_data import build_model
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.distribution_evaluator import check_reproducibility, compare_dataframes
from app.module2_synthetic_data.synthetic_generator import generate_dataset

REPO_ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    model = build_model(REPO_ROOT / "output" / "ecommerce_api.json")

    run_a = generate_dataset(model, GenerationConfig.from_profile_name("medium", seed=1))
    run_b = generate_dataset(model, GenerationConfig.from_profile_name("medium", seed=2))

    print("=== Synthetic-vs-synthetic distribution comparison (runs with different seeds) ===")
    print("(No real-world reference dataset was available for this project; see docs for why.)\n")

    product_report = compare_dataframes(
        run_a.get_dataframe("product"), run_b.get_dataframe("product"),
        numeric_fields=["price", "stock"], categorical_fields=["category"],
    )
    for n in product_report.numeric:
        print(f"product.{n.field:10} KS statistic={n.statistic:.4f}  p-value={n.p_value:.4f}")
    for c in product_report.categorical:
        print(f"product.{c.field:10} Jensen-Shannon divergence={c.divergence:.4f}")

    order_report = compare_dataframes(
        run_a.get_dataframe("order"), run_b.get_dataframe("order"),
        numeric_fields=["total"], categorical_fields=["status"],
    )
    for n in order_report.numeric:
        print(f"order.{n.field:12} KS statistic={n.statistic:.4f}  p-value={n.p_value:.4f}")
    for c in order_report.categorical:
        print(f"order.{c.field:12} Jensen-Shannon divergence={c.divergence:.4f}")

    print("\n=== Reproducibility check (same seed, run twice) ===")

    def generate_tables(seed: int) -> dict:  # type: ignore[type-arg]
        config = GenerationConfig.from_profile_name("medium", seed=seed)
        dataset = generate_dataset(model, config)
        return {name: dataset.get_dataframe(name) for name in dataset.entity_names}

    reproducible = check_reproducibility(generate_tables, seed=777)
    print(f"Identical output across two runs with seed=777: {reproducible}")

    out = {
        "distribution_comparison": {
            "compared_against": "synthetic_vs_synthetic (no real-world reference dataset was available)",
            "product": {
                "numeric": [{"field": n.field, "method": n.method, "statistic": n.statistic, "p_value": n.p_value} for n in product_report.numeric],
                "categorical": [{"field": c.field, "divergence": c.divergence} for c in product_report.categorical],
            },
            "order": {
                "numeric": [{"field": n.field, "method": n.method, "statistic": n.statistic, "p_value": n.p_value} for n in order_report.numeric],
                "categorical": [{"field": c.field, "divergence": c.divergence} for c in order_report.categorical],
            },
        },
        "reproducibility": {"seed": 777, "identical_across_two_runs": reproducible},
    }
    out_path = REPO_ROOT / "output_module2" / "distribution_and_reproducibility_report.json"
    out_path.parent.mkdir(exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2))
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()

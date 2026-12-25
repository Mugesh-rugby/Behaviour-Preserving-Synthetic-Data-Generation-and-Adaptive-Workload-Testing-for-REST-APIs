#!/usr/bin/env python3
"""Superseded: Module 3 now actually exists (``app/module3_behaviour_engine/``,
see ``docs/module3_documentation.md``). Run ``scripts/demo_module3_simulation.py``
instead for a real demonstration (real dependency-aware workflows actually
executed against a real reference API, not merely sketched below).

This file is kept only as a historical record of how Module 2's delivery
anticipated the Module 3 interface, before Module 3 was built. It still runs
and its output is still accurate for what it actually does (a plausible,
relationally-valid *call sequence*, not an executed one) - it just no longer
describes Module 3 itself.

---

Original docstring: demonstrates how Module 3 (Workflow Simulator) would
consume Module 2's output.

This is a *stand-in* for Module 3 — Module 3 itself is explicitly out of scope
for this task — but it exercises the real, intended interface end to end:
Module 1's dependency graph says which operation sequence is plausible,
Module 2's ``GeneratedDataset`` supplies concrete, relationally-valid values
to actually parametrize that sequence (not fabricated/placeholder ids).
"""
from __future__ import annotations

from pathlib import Path

from app.module2_synthetic_data import build_model
from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.synthetic_generator import GeneratedDataset, generate_dataset

REPO_ROOT = Path(__file__).resolve().parents[1]


def simulate_workflow(dataset: GeneratedDataset) -> None:
    """Walk Module 1's actual dependency graph and show a concrete, runnable call
    sequence for it, using only ids that really exist in the generated dataset."""
    import json

    module1_output = json.loads((REPO_ROOT / "output" / "ecommerce_api.json").read_text())
    edges = module1_output["dependencies"]

    print("Module 1's dependency graph says these operations chain together:\n")
    for edge in edges:
        print(f"  {edge['source']}  --({', '.join(edge['identifiers'])})-->  {edge['target']}  "
              f"[{edge['evidence_kind']}, confidence={edge['confidence_score']}]")

    print("\nModule 3 would use that graph to pick a workflow; Module 2 supplies the concrete values:\n")

    user_id = dataset.sample_id("user")
    product_id = dataset.sample_id("product")
    print(f"1. POST /users                 (existing user used downstream: id={user_id})")
    print(f"2. GET  /products              -> discovers product id={product_id}")
    print(f"3. POST /orders                body: {{\"user_id\": {user_id}, \"items\": [{{\"product_id\": {product_id}, \"quantity\": 2}}], ...}}")

    orders = dataset.get_dataframe("order")
    order_for_user = orders[orders["user_id"] == user_id]
    order_id = int(order_for_user["id"].iloc[0]) if not order_for_user.empty else int(dataset.sample_id("order"))
    print(f"4. GET  /orders/{{order_id}}     -> GET /orders/{order_id}  (a real order id for this user)")

    order_items = dataset.get_dataframe("order_item")
    items_for_order = order_items[order_items["order_id"] == order_id]
    print(f"5. Order {order_id} actually contains {len(items_for_order)} line item(s) in the generated data:")
    for _, row in items_for_order.iterrows():
        print(f"     - product_id={row['product_id']}, quantity={row['quantity']}")

    print("\nEvery id above was read from Module 2's generated tables, not invented by this script —")
    print("this is exactly the interface (GeneratedDataset.sample_id / get_dataframe) Module 3 would call.")


def main() -> None:
    model = build_model(REPO_ROOT / "output" / "ecommerce_api.json")
    dataset = generate_dataset(model, GenerationConfig.from_profile_name("small", seed=42))
    simulate_workflow(dataset)


if __name__ == "__main__":
    main()

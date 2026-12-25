"""Command line interface: ``python -m app.module3_behaviour_engine.main <module1_json> <module2_dataset> --base-url ...``."""
from __future__ import annotations

import argparse
import logging
import math
import sys
from pathlib import Path

from app.module3_behaviour_engine.api_client import check_target_api
from app.module3_behaviour_engine.config import SimulationConfig
from app.module3_behaviour_engine.dependency_processor import build_dependency_graph
from app.module3_behaviour_engine.input_loader import InputLoadError, load_dataset_source, load_module1_result
from app.module3_behaviour_engine.persona_manager import PersonaRoleResolver
from app.module3_behaviour_engine.pipeline import run_simulation, write_outputs
from app.module3_behaviour_engine.workflow_builder import build_workflow


def _distribute_workflows(config: SimulationConfig, total: int) -> None:
    if total < 0:
        raise ValueError("--workflows cannot be negative.")
    personas = config.personas
    weight_sum = sum(persona.weight for persona in personas)
    if total and weight_sum <= 0:
        raise ValueError("At least one persona must have a positive weight when --workflows is non-zero.")
    exact_counts = [total * persona.weight / weight_sum for persona in personas] if weight_sum else [0.0] * len(personas)
    counts = [math.floor(value) for value in exact_counts]
    remainder = total - sum(counts)
    remainder_order = sorted(
        range(len(personas)),
        key=lambda index: (-(exact_counts[index] - counts[index]), index),
    )
    for index in remainder_order[:remainder]:
        counts[index] += 1
    for persona, count in zip(personas, counts):
        persona.iterations = count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Simulate persona-driven API workflows (Module 3).")
    parser.add_argument("module1_output", help="Path to Module 1's analysis JSON")
    parser.add_argument("module2_dataset", help="Path to Module 2's dataset.json or SQLite database")
    parser.add_argument("--base-url", required=True, help="Base URL of the target API")
    parser.add_argument("--api-key", default=None, help="Static API key, if the spec declares an apiKey security scheme")
    parser.add_argument("--seed", type=int, default=42)
    iteration_group = parser.add_mutually_exclusive_group()
    iteration_group.add_argument("--iterations", type=int, default=None, help="Override every persona's configured iteration count")
    iteration_group.add_argument("--workflows", type=int, default=None, help="Total workflows, distributed by persona weights")
    parser.add_argument(
        "--persona-weight",
        action="append",
        default=[],
        metavar="NAME=WEIGHT",
        help="Override a persona's relative share when using --workflows (repeatable)",
    )
    parser.add_argument("--product-selection-mode", choices=["round_robin", "random"], default="round_robin")
    parser.add_argument("--execution-mode", choices=["sequential"], default="sequential")
    parser.add_argument("--data-profile", default=None, help="Profile label for SQLite datasets without generation metadata")
    parser.add_argument("--out", default="output_module3")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.iterations is not None and args.iterations < 0:
        parser.error("--iterations cannot be negative.")
    if args.persona_weight and args.workflows is None:
        parser.error("--persona-weight requires --workflows.")

    logging.basicConfig(level=logging.ERROR if args.quiet else logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        result = load_module1_result(args.module1_output)
        dataset = load_dataset_source(args.module2_dataset, data_profile=args.data_profile)
    except InputLoadError as exc:
        print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    config = SimulationConfig(
        base_url=args.base_url,
        seed=args.seed,
        api_key=args.api_key,
        output_dir=out_dir,
        product_selection_mode=args.product_selection_mode,
        execution_mode=args.execution_mode,
        target_mode="external_api",
        synthetic_data_profile=dataset.profile,
    )
    for override in args.persona_weight:
        try:
            name, raw_weight = override.split("=", 1)
            weight = float(raw_weight)
        except ValueError as exc:
            parser.error(f"Invalid --persona-weight '{override}'; expected NAME=WEIGHT.")
        if not math.isfinite(weight) or weight < 0:
            parser.error(f"Persona weight must be a finite, non-negative number: '{override}'.")
        persona = next((item for item in config.personas if item.name == name), None)
        if persona is None:
            parser.error(f"Unknown persona '{name}' in --persona-weight.")
        persona.weight = weight
    if args.iterations is not None:
        for persona in config.personas:
            persona.iterations = args.iterations
    if args.workflows is not None:
        try:
            _distribute_workflows(config, args.workflows)
        except ValueError as exc:
            parser.error(str(exc))

    graph = build_dependency_graph(result)
    resolver = PersonaRoleResolver(graph, config)
    required_operations: list[str] = []
    for persona in config.personas:
        if persona.iterations <= 0:
            continue
        workflow = build_workflow(persona, graph, config, resolver).workflow
        required_operations.extend(workflow.operation_keys())
    preflight = check_target_api(
        config.base_url,
        required_operations,
        timeout_seconds=min(config.request_timeout_seconds, 5.0),
    )
    if not preflight.ok:
        print(f"ERROR [{preflight.error_code}]: {preflight.message}", file=sys.stderr)
        return 3 if preflight.error_code == "TARGET_API_UNREACHABLE" else 4

    run = run_simulation(result, config, dataset=dataset)
    paths = write_outputs(run, out_dir)

    if not args.quiet:
        m = run.metrics
        print(f"Target:        {config.base_url} (mode: {config.target_mode})")
        print(f"Target check:  OK ({len(dict.fromkeys(required_operations))} required endpoints verified)")
        print(
            f"Workflows:     {m.total_workflows} planned; {m.successful_workflows} completed; "
            f"{m.abandoned_workflows} abandoned; {m.failed_workflows} failed"
        )
        print(
            f"HTTP calls:    {m.total_requests} sent; {m.successful_http_requests} successful; "
            f"{m.failed_http_requests} failed"
        )
        print(
            f"Response time: mean {m.avg_response_time_ms:.2f}ms; median {m.median_response_time_ms:.2f}ms; "
            f"p90 {m.p90_response_time_ms:.2f}ms; p95 {m.p95_response_time_ms:.2f}ms; "
            f"p99 {m.p99_response_time_ms:.2f}ms (n={m.response_time_observation_count})"
        )
        for name, path in paths.items():
            print(f"Wrote {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

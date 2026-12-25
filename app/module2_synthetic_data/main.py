"""Command line interface: ``python -m app.module2_synthetic_data.main <module1_json> [options]``."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.module2_synthetic_data import build_model
from app.module2_synthetic_data.config import PROFILES, GenerationConfig
from app.module2_synthetic_data.database_manager import create_schema, write_tables
from app.module2_synthetic_data.export_manager import export_csv, export_json, export_quality_report
from app.module2_synthetic_data.input_loader import InputLoadError
from app.module2_synthetic_data.integrity_validator import validate_dataset
from app.module2_synthetic_data.synthetic_generator import generate_dataset


def _parse_counts(pairs: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pair in pairs:
        if "=" not in pair:
            raise argparse.ArgumentTypeError(f"--count expects 'entity=N', got '{pair}'")
        name, _, value = pair.partition("=")
        counts[name.strip()] = int(value)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate relationally-consistent synthetic data from Module 1's output (Module 2).")
    parser.add_argument("module1_output", help="Path to Module 1's analysis JSON")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="medium")
    parser.add_argument("--count", action="append", default=[], metavar="entity=N",
                         help="Override the row count for one entity; repeatable")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", default="output_module2")
    parser.add_argument("--db-url", default=None, help="SQLAlchemy URL to also write to a database (e.g. postgresql://...)")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.ERROR if args.quiet else logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    try:
        model = build_model(args.module1_output)
    except InputLoadError as exc:
        print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    config = GenerationConfig.from_profile_name(
        args.profile, entity_counts=_parse_counts(args.count), seed=args.seed, output_dir=out_dir,
        db_url=args.db_url or f"sqlite:///{out_dir}/module2.db",
    )
    dataset = generate_dataset(model, config)
    report = validate_dataset(dataset, model)

    csv_paths = export_csv(dataset, out_dir)
    json_path = export_json(dataset, model, out_dir / "dataset.json")
    report_path = export_quality_report(report, out_dir / "quality_report.md")

    if args.db_url or True:  # always write to the (default sqlite) database unless disabled
        engine, metadata = create_schema(config.db_url, model)
        write_tables(engine, metadata, model, {name: dataset.get_dataframe(name) for name in dataset.entity_names})

    if not args.quiet:
        print(f"API:          {model.source_api_title}")
        print(f"Entities:     {', '.join(model.entities)}")
        print(f"Rows:         {dataset.summary()}")
        print(f"Quality:      schema={report.overall_schema_compliance_rate:.2%} "
              f"pk_unique={report.overall_primary_key_uniqueness_rate:.2%} "
              f"referential_integrity={report.overall_referential_integrity_rate:.2%} "
              f"required_complete={report.overall_required_field_completeness:.2%}")
        print(f"Wrote CSVs:   {', '.join(str(p) for p in csv_paths.values())}")
        print(f"Wrote JSON:   {json_path}")
        print(f"Wrote report: {report_path}")
        print(f"Database:     {config.db_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

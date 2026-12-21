"""Command line interface: ``python -m app.module1_spec_analyser <spec> [--out output]``.

The CLI runs on the user's own machine, so it may read any local path
(the directory jail applies only to the HTTP API).
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.core.config import get_settings

from .exporter import write_outputs
from .loader import SpecLoadError, load_from_path, load_from_url
from .pipeline import analyse_loaded


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyse an OpenAPI 3.x specification (Module 1).")
    parser.add_argument("source", help="Path or http(s) URL of an OpenAPI .json/.yaml/.yml document")
    parser.add_argument("--out", default=None, help="Output directory (default: ./output)")
    parser.add_argument("--lenient", action="store_true", help="Continue analysis despite non-blocking validation errors")
    parser.add_argument("--no-graphml", action="store_true", help="Do not write the GraphML file")
    parser.add_argument("--quiet", action="store_true", help="Only print errors")
    args = parser.parse_args(argv)

    settings = get_settings()
    logging.basicConfig(level=logging.ERROR if args.quiet else getattr(logging, settings.log_level, logging.INFO),
                        format="%(levelname)s %(name)s: %(message)s")
    try:
        if args.source.lower().startswith(("http://", "https://")):
            loaded = load_from_url(args.source, settings)
        else:
            loaded = load_from_path(args.source, settings, allowed_dirs=None)
    except SpecLoadError as exc:
        print(f"ERROR [{exc.code}]: {exc.message}", file=sys.stderr)
        return 2

    result = analyse_loaded(loaded, settings, continue_on_error=args.lenient)
    out_dir = Path(args.out) if args.out else settings.output_dir
    written = write_outputs(result, out_dir, stem=Path(loaded.source_name or "analysis").stem, graphml=not args.no_graphml)

    s = result.summary
    if not args.quiet:
        print(f"API:          {s.api_title} ({s.api_version}), OpenAPI {s.openapi_version}")
        print(f"Validation:   {s.validation_status.value} ({s.error_count} errors, {s.warning_count} warnings)")
        print(f"Endpoints:    {s.endpoint_count} {s.http_method_distribution}")
        print(f"Schemas:      {s.component_schema_count} components, {s.schema_catalogue_count} catalogue entries")
        print(f"Dependencies: {s.dependency_count}")
        for error in result.validation.errors:
            print(f"  ERROR   [{error.code}] {error.message} ({error.location})")
        for path in written.values():
            print(f"Wrote {path}")
    return 0 if result.validation.is_valid else 1


if __name__ == "__main__":
    raise SystemExit(main())

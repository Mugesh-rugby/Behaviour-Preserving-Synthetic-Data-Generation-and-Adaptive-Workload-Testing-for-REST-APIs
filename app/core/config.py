"""Central configuration for Module 1.

All settings have safe defaults and can be overridden through environment
variables (see ``.env.example``). The ``Settings`` object is immutable so it can
be shared safely between threads and requests.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _env_paths(name: str, default: tuple[Path, ...]) -> tuple[Path, ...]:
    raw = os.environ.get(name)
    if not raw:
        return default
    return tuple(Path(p).expanduser().resolve() for p in raw.split(os.pathsep) if p.strip())


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings."""

    app_name: str = "API Testing Framework - Module 1: OpenAPI Specification Analyser"
    app_version: str = "1.0.0"
    contract_name: str = "module1.api_model"
    contract_version: str = "1.0.0"
    log_level: str = "INFO"

    # --- input limits -----------------------------------------------------
    max_spec_size_bytes: int = 5 * 1024 * 1024
    max_spec_nodes: int = 500_000  # guards against YAML alias ("billion laughs") expansion
    supported_openapi_versions: tuple[str, ...] = ("3.0", "3.1")

    # --- remote URL fetching ---------------------------------------------
    allow_url_fetch: bool = True
    allow_private_urls: bool = False  # keep False outside of local experiments
    url_allowed_hosts: tuple[str, ...] = ()  # empty = any public host
    url_fetch_timeout_seconds: float = 10.0
    url_max_redirects: int = 3

    # --- local file access (API only; the CLI may read any path) ----------
    allow_local_paths: bool = True
    allowed_spec_dirs: tuple[Path, ...] = (PROJECT_ROOT / "sample_specs",)

    # --- analysis ---------------------------------------------------------
    schema_max_depth: int = 12
    min_dependency_confidence: float = 0.3
    max_cycles_reported: int = 50

    # --- temporary in-memory storage ---------------------------------------
    result_ttl_seconds: int = 3600
    max_stored_results: int = 100
    max_stored_uploads: int = 50
    output_dir: Path = PROJECT_ROOT / "output"

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        return cls(
            log_level=os.environ.get("LOG_LEVEL", defaults.log_level).upper(),
            max_spec_size_bytes=_env_int("MAX_SPEC_SIZE_BYTES", defaults.max_spec_size_bytes),
            max_spec_nodes=_env_int("MAX_SPEC_NODES", defaults.max_spec_nodes),
            allow_url_fetch=_env_bool("ALLOW_URL_FETCH", defaults.allow_url_fetch),
            allow_private_urls=_env_bool("ALLOW_PRIVATE_URLS", defaults.allow_private_urls),
            url_allowed_hosts=_env_list("URL_ALLOWED_HOSTS"),
            url_fetch_timeout_seconds=_env_float(
                "URL_FETCH_TIMEOUT_SECONDS", defaults.url_fetch_timeout_seconds
            ),
            url_max_redirects=_env_int("URL_MAX_REDIRECTS", defaults.url_max_redirects),
            allow_local_paths=_env_bool("ALLOW_LOCAL_PATHS", defaults.allow_local_paths),
            allowed_spec_dirs=_env_paths("SPEC_ALLOWED_DIRS", defaults.allowed_spec_dirs),
            schema_max_depth=_env_int("SCHEMA_MAX_DEPTH", defaults.schema_max_depth),
            min_dependency_confidence=_env_float(
                "MIN_DEPENDENCY_CONFIDENCE", defaults.min_dependency_confidence
            ),
            max_cycles_reported=_env_int("MAX_CYCLES_REPORTED", defaults.max_cycles_reported),
            result_ttl_seconds=_env_int("RESULT_TTL_SECONDS", defaults.result_ttl_seconds),
            max_stored_results=_env_int("MAX_STORED_RESULTS", defaults.max_stored_results),
            max_stored_uploads=_env_int("MAX_STORED_UPLOADS", defaults.max_stored_uploads),
            output_dir=Path(os.environ.get("OUTPUT_DIR", str(defaults.output_dir))).resolve(),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings.from_env()

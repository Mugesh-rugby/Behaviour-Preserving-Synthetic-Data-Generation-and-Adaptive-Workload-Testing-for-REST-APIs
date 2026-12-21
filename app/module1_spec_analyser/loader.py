"""Safe loading of OpenAPI documents (JSON or YAML) from bytes, files and URLs.

Security notes
--------------
* Local files are only readable inside configured ``allowed_spec_dirs`` (the CLI
  may bypass this by passing ``allowed_dirs=None``).
* URLs must be http/https, may not embed credentials, and by default may not
  point to private, loopback, link-local or otherwise reserved addresses
  (SSRF protection). Redirects are followed manually and re-validated.
* Size, time and structural-complexity limits protect against oversized files
  and YAML alias expansion ("billion laughs").
* YAML is parsed with a safe loader only; implicit timestamp conversion is
  disabled so dates stay strings and the output remains JSON-serialisable.

Known residual risk: the hostname is resolved for validation and again by the
HTTP client (DNS rebinding window). Use ``URL_ALLOWED_HOSTS`` in hardened setups.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import urljoin, urlparse

import httpx
import yaml

from app.core.config import Settings

logger = logging.getLogger(__name__)

JSON_EXTENSIONS = {".json"}
YAML_EXTENSIONS = {".yaml", ".yml"}

Resolver = Callable[[str], Iterable[str]]


class SpecLoadError(Exception):
    """Raised when a specification cannot be loaded. Carries a stable error code."""

    def __init__(self, code: str, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class LoadedSpec:
    spec: dict
    source_type: str  # upload | path | url | inline
    source_name: str | None
    format: str  # json | yaml
    size_bytes: int


# ---------------------------------------------------------------------------
# YAML loader without implicit date/time conversion
# ---------------------------------------------------------------------------
class _SpecYamlLoader(yaml.SafeLoader):
    """SafeLoader that keeps timestamps as plain strings."""


_SpecYamlLoader.yaml_implicit_resolvers = {
    first_char: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first_char, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SpecLoadError("INVALID_ENCODING", f"File is not valid UTF-8 text: {exc.reason}.") from exc


def _count_nodes_bounded(root: object, limit: int) -> None:
    """Fail if the parsed document has more than ``limit`` nodes (alias expansion guard)."""
    stack = [root]
    count = 0
    while stack:
        node = stack.pop()
        count += 1
        if count > limit:
            raise SpecLoadError(
                "SPEC_TOO_COMPLEX",
                f"Specification expands to more than {limit} nodes (possible YAML alias abuse).",
                status_code=413,
            )
        if isinstance(node, dict):
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)


def parse_document(raw: bytes, fmt: str, settings: Settings) -> dict:
    """Parse ``raw`` as JSON or YAML and ensure it is a non-empty mapping."""
    if not raw or not raw.strip():
        raise SpecLoadError("EMPTY_FILE", "The specification is empty.")
    text = _decode(raw)
    if not text.strip():
        raise SpecLoadError("EMPTY_FILE", "The specification is empty.")

    try:
        if fmt == "json":
            data = json.loads(text)
        else:
            data = yaml.load(text, Loader=_SpecYamlLoader)  # noqa: S506 - safe loader subclass
    except json.JSONDecodeError as exc:
        raise SpecLoadError(
            "INVALID_JSON", f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}."
        ) from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        problem = getattr(exc, "problem", None) or "syntax error"
        raise SpecLoadError("INVALID_YAML", f"Invalid YAML{where}: {problem}.") from exc
    except RecursionError as exc:
        raise SpecLoadError("SPEC_TOO_COMPLEX", "Specification is nested too deeply.", 413) from exc

    if data is None:
        raise SpecLoadError("EMPTY_FILE", "The specification contains no data.")
    if not isinstance(data, dict):
        raise SpecLoadError(
            "NOT_AN_OBJECT",
            f"The top level of an OpenAPI document must be an object, found {type(data).__name__}.",
        )
    _count_nodes_bounded(data, settings.max_spec_nodes)
    return data


def _format_from_name(name: str | None) -> str | None:
    suffix = Path(name).suffix.lower() if name else ""
    if suffix in JSON_EXTENSIONS:
        return "json"
    if suffix in YAML_EXTENSIONS:
        return "yaml"
    return None


def _sniff_format(raw: bytes) -> str:
    stripped = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
    return "json" if stripped[:1] in (b"{", b"[") else "yaml"


def load_from_bytes(
    raw: bytes,
    filename: str | None,
    settings: Settings,
    *,
    source_type: str = "upload",
    fmt: str | None = None,
) -> LoadedSpec:
    """Load a specification from raw bytes. ``filename`` must have a supported extension."""
    if fmt is None:
        fmt = _format_from_name(filename)
        if fmt is None:
            raise SpecLoadError(
                "UNSUPPORTED_EXTENSION",
                "Only .json, .yaml and .yml files are supported "
                f"(received '{Path(filename).suffix if filename else ''}').",
                status_code=415,
            )
    if len(raw) > settings.max_spec_size_bytes:
        raise SpecLoadError(
            "FILE_TOO_LARGE",
            f"Specification is larger than the limit of {settings.max_spec_size_bytes} bytes.",
            status_code=413,
        )
    spec = parse_document(raw, fmt, settings)
    return LoadedSpec(spec=spec, source_type=source_type, source_name=filename, format=fmt, size_bytes=len(raw))


# ---------------------------------------------------------------------------
# Local files
# ---------------------------------------------------------------------------
def load_from_path(
    path: str | Path,
    settings: Settings,
    *,
    allowed_dirs: Iterable[Path] | None = None,
) -> LoadedSpec:
    """Load a specification from disk.

    ``allowed_dirs`` restricts access: the resolved path (symlinks followed)
    must be inside one of the directories. Pass ``None`` to disable the check
    (only appropriate for the local CLI).
    """
    try:
        candidate = Path(path).expanduser()
    except (OSError, RuntimeError, ValueError) as exc:
        raise SpecLoadError("INVALID_PATH", "The file path is not valid.") from exc

    if allowed_dirs is not None:
        allowed = [Path(d).resolve() for d in allowed_dirs]
        if candidate.is_absolute():
            try:
                resolved = candidate.resolve(strict=False)
            except (OSError, RuntimeError, ValueError) as exc:
                raise SpecLoadError("INVALID_PATH", "The file path is not valid.") from exc
        else:
            # A relative path is interpreted against the allowed directories themselves
            # (first match that exists, else the first allowed directory), never against
            # the server's current working directory.
            resolved = next((d / candidate for d in allowed if (d / candidate).is_file()), allowed[0] / candidate)
            try:
                resolved = resolved.resolve(strict=False)
            except (OSError, RuntimeError, ValueError) as exc:
                raise SpecLoadError("INVALID_PATH", "The file path is not valid.") from exc
        if not any(resolved == d or d in resolved.parents for d in allowed):
            logger.warning("Rejected local path outside allowed directories: %s", resolved)
            raise SpecLoadError(
                "PATH_NOT_ALLOWED",
                "The file is outside the directories permitted for specification files.",
                status_code=403,
            )
    else:
        try:
            resolved = candidate.resolve(strict=False)
        except (OSError, RuntimeError, ValueError) as exc:
            raise SpecLoadError("INVALID_PATH", "The file path is not valid.") from exc

    fmt = _format_from_name(resolved.name)
    if fmt is None:
        raise SpecLoadError(
            "UNSUPPORTED_EXTENSION",
            "Only .json, .yaml and .yml files are supported.",
            status_code=415,
        )
    if not resolved.is_file():
        raise SpecLoadError("FILE_NOT_FOUND", "The specified file does not exist.", status_code=404)

    try:
        size = resolved.stat().st_size
        if size > settings.max_spec_size_bytes:
            raise SpecLoadError(
                "FILE_TOO_LARGE",
                f"Specification is larger than the limit of {settings.max_spec_size_bytes} bytes.",
                status_code=413,
            )
        with resolved.open("rb") as handle:
            raw = handle.read(settings.max_spec_size_bytes + 1)
    except OSError as exc:
        raise SpecLoadError("FILE_READ_ERROR", f"The file could not be read: {exc.strerror}.") from exc

    return load_from_bytes(raw, resolved.name, settings, source_type="path", fmt=fmt)


# ---------------------------------------------------------------------------
# Remote URLs
# ---------------------------------------------------------------------------
def _default_resolver(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SpecLoadError("URL_UNRESOLVABLE", f"The host '{host}' could not be resolved.", 502) from exc
    return sorted({info[4][0] for info in infos})


def _is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_url(url: str, settings: Settings, resolver: Resolver | None = None) -> str:
    """Validate an URL against the fetch policy. Returns the normalised URL."""
    if not settings.allow_url_fetch:
        raise SpecLoadError("URL_FETCH_DISABLED", "Fetching specifications from URLs is disabled.", 403)
    try:
        parsed = urlparse(url.strip())
        hostname = parsed.hostname
        _ = parsed.port  # raises ValueError for invalid ports
    except ValueError as exc:
        raise SpecLoadError("INVALID_URL", "The URL is not valid.") from exc

    if parsed.scheme not in {"http", "https"}:
        raise SpecLoadError("INVALID_URL", "Only http and https URLs are supported.")
    if not hostname:
        raise SpecLoadError("INVALID_URL", "The URL has no host.")
    if parsed.username or parsed.password:
        raise SpecLoadError("INVALID_URL", "URLs containing credentials are not allowed.")

    if settings.url_allowed_hosts and hostname.lower() not in {h.lower() for h in settings.url_allowed_hosts}:
        raise SpecLoadError("URL_HOST_NOT_ALLOWED", "The host is not in the allowed host list.", 403)

    if not settings.allow_private_urls:
        addresses = (resolver or _default_resolver)(hostname)
        addresses = list(addresses)
        if not addresses:
            raise SpecLoadError("URL_UNRESOLVABLE", f"The host '{hostname}' could not be resolved.", 502)
        for address in addresses:
            if not _is_public_ip(address):
                logger.warning("Blocked URL resolving to non-public address: %s", hostname)
                raise SpecLoadError(
                    "URL_NOT_ALLOWED",
                    "The URL points to a private or reserved network address.",
                    status_code=403,
                )
    return parsed.geturl()


def load_from_url(
    url: str,
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    resolver: Resolver | None = None,
) -> LoadedSpec:
    """Download and parse a specification from a public URL (see module docstring)."""
    current = validate_url(url, settings, resolver)
    deadline = time.monotonic() + settings.url_fetch_timeout_seconds
    timeout = httpx.Timeout(settings.url_fetch_timeout_seconds)

    try:
        with httpx.Client(transport=transport, timeout=timeout, follow_redirects=False) as client:
            for _hop in range(settings.url_max_redirects + 1):
                with client.stream("GET", current, headers={"Accept": "application/json, application/yaml, text/yaml, */*"}) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise SpecLoadError("URL_FETCH_FAILED", "Redirect without Location header.", 502)
                        current = validate_url(urljoin(current, location), settings, resolver)
                        continue
                    if response.status_code != 200:
                        raise SpecLoadError(
                            "URL_HTTP_ERROR",
                            f"The server answered with HTTP status {response.status_code}.",
                            status_code=502,
                        )
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > settings.max_spec_size_bytes:
                        raise SpecLoadError(
                            "FILE_TOO_LARGE",
                            f"Specification is larger than the limit of {settings.max_spec_size_bytes} bytes.",
                            status_code=413,
                        )
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > settings.max_spec_size_bytes:
                            raise SpecLoadError(
                                "FILE_TOO_LARGE",
                                f"Specification is larger than the limit of {settings.max_spec_size_bytes} bytes.",
                                status_code=413,
                            )
                        if time.monotonic() > deadline:
                            raise SpecLoadError("URL_TIMEOUT", "Downloading the specification took too long.", 504)
                    content_type = response.headers.get("content-type", "").lower()
                    break
            else:
                raise SpecLoadError("URL_TOO_MANY_REDIRECTS", "Too many redirects.", 502)
    except httpx.TimeoutException as exc:
        raise SpecLoadError("URL_TIMEOUT", "The request timed out.", 504) from exc
    except httpx.RequestError as exc:
        raise SpecLoadError("URL_FETCH_FAILED", f"The URL could not be fetched ({type(exc).__name__}).", 502) from exc

    name = urlparse(current).path.rsplit("/", 1)[-1] or current
    fmt = _format_from_name(urlparse(current).path)
    if fmt is None:
        if "json" in content_type:
            fmt = "json"
        elif "yaml" in content_type or "yml" in content_type:
            fmt = "yaml"
        else:
            fmt = _sniff_format(bytes(body))
    return load_from_bytes(bytes(body), name, settings, source_type="url", fmt=fmt)

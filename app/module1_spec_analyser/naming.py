"""Naming heuristics used by the dependency analyser.

These helpers turn field names and URL paths into *entity names*
(``user_id`` -> ``user``, ``/orders/{order_id}`` -> ``order``). They are pure
functions so that they can be unit-tested and evaluated independently.

Important: generic identifier names such as ``id`` carry **no** entity
information on their own. They are reported as generic and are only
interpreted with additional context (for example the surrounding URL path).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

ID_TOKENS = {"id", "ids", "uuid", "guid"}

# Path segments that are not resources (API versioning / containers).
_VERSION_RE = re.compile(r"^v\d+(\.\d+)*$", re.IGNORECASE)
_CONTAINER_SEGMENTS = {"api", "rest", "public", "internal"}

# Last path segments that denote an *action on* a resource, not a resource.
ACTION_VERBS = {
    "login", "logout", "signin", "signout", "token", "authenticate", "refresh",
    "cancel", "checkout", "pay", "confirm", "approve", "reject", "submit",
    "activate", "deactivate", "verify", "reset", "search", "export", "import",
    "archive", "restore", "publish", "unpublish", "send", "retry", "complete",
    "close", "reopen",
}
AUTH_VERBS = {"login", "signin", "token", "authenticate", "refresh"}


def tokenize(name: str) -> list[str]:
    """Split ``userID``, ``user_id``, ``user-id`` or ``UserId`` into lowercase tokens."""
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", name)
    return [token.lower() for token in re.split(r"[^A-Za-z0-9]+", name) if token]


def singularize(word: str) -> str:
    """Very small English singulariser (sufficient for REST resource names)."""
    w = word.lower()
    if len(w) <= 3:
        return w
    if w.endswith("ies"):
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "ches", "shes", "zes")):
        return w[:-2]
    if w.endswith(("ss", "us", "is")):
        return w
    if w.endswith("s"):
        return w[:-1]
    return w


def entity_from_tokens(tokens: list[str]) -> str | None:
    """Join tokens into an entity name, singularising the last one."""
    if not tokens:
        return None
    return "_".join(tokens[:-1] + [singularize(tokens[-1])])


def entity_from_name(name: str) -> str | None:
    """Convert an arbitrary name (``Orders``, ``order-items``) into an entity."""
    return entity_from_tokens(tokenize(name))


@dataclass(frozen=True)
class IdentifierName:
    """Result of parsing a field name as an identifier."""

    entity: str | None  # None => generic identifier ("id", "uuid")
    is_generic: bool
    is_plural: bool = False


def parse_identifier_name(name: str) -> IdentifierName | None:
    """Parse a field/parameter name as an identifier.

    ``user_id``/``userId`` -> entity ``user``; ``id`` -> generic;
    ``username`` -> ``None`` (not an identifier).
    """
    tokens = tokenize(name)
    if not tokens or tokens[-1] not in ID_TOKENS:
        return None
    plural = tokens[-1] == "ids"
    prefix = tokens[:-1]
    if not prefix:
        return IdentifierName(entity=None, is_generic=True, is_plural=plural)
    return IdentifierName(entity=entity_from_tokens(prefix), is_generic=False, is_plural=plural)


# ---------------------------------------------------------------------------
# Path analysis
# ---------------------------------------------------------------------------
def is_path_param(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}") and len(segment) > 2


def path_param_name(segment: str) -> str:
    return segment[1:-1]


def resource_segments(path: str) -> list[str]:
    """Path segments with versioning/container prefixes removed."""
    segments = [s for s in path.split("/") if s]
    return [s for s in segments if not _VERSION_RE.match(s) and s.lower() not in _CONTAINER_SEGMENTS]


@dataclass(frozen=True)
class PathInfo:
    """What an URL path tells us about the resource it addresses."""

    resource_entity: str | None  # entity the endpoint creates/lists/addresses
    qualified_entity: str | None  # parent-qualified name, e.g. "cart_item"
    is_item: bool  # path ends with a path parameter
    action: str | None  # trailing action verb (cancel, login, ...)
    acted_entity: str | None  # entity an action operates on


def _segment_entity(segment: str) -> str | None:
    if is_path_param(segment):
        parsed = parse_identifier_name(path_param_name(segment))
        return parsed.entity if parsed else None
    return entity_from_name(segment)


def analyse_path(path: str) -> PathInfo:
    """Derive resource information from an URL path template."""
    segments = resource_segments(path)
    if not segments:
        return PathInfo(None, None, False, None, None)

    last = segments[-1]
    if is_path_param(last):
        static_before = [s for s in segments[:-1] if not is_path_param(s)]
        entity = entity_from_name(static_before[-1]) if static_before else None
        parent = _segment_entity(segments[-3]) if len(segments) >= 3 else None
        qualified = f"{parent}_{entity}" if parent and entity else None
        return PathInfo(entity, qualified, True, None, None)

    if last.lower() in ACTION_VERBS and len(segments) >= 2:
        previous = segments[-2]
        acted = _segment_entity(previous)
        if is_path_param(previous) and len(segments) >= 3:
            acted = entity_from_name(segments[-3]) if not is_path_param(segments[-3]) else acted
        return PathInfo(None, None, False, last.lower(), acted)

    entity = entity_from_name(last)
    parent = _segment_entity(segments[-2]) if len(segments) >= 2 else None
    qualified = f"{parent}_{entity}" if parent and entity else None
    return PathInfo(entity, qualified, False, None, None)


def entity_for_path_param(path: str, param_name: str) -> str | None:
    """Entity a path parameter refers to, based on the preceding static segment."""
    segments = resource_segments(path)
    token = "{" + param_name + "}"
    if token not in segments:
        return None
    index = segments.index(token)
    for segment in reversed(segments[:index]):
        if not is_path_param(segment):
            return entity_from_name(segment)
    return None


def classify_operation(method: str, path: str) -> str:
    """Coarse operation kind: create/read/list/update/delete/action/authentication/other."""
    info = analyse_path(path)
    m = method.upper()
    if info.action:
        return "authentication" if info.action in AUTH_VERBS else "action"
    if m == "POST":
        return "create"
    if m == "GET":
        return "read" if info.is_item else "list"
    if m in {"PUT", "PATCH"}:
        return "update"
    if m == "DELETE":
        return "delete"
    return "other"

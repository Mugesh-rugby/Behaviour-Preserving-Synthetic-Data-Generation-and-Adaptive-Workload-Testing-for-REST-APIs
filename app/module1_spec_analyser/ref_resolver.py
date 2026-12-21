"""Resolution of local ``$ref`` pointers (``#/components/schemas/User``)."""
from __future__ import annotations

from typing import Any
from urllib.parse import unquote


class RefError(Exception):
    """A ``$ref`` could not be resolved."""

    def __init__(self, ref: str, reason: str) -> None:
        super().__init__(f"{ref}: {reason}")
        self.ref = ref
        self.reason = reason


def ref_name(ref: str) -> str:
    """Last path segment of a reference, unescaped (``#/components/schemas/User`` -> ``User``)."""
    last = ref.rsplit("/", 1)[-1] if "/" in ref else ref.lstrip("#")
    return unquote(last).replace("~1", "/").replace("~0", "~")


class RefResolver:
    """Resolve local JSON-pointer references against one specification document."""

    def __init__(self, spec: dict) -> None:
        self.spec = spec

    def resolve_pointer(self, ref: str) -> Any:
        if not isinstance(ref, str) or not ref.startswith("#"):
            raise RefError(str(ref), "only local references ('#/...') are supported")
        pointer = ref[1:]
        if pointer == "":
            return self.spec
        if not pointer.startswith("/"):
            raise RefError(ref, "invalid JSON pointer")
        node: Any = self.spec
        for raw_token in pointer.split("/")[1:]:
            token = unquote(raw_token).replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict):
                if token not in node:
                    raise RefError(ref, f"'{token}' not found")
                node = node[token]
            elif isinstance(node, list):
                try:
                    node = node[int(token)]
                except (ValueError, IndexError) as exc:
                    raise RefError(ref, f"invalid list index '{token}'") from exc
            else:
                raise RefError(ref, f"cannot descend into '{token}'")
        return node

    def deref(self, obj: Any, max_hops: int = 25) -> tuple[Any, str | None]:
        """Follow ``$ref`` chains. Returns ``(target, first_ref)``.

        ``first_ref`` is the reference written in the document (``None`` when
        ``obj`` was not a reference). Raises :class:`RefError` on failure or loops.
        """
        first_ref: str | None = None
        seen: set[str] = set()
        current = obj
        for _ in range(max_hops):
            if isinstance(current, dict) and isinstance(current.get("$ref"), str):
                ref = current["$ref"]
                if first_ref is None:
                    first_ref = ref
                if ref in seen:
                    raise RefError(ref, "circular reference chain")
                seen.add(ref)
                current = self.resolve_pointer(ref)
            else:
                return current, first_ref
        raise RefError(first_ref or "", "reference chain too long")

"""Small thread-safe in-memory stores with TTL and size limits.

Uploaded specifications and analysis results live **only in memory**. Nothing
is written to disk, so no file cleanup is required: entries expire after
``ttl_seconds`` (checked on every access/insert) and the oldest entries are
evicted when ``max_items`` is exceeded.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from typing import Generic, TypeVar

T = TypeVar("T")


class TTLStore(Generic[T]):
    def __init__(self, ttl_seconds: int, max_items: int) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_items = max_items
        self._items: "OrderedDict[str, tuple[float, T]]" = OrderedDict()
        self._lock = threading.Lock()

    def _purge(self, now: float) -> None:
        expired = [k for k, (created, _) in self._items.items() if now - created > self.ttl_seconds]
        for key in expired:
            del self._items[key]

    def add(self, value: T, key: str | None = None) -> str:
        key = key or uuid.uuid4().hex
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            self._items[key] = (now, value)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)
        return key

    def get(self, key: str) -> T | None:
        now = time.monotonic()
        with self._lock:
            self._purge(now)
            entry = self._items.get(key)
            return entry[1] if entry else None

    def __len__(self) -> int:
        with self._lock:
            self._purge(time.monotonic())
            return len(self._items)

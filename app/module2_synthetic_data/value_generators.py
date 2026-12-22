"""Per-field value generation: Faker/NumPy dispatch by type, format and constraints.

Kept separate from ``synthetic_generator.py`` so the dispatch rules (what a
"price" field or an ``email``-formatted string look like) are independently
testable without needing a full entity/relationship model.
"""
from __future__ import annotations

import random
import re
import string
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
from faker import Faker

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.models import FieldSpec

_NAME_FIELD_RE = re.compile(r"(^|_)(name|title)$")
_PRICE_FIELD_RE = re.compile(r"(price|total|amount|cost|fee)", re.IGNORECASE)


@dataclass
class GenerationStats:
    """Counters surfaced in the quality report (research honesty, not hidden)."""

    pattern_fallback_count: int = 0
    pattern_fields: set[str] = field(default_factory=set)


class ValueGenerator:
    """Stateful generator: wraps Faker/NumPy with the run's seed for reproducibility."""

    def __init__(self, config: GenerationConfig) -> None:
        self.config = config
        self.faker = Faker(config.locale)
        self.faker.seed_instance(config.seed)
        self.random = random.Random(config.seed)
        self.rng = np.random.default_rng(config.seed)
        self.stats = GenerationStats()
        self._unique_strings: dict[str, set[str]] = {}

    def generate(self, field_spec: FieldSpec, *, unique_key: str | None = None) -> Any:
        """Generate one value for ``field_spec``, honouring nullability and constraints."""
        if not field_spec.required and field_spec.nullable and self.random.random() > self.config.optional_field_fill_rate:
            return None
        value = self._generate_typed(field_spec)
        if unique_key is not None and isinstance(value, str):
            seen = self._unique_strings.setdefault(unique_key, set())
            attempts = 0
            while value in seen and attempts < 20:
                value = self._generate_typed(field_spec)
                attempts += 1
            seen.add(value)
        return value

    # -- dispatch -----------------------------------------------------------
    def _generate_typed(self, f: FieldSpec) -> Any:
        if f.enum:
            return self.random.choice(f.enum)
        if f.type == "integer":
            return self._integer(f)
        if f.type == "number":
            return self._number(f)
        if f.type == "boolean":
            return bool(self.rng.integers(0, 2))
        if f.type == "array":
            return []  # scalar arrays are rare in this project's scope; kept empty but present
        return self._string(f)

    def _integer(self, f: FieldSpec) -> int:
        lo = int(f.minimum) if f.minimum is not None else self.config.default_integer_min
        hi = int(f.maximum) if f.maximum is not None else self.config.default_integer_max
        if hi < lo:
            hi = lo
        return int(self.rng.integers(lo, hi + 1))

    def _number(self, f: FieldSpec) -> float:
        lo = f.minimum if f.minimum is not None else self.config.default_number_min
        hi = f.maximum if f.maximum is not None else self.config.default_number_max
        if hi < lo:
            hi = lo
        value = float(self.rng.uniform(lo, hi))
        if _PRICE_FIELD_RE.search(f.name):
            value = round(value, 2)
        return value

    def _string(self, f: FieldSpec) -> str:
        if f.format == "email":
            return self.faker.unique.email()
        if f.format == "password":
            length = max(f.min_length or 8, 8)
            return self.faker.password(length=min(length, 64))
        if f.format in {"date-time", "date_time"}:
            return self._datetime()  # a real datetime object; stringified only at export time
        if f.format == "date":
            return self._datetime().date()  # a real date object
        if f.format == "uuid":
            return str(self.faker.uuid4())
        if f.format == "uri" or f.format == "url":
            return self.faker.url()
        if f.pattern:
            return self._from_pattern(f)
        if _NAME_FIELD_RE.search(f.name):
            return self.faker.name() if f.name == "name" else self.faker.catch_phrase()
        if "email" in f.name:
            return self.faker.unique.email()
        if "city" in f.name:
            return self.faker.city()
        if "country" in f.name:
            if f.max_length is not None and f.max_length <= 3:
                return self.faker.country_code()
            return self.faker.country()
        if "street" in f.name or "address" in f.name:
            return self.faker.street_address()
        if "code" in f.name:
            return self.faker.bothify("??-####").upper()
        min_len = f.min_length or self.config.default_string_min_length
        max_len = f.max_length or self.config.default_string_max_length
        text = self.faker.sentence(nb_words=max(3, min_len // 6))[: max_len or None]
        return text if len(text) >= min_len else text.ljust(min_len, "x")

    def _datetime(self) -> datetime:
        # Pass absolute datetimes (not the strings "-2y"/"now") so Faker never
        # calls ``datetime.now()`` internally: both bounds are derived purely
        # from ``config.reference_now``, which is a fixed value shared by any
        # two generator instances built from configs with the same fields.
        # This is what makes repeated runs with the same seed byte-identical
        # regardless of real wall-clock timing between the two runs (see
        # ``GenerationConfig.reference_now`` for the full rationale).
        end = self.config.reference_now
        start = end - timedelta(days=365 * 2)
        return self.faker.date_time_between(start_date=start, end_date=end, tzinfo=timezone.utc)

    # -- pattern-constrained strings -----------------------------------------
    def _from_pattern(self, f: FieldSpec) -> str:
        """Generate a string matching a *simple* regex (char classes + {m,n} quantifiers).

        Supports the common subset used by OpenAPI patterns
        (``^[A-Za-z0-9 -]{3,10}$``-style). Anything more elaborate (lookaheads,
        alternation, backreferences) falls back to a random alphanumeric string
        of the right length and is counted in ``stats.pattern_fallback_count``
        so the quality report states honestly how often this happened,
        instead of silently claiming full pattern compliance.
        """
        assert f.pattern
        self.stats.pattern_fields.add(f.name)
        generated = _generate_from_simple_pattern(f.pattern, self.random)
        if generated is None:
            self.stats.pattern_fallback_count += 1
            length = f.max_length or 10
            return "".join(self.random.choices(string.ascii_uppercase + string.digits, k=max(length, 3)))
        return generated


_TOKEN_RE = re.compile(r"\[(\^?)((?:[^\]\\]|\\.)*)\]|\\(.)|(.)")
_QUANT_RE = re.compile(r"\{(\d+)(?:,(\d+))?\}|(\*)|(\+)|(\?)")


def _expand_class(spec: str) -> str:
    """Expand a bracket-class body like ``A-Za-z0-9 -`` into its literal characters."""
    chars: list[str] = []
    i = 0
    while i < len(spec):
        if i + 2 < len(spec) and spec[i + 1] == "-" and spec[i + 2] != "]":
            chars.extend(chr(c) for c in range(ord(spec[i]), ord(spec[i + 2]) + 1))
            i += 3
        else:
            chars.append(spec[i])
            i += 1
    return "".join(chars)


def _generate_from_simple_pattern(pattern: str, rng: random.Random, max_fragment_repeat: int = 10) -> str | None:
    """Best-effort literal generator for a restricted regex subset. ``None`` = unsupported."""
    body = pattern[1:] if pattern.startswith("^") else pattern
    body = body[:-1] if body.endswith("$") else body
    if any(tok in body for tok in ("(", "|", "(?", "\\b")):
        return None  # groups/alternation/backreferences: out of scope, use the fallback

    out: list[str] = []
    pos = 0
    while pos < len(body):
        match = _TOKEN_RE.match(body, pos)
        if not match:
            return None
        if match.group(1) is not None or match.group(2) is not None:  # a [...] class (group(1) is the '^' negation flag)
            if match.group(1):
                return None  # negated classes are not supported
            charset = _expand_class(match.group(2))
        elif match.group(3) is not None:
            charset = match.group(3)
        else:
            charset = match.group(4)
        pos = match.end()

        qmatch = _QUANT_RE.match(body, pos)
        if qmatch:
            if qmatch.group(3):
                lo, hi = 0, max_fragment_repeat
            elif qmatch.group(4):
                lo, hi = 1, max_fragment_repeat
            elif qmatch.group(5):
                lo, hi = 0, 1
            else:
                lo = int(qmatch.group(1))
                hi = int(qmatch.group(2)) if qmatch.group(2) else lo
            pos = qmatch.end()
        else:
            lo = hi = 1
        count = rng.randint(lo, hi) if hi > lo else lo
        if not charset:
            return None
        out.append("".join(rng.choice(charset) for _ in range(count)))
    return "".join(out)

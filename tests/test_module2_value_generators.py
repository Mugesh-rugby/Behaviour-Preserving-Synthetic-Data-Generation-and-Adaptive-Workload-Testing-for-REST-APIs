"""Unit tests for app.module2_synthetic_data.value_generators."""
from __future__ import annotations

import re

from app.module2_synthetic_data.config import GenerationConfig
from app.module2_synthetic_data.models import FieldSpec
from app.module2_synthetic_data.value_generators import ValueGenerator, _generate_from_simple_pattern


def _gen(**overrides) -> ValueGenerator:  # type: ignore[no-untyped-def]
    return ValueGenerator(GenerationConfig(**overrides))


def test_enum_value_is_one_of_declared_options() -> None:
    gen = _gen(seed=1)
    field = FieldSpec(name="status", type="string", enum=["a", "b", "c"], required=True)
    for _ in range(20):
        assert gen.generate(field) in {"a", "b", "c"}


def test_integer_respects_min_max() -> None:
    gen = _gen(seed=1)
    field = FieldSpec(name="quantity", type="integer", minimum=1, maximum=5, required=True)
    for _ in range(50):
        value = gen.generate(field)
        assert 1 <= value <= 5


def test_number_price_field_rounded_to_two_decimals() -> None:
    gen = _gen(seed=1)
    field = FieldSpec(name="price", type="number", minimum=0, maximum=100, required=True)
    value = gen.generate(field)
    assert round(value, 2) == value


def test_email_format_looks_like_an_email() -> None:
    gen = _gen(seed=1)
    field = FieldSpec(name="email", type="string", format="email", required=True)
    value = gen.generate(field)
    assert re.match(r"^[^@]+@[^@]+\.[^@]+$", value)


def test_optional_nullable_field_is_sometimes_none() -> None:
    gen = _gen(seed=1, optional_field_fill_rate=0.0)  # never fill -> always None when optional
    field = FieldSpec(name="nickname", type="string", required=False, nullable=True)
    assert gen.generate(field) is None


def test_required_field_is_never_none_even_if_nullable() -> None:
    gen = _gen(seed=1, optional_field_fill_rate=0.0)
    field = FieldSpec(name="name", type="string", required=True, nullable=True)
    assert gen.generate(field) is not None


def test_pattern_constrained_string_matches_pattern() -> None:
    gen = _gen(seed=2)
    field = FieldSpec(name="postal_code", type="string", pattern="^[A-Za-z0-9 -]{3,10}$", required=True)
    compiled = re.compile(field.pattern)
    for _ in range(30):
        assert compiled.fullmatch(gen.generate(field))
    assert gen.stats.pattern_fallback_count == 0


def test_unsupported_pattern_falls_back_and_is_counted() -> None:
    gen = _gen(seed=2)
    field = FieldSpec(name="code", type="string", pattern="^(foo|bar)[0-9]+$", required=True, max_length=10)
    gen.generate(field)
    assert gen.stats.pattern_fallback_count == 1


def test_reproducible_with_same_seed() -> None:
    field = FieldSpec(name="name", type="string", required=True)
    a = _gen(seed=123).generate(field)
    b = _gen(seed=123).generate(field)
    assert a == b


class TestSimplePatternGenerator:
    def test_quantifier_range(self) -> None:
        import random

        rng = random.Random(0)
        for _ in range(20):
            value = _generate_from_simple_pattern("^[0-9]{2,4}$", rng)
            assert value is not None
            assert 2 <= len(value) <= 4
            assert value.isdigit()

    def test_unsupported_alternation_returns_none(self) -> None:
        import random

        assert _generate_from_simple_pattern("^(cat|dog)$", random.Random(0)) is None

    def test_negated_class_returns_none(self) -> None:
        import random

        assert _generate_from_simple_pattern("^[^abc]{3}$", random.Random(0)) is None

"""Shared response-semantic primitives stay identical across preparation engines."""

import math
from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Any

import msgspec
import pytest

from dexpot import Request, _plans, _response, _response_legacy
from dexpot._response_semantics import (
    array_items,
    check_length,
    dataclass_items,
    is_record,
    make_struct_items,
    object_items,
    omitted,
    reject_nonfinite,
    substitute,
    type_info,
)


@pytest.mark.parametrize(
    "helper",
    [
        reject_nonfinite,
        check_length,
        omitted,
        substitute,
        type_info,
        is_record,
        array_items,
        dataclass_items,
        object_items,
        make_struct_items,
    ],
)
def test_both_engines_reexport_the_shared_semantic_helper(helper):
    assert getattr(_response, helper.__name__) is helper
    assert getattr(_response_legacy, helper.__name__) is helper


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_response_item_extraction(engine):
    class Pair(msgspec.Struct, array_like=True, tag="pair"):
        value: int

    class Wrapped(Enum):
        PAIR = Pair(7)

    @dataclass
    class Record:
        value: int
        missing: Any = msgspec.UNSET

    prepare = engine.compile_preparer(list[Any], _plans._checked_fallback)
    assert prepare(Wrapped.PAIR) == ["pair", 7]
    assert prepare([Record(7)]) == [{"value": 7}]
    with pytest.raises(TypeError, match="Request context"):
        prepare(Request("GET", "/", {}, "", {}))
    with pytest.raises(TypeError, match="expected an array"):
        prepare({"value": 7})


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_object_item_selection(engine):
    class Item(msgspec.Struct, tag="item", omit_defaults=True):
        value: int = msgspec.field(name="v")
        extra: int = 0

    class Wrapped(Enum):
        ITEM = Item(7)
        REQUEST = Request("GET", "/", {}, "", {})

    @dataclass
    class Record:
        value: int
        missing: Any = msgspec.UNSET

    class Array(msgspec.Struct, array_like=True):
        value: int

    prepare = engine.compile_preparer(dict[str, Any], _plans._checked_fallback)
    assert prepare({"value": 7}) == {"value": 7}
    assert prepare(Wrapped.ITEM) == {"type": "item", "v": 7}
    assert prepare(Record(7)) == {"value": 7}
    with pytest.raises(TypeError, match="Request context cannot be serialized as a response"):
        prepare(Wrapped.REQUEST)
    with pytest.raises(TypeError, match="expected an object"):
        prepare(Array(7))


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_struct_tag_is_validated_before_reading_later_fields(engine):
    class Tagged(msgspec.Struct, tag=0):
        later: str

    value = Tagged("unused")
    del value.later
    prepare = engine.compile_preparer(dict[str, str], _plans._checked_fallback)
    with pytest.raises(msgspec.ValidationError, match="Expected `str`, got `int`"):
        prepare(value)


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("schema", [Any, dict[str, Any]])
def test_struct_omission_still_checks_nested_requests(engine, schema):
    hidden: list[Any] = []

    class Item(msgspec.Struct, tag=0, omit_defaults=True):
        flag: bool = msgspec.field(name="active")
        missing: Any = msgspec.UNSET
        items: list[Any] = msgspec.field(default_factory=list)
        nested: Any = (hidden,)

    prepare = engine.compile_preparer(schema, _plans._checked_fallback)
    value = Item(False)
    expected = {"type": 0, "active": False}
    assert prepare(value) == expected
    value.items.append(7)
    assert prepare(value) == {**expected, "items": [7]}
    value.items.clear()
    assert prepare(value) == expected
    hidden.append(Request("GET", "/", {}, "", {}))
    with pytest.raises(TypeError, match="Request context"):
        prepare(value)
    hidden.clear()
    assert prepare(value) == expected


def test_native_checked_fallback_shares_the_nonfinite_guard():
    assert _plans._reject_nonfinite is reject_nonfinite


def test_shared_primitives_preserve_edge_semantics():
    with pytest.raises(ValueError, match="non-finite"):
        reject_nonfinite({"nested": [math.inf]})

    info = type_info(Annotated[list[int], msgspec.Meta(min_length=2, max_length=3)])
    with pytest.raises(ValueError, match="too short"):
        check_length([1], info)
    with pytest.raises(ValueError, match="too long"):
        check_length([1, 2, 3, 4], info)

    assert omitted([], msgspec.NODEFAULT, list, True)
    assert omitted([], msgspec.NODEFAULT, list, True, wire=True) is not False
    assert not omitted([], msgspec.NODEFAULT, list, False)

    assert substitute(int, {}) is int
    assert is_record(type("Record", (), {"__attrs_attrs__": ()})())
    assert not is_record(int)

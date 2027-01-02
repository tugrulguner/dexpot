"""Shared response-semantic primitives stay identical across preparation engines."""

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Annotated, Any, NotRequired, TypedDict, cast
from uuid import UUID

import msgspec
import pytest

from dexpot import Request, _plans, _response, _response_legacy
from dexpot._response_semantics import (
    check_length,
    is_record,
    make_array_record_preparer,
    make_dynamic_preparer,
    make_fixed_tuple_preparer,
    make_mapping_preparer,
    make_object_record_preparer,
    make_sequence_preparer,
    make_set_preparer,
    make_union_preparer,
    native_scalar,
    omitted,
    primitive_scalar,
    record_annotations,
    reject_nonfinite,
    substitute,
    type_info,
    visit_defaults,
)


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("width", [7, 8, 9])
def test_mixed_projection_checks_supplied_values_before_missing_fields(engine, width):
    row = msgspec.defstruct(
        "Row",
        [("number", int), *((f"f{i}", int, i) for i in range(1, width))],
        rename={"number": "id"},
    )
    prepare = engine.compile_preparer(row, _plans._checked_fallback)
    last = f"f{width - 1}"
    expected = {"id": 42, **{f"f{i}": i for i in range(1, width)}}
    expected[last] = 99
    assert list(prepare({last: 99, "id": 42}).items()) == list(expected.items())
    with pytest.raises(ValueError, match="missing required field"):
        prepare({"number": 42, **{f"f{i}": i for i in range(1, width)}})
    with pytest.raises(msgspec.ValidationError):
        prepare({last: False, "private": [math.inf]})
    with pytest.raises(ValueError, match="finite"):
        prepare({"private": [math.inf], last: False})
    assert (
        prepare({"id": 1}) == prepare(row(1)) == {"id": 1, **{f"f{i}": i for i in range(1, width)}}
    )


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_wide_optional_fields_stay_absent_without_defaults(engine):
    class Row(TypedDict):
        number: int
        a: NotRequired[int]
        b: NotRequired[int]
        c: NotRequired[int]
        d: NotRequired[int]
        e: NotRequired[int]
        f: NotRequired[int]
        g: NotRequired[int]

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    assert prepare({"number": 1}) == {"number": 1}
    with pytest.raises(msgspec.ValidationError):
        prepare({"number": 1, "g": False})


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("width", [7, 8, 9])
def test_fixed_defaults_preserve_wire_order_and_validate_discarded_fields(engine, width):
    row = msgspec.defstruct("Row", [(f"f{i}", int, i) for i in range(width)], rename={"f0": "id"})
    prepare = engine.compile_preparer(row, _plans._checked_fallback)
    defaults = {"id": 0, **{f"f{i}": i for i in range(1, width)}}
    last = f"f{width - 1}"
    expected = {**defaults, "id": 42, last: 99}
    source = {last: 99, "private": [1], "id": 42}
    assert list(prepare(source).items()) == list(expected.items())
    assert prepare({}) == defaults
    assert prepare(row()) == defaults
    with pytest.raises(msgspec.ValidationError):
        prepare({last: False})
    with pytest.raises(ValueError, match="finite"):
        prepare({"private": [math.inf], last: False})
    with pytest.raises(msgspec.ValidationError):
        prepare({last: False, "private": [math.inf]})
    assert prepare(source) == expected


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_wide_projection_keeps_unusual_keys_and_mapping_subclasses_on_general_path(engine):
    class Key(str):
        pass

    class Source(dict):
        def items(self):
            return {"f0": 42}.items()

    row = msgspec.defstruct("Row", [(f"f{i}", int, i) for i in range(8)])
    prepare = engine.compile_preparer(row, _plans._checked_fallback)
    expected = {f"f{i}": i for i in range(8)}
    expected["f0"] = 42
    assert prepare({Key("f0"): 42}) == expected
    assert prepare(Source(f0=False)) == expected
    with pytest.raises(TypeError, match="string object key"):
        prepare({1: 42})


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_object_projection_tracks_only_supplied_fields_omitted_from_output(engine, monkeypatch):
    from dexpot import _response_semantics as semantics

    class Row(msgspec.Struct, omit_defaults=True):
        number: int = msgspec.field(name="n")
        items: list[int] = msgspec.field(default_factory=list)

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    tracked = []
    omissions = []

    def count_omissions(*args, **kwargs):
        omissions.append(args[0])
        return omitted(*args, **kwargs)

    def track():
        names: set[str] = set()
        tracked.append(names)
        return names

    monkeypatch.setattr(semantics, "set", track, raising=False)
    assert prepare({"items": [2], "n": 1}) == {"n": 1, "items": [2]}
    assert prepare({"n": 1}) == {"n": 1}
    assert tracked == []
    monkeypatch.setattr(semantics, "omitted", count_omissions)
    assert prepare({"items": [], "n": 1}) == {"n": 1}
    assert tracked == [{"items"}]
    assert omissions == [[], 1]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_object_projection_prefers_record_fields_on_dict_subclasses(engine):
    @dataclass
    class Record(dict):
        number: int

    class Row(msgspec.Struct):
        number: int = 0

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    record = Record(7)
    record["number"] = False
    assert prepare(record) == {"number": 7}
    with pytest.raises(msgspec.ValidationError):
        prepare(dict(record))


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_nested_object_record_defers_factory_inside_set_default(engine):
    calls = []

    class Row(msgspec.Struct, frozen=True):
        name: str = msgspec.field(default_factory=lambda: calls.append(1) or "ok")

    row = Row(cast(Any, msgspec.UNSET))
    Output = msgspec.defstruct("Output", [("items", set[Row], (row,))])
    prepare = engine.compile_preparer(Output, _plans._checked_fallback)
    assert calls == []
    assert msgspec.json.encode(prepare({})) == b'{"items":[{"name":"ok"}]}'
    assert calls == [1]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_object_record_projects_in_target_order_and_validates_extras(engine):
    class Row(msgspec.Struct, tag=0, omit_defaults=True, forbid_unknown_fields=True):
        number: int = msgspec.field(name="n")
        label: str
        items: list[int] = msgspec.field(default_factory=list)

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    value = {"label": "ok", "items": [], "n": 3, "type": 0}
    assert msgspec.json.encode(prepare(value)) == b'{"type":0,"n":3,"label":"ok"}'
    with pytest.raises(ValueError, match="invalid tag"):
        prepare({"type": False, "n": "bad"})
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare({"n": "bad", "type": False})
    with pytest.raises(ValueError, match="unknown field"):
        prepare({"number": 3})
    with pytest.raises(TypeError, match="Request context"):
        prepare({"extra": [Request("GET", "/", {}, "", {})]})


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_exact_object_record_replaces_unset_with_validated_factory_result(engine):
    calls = []

    class Row(msgspec.Struct, tag="row"):
        number: int = msgspec.field(name="n", default_factory=lambda: calls.append(1) or 4)

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    row = Row(cast(Any, msgspec.UNSET))
    assert calls == []
    assert prepare(row) == {"type": "row", "n": 4}
    assert prepare({}) == {"type": "row", "n": 4}
    assert calls == [1, 1]
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare(Row(cast(Any, "bad")))


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_array_record_checks_tags_defaults_and_extras_in_order(engine):
    calls = []

    class Row(msgspec.Struct, array_like=True, tag=0, forbid_unknown_fields=True):
        value: int
        label: str = msgspec.field(default_factory=lambda: calls.append(1) or "ok")

    prepare = engine.compile_preparer(Row, _plans._checked_fallback)
    with pytest.raises(ValueError, match="invalid array tag"):
        prepare([False, "bad"])
    with pytest.raises(ValueError, match="missing required array field"):
        prepare([0])
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare([0, "bad"])
    assert calls == []
    assert prepare((0, 2)) == [0, 2, "ok"]
    assert prepare(Row(3, "given")) == [0, 3, "given"]
    with pytest.raises(TypeError, match="Request context"):
        prepare([0, 2, "ok", Request("GET", "/", {}, "", {})])
    with pytest.raises(ValueError, match="unexpected array field"):
        prepare([0, 2, "ok", 4])
    assert calls == [1]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_nested_array_record_defers_factory_inside_set_default(engine):
    calls = []

    class Row(msgspec.Struct, array_like=True, eq=False):
        name: str = msgspec.field(default_factory=lambda: calls.append(1) or "ok")

    Output = msgspec.defstruct("Output", [("items", set[Row], ((),))])
    prepare = engine.compile_preparer(Output, _plans._checked_fallback)
    assert calls == []
    assert msgspec.json.encode(prepare({})) == b'{"items":[["ok"]]}'
    assert calls == [1]


@pytest.mark.parametrize(
    "helper",
    [
        primitive_scalar,
        record_annotations,
        type_info,
        visit_defaults,
        make_array_record_preparer,
        make_dynamic_preparer,
        make_fixed_tuple_preparer,
        make_mapping_preparer,
        make_object_record_preparer,
        make_sequence_preparer,
        make_set_preparer,
        make_union_preparer,
        native_scalar,
    ],
)
def test_both_engines_reexport_the_shared_semantic_helper(helper):
    assert getattr(_response, helper.__name__) is helper
    assert getattr(_response_legacy, helper.__name__) is helper


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("collection", [list[int], tuple[int, int], tuple[int, ...]])
def test_object_tags_do_not_intercept_untagged_arrays(engine, collection):
    class A(msgspec.Struct, tag="a"):
        value: int

    class B(msgspec.Struct, tag="b"):
        value: str

    class Pair(msgspec.Struct, array_like=True):
        first: int
        second: int

    class Object(msgspec.Struct):
        k: int

    prepare = engine.compile_preparer(A | B | collection, _plans._checked_fallback)
    assert prepare(Pair(1, 2)) == [1, 2]
    with pytest.raises(ValueError, match="invalid or missing union tag"):
        prepare(Object(2))
    assert prepare([1, 2]) == [1, 2]
    assert prepare((1, 2)) == [1, 2]
    with pytest.raises(ValueError, match="no matching response union member"):
        prepare([1, "2"])
    for obj in ({}, {"type": "unknown"}):
        with pytest.raises(ValueError, match="invalid or missing union tag"):
            prepare(obj)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare({"type": "a", "value": "wrong"})
    assert prepare(B("ok")) == {"type": "b", "value": "ok"}


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("branch", ["dict", "typed_dict", "dataclass"])
def test_array_tags_do_not_intercept_untagged_objects(engine, branch):
    from typing import TypedDict

    class Item(TypedDict):
        k: int

    @dataclass
    class Record:
        k: int

    class X(msgspec.Struct, array_like=True, tag="x"):
        value: int

    class Y(msgspec.Struct, array_like=True, tag="y"):
        value: str

    schema = {"dict": dict[str, int], "typed_dict": Item, "dataclass": Record}[branch]
    prepare = engine.compile_preparer(X | Y | schema, _plans._checked_fallback)
    assert prepare({"k": 2}) == {"k": 2}
    assert prepare(Record(2)) == {"k": 2}

    class Object(msgspec.Struct):
        k: int

    class Array(msgspec.Struct, array_like=True):
        k: int

    assert prepare(Object(2)) == {"k": 2}
    with pytest.raises(ValueError, match="invalid or missing union tag"):
        prepare(Array(2))
    if branch == "dict":
        assert prepare({"type": 1}) == {"type": 1}
    with pytest.raises(ValueError, match="no matching response union member"):
        prepare({"k": "2"})
    for obj in ([], ["bad", 1], (1, 2)):
        with pytest.raises(ValueError, match="invalid or missing union tag"):
            prepare(obj)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare(["x", "wrong"])
    assert prepare(["y", "ok"]) == ["y", "ok"]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_union_checks_exact_tags_before_preparing_the_selected_branch(engine):
    class Zero(msgspec.Struct, tag=0, tag_field="kind"):
        value: int

    class One(msgspec.Struct, tag=1, tag_field="kind"):
        value: str

    @dataclass
    class Record:
        kind: int
        value: str

    class Wrapped(Enum):
        ITEM = Zero(7)

    prepare = engine.compile_preparer(Zero | One | None, _plans._checked_fallback)
    for obj in ({}, {"kind": False}, {"kind": True}, {"kind": "1"}, {"kind": 2}):
        with pytest.raises(ValueError, match="invalid or missing union tag"):
            prepare(obj)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare({"kind": 0, "value": "wrong"})
    assert prepare(None) is None
    assert prepare(Wrapped.ITEM) == {"kind": 0, "value": 7}
    assert prepare(Record(1, "ok")) == {"kind": 1, "value": "ok"}


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_union_array_tags_and_untagged_fallback(engine):
    class First(msgspec.Struct, tag="first", array_like=True):
        value: int

    class Second(msgspec.Struct, tag="second", array_like=True):
        value: str

    prepare = engine.compile_preparer(First | Second | int, _plans._checked_fallback)
    for obj in ([], ("missing", 1)):
        with pytest.raises(ValueError, match="invalid or missing union tag"):
            prepare(obj)
    with pytest.raises(TypeError, match="expected an array"):
        prepare({"type": "first"})
    assert prepare(("first", 1)) == ["first", 1]
    assert prepare(["second", "ok"]) == ["second", "ok"]
    assert prepare(7) == 7
    with pytest.raises(ValueError, match="no matching response union member"):
        prepare("wrong")

    mixed = engine.compile_preparer(list[int] | str, _plans._checked_fallback)
    assert mixed("ok") == "ok"
    with pytest.raises(ValueError, match="no matching response union member"):
        mixed(["wrong"])
    assert mixed([1]) == [1]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_primitive_scalar_exact_types_and_rejection(engine):
    for value in (10**12, 1.25, "checked", True, None):
        prepare = engine.compile_preparer(type(value), _plans._checked_fallback)
        assert prepare(value) is value
        with pytest.raises(TypeError, match="Request context"):
            prepare(Request("GET", "/", {}, "", {}))

    integer = engine.compile_preparer(int, _plans._checked_fallback)
    for invalid in (True, "1"):
        with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
            integer(invalid)
    floating = engine.compile_preparer(float, _plans._checked_fallback)
    for invalid_float in (math.inf, -math.inf, math.nan):
        with pytest.raises(ValueError, match="non-finite"):
            floating(invalid_float)
    assert floating(1.5) == 1.5


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_exact_primitive_types_do_not_bypass_constraints(engine):
    for schema, invalid, valid in (
        (Annotated[int, msgspec.Meta(ge=1)], 0, 1),
        (Annotated[float, msgspec.Meta(gt=0)], 0.0, 0.5),
        (Annotated[str, msgspec.Meta(min_length=2)], "a", "ab"),
    ):
        prepare = engine.compile_preparer(schema, _plans._checked_fallback)
        with pytest.raises(msgspec.ValidationError):
            prepare(invalid)
        assert prepare(valid) == valid


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("schema", [set[int], frozenset[int]])
def test_set_checks_items_and_length_before_native_deduplication(engine, schema):
    bounded = Annotated[schema, msgspec.Meta(min_length=2, max_length=3)]
    prepare = engine.compile_preparer(bounded, _plans._checked_fallback)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare([1, 2, 3, "4"])
    with pytest.raises(ValueError, match="too long"):
        prepare([1, 2, 1, 2])
    with pytest.raises(ValueError, match="too short"):
        prepare([1])
    assert sorted(prepare([2, 1, 2])) == [1, 2]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("collection", [set, frozenset])
def test_set_deferral_is_local_to_the_default_being_checked(engine, collection):
    calls = []

    class Inner(msgspec.Struct, eq=False):
        name: str = msgspec.field(default_factory=lambda: calls.append(1) or "ok")

    items = ("items", collection[Inner], ({},))
    Output = msgspec.defstruct("Output", [items])

    prepare = engine.compile_preparer(Output, _plans._checked_fallback)
    assert calls == []
    assert msgspec.json.encode(prepare({})) == b'{"items":[{"name":"ok"}]}'
    assert calls == [1]

    # A deferred sibling must not suppress native hashing of unhashable lists.
    Invalid = msgspec.defstruct("Invalid", [items, ("other", collection[list[int]], ([1],))])

    with pytest.raises(TypeError, match=r"invalid checked response default for .*other"):
        engine.compile_preparer(Invalid, _plans._checked_fallback)
    assert calls == [1]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
@pytest.mark.parametrize("schema", [list[int], tuple[int, ...]])
def test_sequence_checks_items_before_length(engine, schema):
    bounded = Annotated[schema, msgspec.Meta(min_length=2, max_length=2)]
    prepare = engine.compile_preparer(bounded, _plans._checked_fallback)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare([1, 2, "3"])
    with pytest.raises(ValueError, match="too short"):
        prepare([1])
    with pytest.raises(ValueError, match="too long"):
        prepare((1, 2, 3))
    assert prepare((1, 2)) == [1, 2]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_fixed_tuple_checks_positions_before_arity(engine):
    class Public(msgspec.Struct):
        value: int

    class Private(Public):
        secret: str

    prepare = engine.compile_preparer(tuple[int, Public], _plans._checked_fallback)
    with pytest.raises(msgspec.ValidationError, match="Expected `int`"):
        prepare(["1"])
    with pytest.raises(ValueError, match="shorter"):
        prepare([1])
    with pytest.raises(ValueError, match="longer"):
        prepare([1, Public(2), 3])
    assert prepare((1, Private(2, "hidden"))) == [1, {"value": 2}]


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
def test_mapping_validates_keys_before_values_and_checks_projected_length(engine):
    class Key(Enum):
        ONE = "one"

    request = Request("GET", "/", {}, "", {})
    schema = Annotated[dict[Any, Any], msgspec.Meta(min_length=2, max_length=2)]
    prepare = engine.compile_preparer(schema, _plans._checked_fallback)
    with pytest.raises(TypeError, match="unsupported JSON object key"):
        prepare({True: request})
    with pytest.raises(TypeError, match="Request context"):
        prepare({"one": request, True: 2})
    with pytest.raises(ValueError, match="too short"):
        prepare({Key.ONE: 1, "one": 2})
    with pytest.raises(ValueError, match="too long"):
        prepare({"one": 1, "two": 2, "three": 3})
    assert prepare({Key.ONE: 1, "two": 2}) == {"one": 1, "two": 2}


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_mapping_projects_typed_values_and_converts_native_keys(engine):
    class Public(msgspec.Struct):
        value: int

    class Private(Public):
        secret: str

    prepare = engine.compile_preparer(dict[UUID, Public], _plans._checked_fallback)
    key = UUID(int=1)
    assert prepare({key: Private(7, "hidden")}) == {str(key): {"value": 7}}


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


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_dynamic_projection_checks_keys_before_values(engine):
    class Key(Enum):
        NAME = "name"

    class Row(msgspec.Struct, array_like=True, tag=0):
        data: Any

    prepare = engine.compile_preparer(Any, _plans._checked_fallback)
    request = Request("GET", "/", {}, "", {})
    with pytest.raises(TypeError, match="unsupported JSON object key"):
        prepare(Row({True: request}))
    with pytest.raises(TypeError, match="Request context"):
        prepare(Row({Key.NAME: [request]}))
    with pytest.raises(ValueError, match="non-finite"):
        prepare(Row({Key.NAME: [math.inf]}))
    with pytest.raises(ValueError, match="non-finite"):
        prepare(Row({math.nan: request}))
    data = [1.5]
    result = prepare(Row({Key.NAME: data}))
    data.clear()
    assert result == [0, {"name": [1.5]}]


def test_dynamic_preparers_are_graph_local():
    first, first_items = make_dynamic_preparer()
    second, second_items = make_dynamic_preparer()
    assert first is not second
    assert first_items is not second_items


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_native_scalar_projection_and_encoding(engine):
    class State(Enum):
        READY = "ready"
        BUSY = "busy"

    class Result(msgspec.Struct, omit_defaults=True):
        state: State = State.READY

    state = engine.compile_preparer(State, _plans._checked_fallback)
    assert state("ready") is State.READY
    with pytest.raises(msgspec.ValidationError):
        state(1)
    with pytest.raises(ValueError, match="non-finite"):
        state(math.inf)
    with pytest.raises(TypeError, match="Request context"):
        state(Request("GET", "/", {}, "", {}))
    result = engine.compile_preparer(Result, _plans._checked_fallback)
    assert msgspec.json.encode(result({"state": "ready"})) == b"{}"
    assert msgspec.json.encode(result({"state": "busy"})) == b'{"state":"busy"}'
    for value, wire in (
        (b"\x00\xff", b'"AP8="'),
        (datetime(2020, 1, 1), b'"2020-01-01T00:00:00"'),
        (UUID(int=1), b'"00000000-0000-0000-0000-000000000001"'),
    ):
        prepare = engine.compile_preparer(type(value), _plans._checked_fallback)
        converted = prepare(value)
        assert type(converted) is type(value)
        assert msgspec.json.encode(converted) == wire


class _RecursiveNode(msgspec.Struct):
    children: list["_RecursiveNode"] = msgspec.field(default_factory=list)


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_registration_walk_checks_defaults_without_running_factories(engine):
    calls = []

    def factory():
        calls.append(True)
        return 7

    class Envelope(msgspec.Struct):
        tree: _RecursiveNode
        number: int = msgspec.field(default_factory=factory)

    prepare = engine.compile_preparer(Envelope, _plans._checked_fallback)
    assert not calls
    assert prepare({"tree": {"children": [{}]}}) == {
        "tree": {"children": [{"children": []}]},
        "number": 7,
    }
    assert calls == [True]

    @dataclass(frozen=True)
    class Invalid:
        count: int = cast(Any, "invalid")

    with pytest.raises(TypeError, match="invalid checked response default"):
        engine.compile_preparer(set[Invalid], _plans._checked_fallback)


def test_default_traversal_visits_shared_and_recursive_metadata_once():
    @dataclass
    class Record:
        value: int

    node = type_info(_RecursiveNode)
    record = type_info(Record)
    for _ in range(2):
        visited = []
        visit_defaults((node, [record, node, record]), visited.append, set())
        assert visited == [_RecursiveNode, Record]


@pytest.mark.parametrize("engine", [_response, _response_legacy])
def test_record_annotations_preserve_bindings_and_encoded_names(engine):
    from typing import Generic, TypeVar

    T = TypeVar("T")

    @dataclass
    class Box(Generic[T]):
        values: Annotated[list[T], msgspec.Meta(min_length=1)]

    class Payload(msgspec.Struct):
        numbers: Box[int] = msgspec.field(name="ids")
        labels: Box[str]

    prepare = engine.compile_preparer(Payload, _plans._checked_fallback)
    valid = {"ids": {"values": [1]}, "labels": {"values": ["one"]}}
    assert prepare(valid) == valid
    for key, values in (("ids", []), ("ids", ["1"]), ("labels", [1])):
        with pytest.raises((TypeError, ValueError, msgspec.ValidationError)):
            prepare({**valid, key: {"values": values}})
    assert prepare(valid) == valid


def test_binding_reuses_registered_record_annotations(monkeypatch):
    @dataclass
    class Inner:
        value: int

    class Outer(msgspec.Struct):
        inner: Inner

    binding = _response.PreparationBinding(Outer, _plans._checked_fallback)

    def unexpected(*args, **kwargs):
        pytest.fail("record annotations resolved after registration")

    monkeypatch.setattr(_response, "record_annotations", unexpected)
    for _ in range(2):
        prepare = binding.bind()
        assert prepare({"inner": {"value": 7}}) == {"inner": {"value": 7}}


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

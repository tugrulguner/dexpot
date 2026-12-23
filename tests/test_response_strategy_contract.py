"""One wire contract, independent of which checked strategy the host selects."""

import sys
from typing import Any

import msgspec
import pytest

from dexpot import Dex, Request, _plans, _response, _response_legacy
from dexpot._nested_response import compile_direct
from dexpot._scalar_response import compile_scalar
from test_response_policy import request


class Item(msgspec.Struct):
    count: int = msgspec.field(name="n")
    price: float


class PrivateItem(Item):
    secret: Any


class Basket(msgspec.Struct):
    items: list[Item]


def cases(schema):
    def wrap(item):
        return item if schema is Item else Basket([item])

    expected = b'{"n":2,"price":1.5}'
    if schema is Basket:
        expected = b'{"items":[' + expected + b"]}"
    hidden = Request("GET", "/", {}, "", {})
    return [
        (wrap(Item(2, 1.5)), expected),
        (wrap(PrivateItem(2, 1.5, "private")), expected),
        (wrap(Item(True, 1.5)), None),
        (wrap(Item(2, float("nan"))), None),
        (wrap(PrivateItem(2, 1.5, [hidden])), None),
        (wrap({"n": 2}), None),
        (wrap({"price": 1.5, "n": 2, "extra": 9}), expected),
        (wrap(Item(2, 1.5)), expected),
    ]


def check_wire(schema, encode):
    for value, expected in cases(schema):
        if expected is None:
            with pytest.raises((TypeError, ValueError, msgspec.ValidationError)):
                encode(value)
        else:
            assert encode(value) == expected


@pytest.mark.parametrize("schema", [Item, Basket])
@pytest.mark.parametrize("strategy", ["canonical", "bound", "legacy", "native", "endpoint"])
def test_shared_wire_contract(schema, strategy):
    if strategy == "endpoint":
        plan = _plans.EndpointPlan("GET", "/value", lambda: None, None, schema, "", [])
        check_wire(schema, plan.encode)
        return
    if strategy == "native":
        # Check the private bytes, not a decoded and re-encoded approximation.
        native = _plans._checked_fallback(schema)
        assert isinstance(native, _plans._NativeCheckedPreparation)
        check_wire(schema, native.encode)
        return
    if strategy == "legacy":
        prepare = _response_legacy.compile_preparer(schema, _plans._checked_fallback)
    else:
        binding = _response.compile_binding(schema, _plans._checked_fallback)
        prepare = binding.canonical if strategy == "canonical" else binding.bind()
    check_wire(schema, lambda value: msgspec.json.encode(prepare(value)))


@pytest.mark.parametrize("schema", [Item, Basket])
def test_specialized_hit_and_guarded_fallback(schema):
    misses = []
    if schema is Item:
        incumbent = _plans._checked_fallback(schema)
    else:
        incumbent = _response.compile_binding(schema, _plans._checked_fallback).canonical

    def fallback(value):
        misses.append(value)
        return incumbent(value)

    if schema is Basket:
        factory, supported = compile_direct(schema, fallback)
        assert supported and factory is not None
        prepare = factory()
        assert prepare.__direct_preparation__
    else:
        prepare = compile_scalar(schema, fallback)
        if getattr(sys, "_is_gil_enabled", lambda: True)():
            assert prepare is fallback
            return
        assert getattr(prepare, "__compiled_scalar__", False)

    def encode(value):
        return msgspec.json.encode(prepare(value))

    exact, private = cases(schema)[:2]
    assert encode(exact[0]) == exact[1]
    assert not misses
    assert encode(private[0]) == private[1]
    assert len(misses) == 1 and misses[0] is private[0]
    check_wire(schema, encode)


@pytest.mark.parametrize("schema", [Item, Basket])
def test_selected_http_strategy_matches_wire_contract(schema):
    app = Dex()
    current: Any = None

    @app.get("/value", response=schema)
    def value():
        return current

    for payload, expected in cases(schema):
        current = payload
        status, _, body = request(app)
        if expected is None:
            assert (status, body) == (500, b'{"detail":"internal server error"}')
        else:
            assert (status, body) == (200, expected)

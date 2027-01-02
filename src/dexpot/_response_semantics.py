"""Semantic primitives shared by checked-response preparation engines."""

from __future__ import annotations

import math
import types
import typing
from collections.abc import Callable
from dataclasses import fields as dataclass_fields
from dataclasses import is_dataclass
from enum import Enum
from typing import Annotated, Any, cast, get_args, get_origin, get_type_hints

import msgspec

from .requests import Request


def visit_defaults(info: Any, compile_type: Callable[[Any], Any], seen_info: set[int]) -> None:
    """Discover nested records once per registration, without evaluating defaults."""
    if id(info) in seen_info:
        return
    seen_info.add(id(info))
    if isinstance(info, (msgspec.inspect.StructType, msgspec.inspect.DataclassType)):
        compile_type(info.cls)
    if isinstance(info, msgspec.Struct):
        for name in type(info).__struct_fields__:
            if name not in ("cls", "default", "default_factory"):
                visit_defaults(getattr(info, name), compile_type, seen_info)
    elif isinstance(info, (tuple, list)):
        for item in info:
            visit_defaults(item, compile_type, seen_info)


def dataclass_items(value: Any) -> Any:
    fields = dataclass_fields(value) if is_dataclass(value) else type(value).__attrs_attrs__
    for field in fields:
        item = getattr(value, field.name)
        if item is not msgspec.UNSET:
            yield field.name, item


def make_struct_items(dynamic: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Bind omitted-field checks to this compiler graph's recursive validator."""

    def struct_items(value: Any) -> Any:
        cls = type(value)
        config = cls.__struct_config__
        if config.tag is not None:
            yield config.tag_field, config.tag
        names = cls.__struct_fields__
        defaults = (msgspec.NODEFAULT,) * (
            len(names) - len(cls.__struct_defaults__)
        ) + cls.__struct_defaults__
        for name, attr, default in zip(cls.__struct_encode_fields__, names, defaults, strict=True):
            raw = getattr(value, attr)
            if raw is msgspec.UNSET:
                continue
            factory = getattr(default, "factory", msgspec.NODEFAULT)
            if omitted(raw, default, factory, config.omit_defaults):
                # Omission must never hide protected identities.
                dynamic(raw)
                continue
            yield name, raw

    return struct_items


def make_dynamic_preparer() -> tuple[Callable[[Any], Any], Callable[[Any], Any]]:
    """Bind recursive projection and lazy Struct iteration to one compiler graph."""

    def dynamic(value: Any) -> Any:
        if isinstance(value, Request):
            raise TypeError("Request context cannot be serialized as a response")
        if type(value) in (str, int, bool, type(None)):
            return value
        if isinstance(value, float):
            reject_nonfinite(value)
            return float(value)
        if isinstance(value, Enum):
            return dynamic(value.value)
        if isinstance(value, dict):
            output = {}
            for key, item in value.items():
                public_key = dynamic(key)
                if type(public_key) not in (str, int, float):
                    raise TypeError("unsupported JSON object key")
                output[public_key] = dynamic(item)
            return output
        if isinstance(value, (list, tuple, set, frozenset)):
            return [dynamic(item) for item in value]
        if isinstance(value, msgspec.Struct):
            cls = type(value)
            config = cls.__struct_config__
            if config.array_like:
                return ([config.tag] if config.tag is not None else []) + [
                    dynamic(getattr(value, attr)) for attr in cls.__struct_fields__
                ]
            return {name: dynamic(item) for name, item in struct_items(value)}
        if is_record(value):
            return {name: dynamic(item) for name, item in dataclass_items(value)}
        result = msgspec.to_builtins(value)
        reject_nonfinite(result)
        return result

    struct_items = make_struct_items(dynamic)
    return dynamic, struct_items


def primitive_scalar(annotation: Any, info: Any) -> Callable[[Any], Any]:
    primitive = {
        msgspec.inspect.IntType: int,
        msgspec.inspect.FloatType: float,
        msgspec.inspect.StrType: str,
        msgspec.inspect.BoolType: bool,
        msgspec.inspect.NoneType: type(None),
    }[type(info)]
    unconstrained = all(getattr(info, name) is None for name in type(info).__struct_fields__)

    def scalar(value: Any) -> Any:
        if unconstrained and type(value) is primitive:
            if primitive is float and not math.isfinite(value):
                raise ValueError("non-finite floats are not supported in checked responses")
            return value
        if isinstance(value, Request):
            raise TypeError("Request context cannot be serialized as a response")
        value = msgspec.to_builtins(value)
        reject_nonfinite(value)
        return msgspec.convert(value, type=annotation, strict=True)

    return scalar


def native_scalar(annotation: Any, dynamic: Callable[[Any], Any]) -> Callable[[Any], Any]:
    def scalar(value: Any) -> Any:
        normalized = dynamic(value)
        converted = msgspec.convert(normalized, type=annotation, strict=True)
        reject_nonfinite(converted)
        # Retain native scalar identity for omit_defaults (notably enums).
        # The encoder owns their canonical base64/temporal/UUID spelling.
        return converted

    return scalar


def make_object_record_preparer(
    cls: type,
    fields: tuple[tuple[msgspec.inspect.Field, Callable[[Any], Any], Any], ...],
    *,
    tag: str | int | None,
    tag_field: str | None,
    omit: bool,
    forbid_unknown: bool,
    dynamic: Callable[[Any], Any],
    struct_items: Callable[[Any], Any],
    defer_factory: Callable[[Any], bool],
) -> Callable[[Any], Any]:
    """Project object-shaped records using the current graph's field preparers."""
    # Eight is the first measured width where the extra slot table pays off.
    wide = (
        len(fields) >= 8
        and not omit
        and tag is None
        and not forbid_unknown
        and all(f.required or f.default is not msgspec.NODEFAULT for f, _, _ in fields)
    )
    if wide:
        # Reuse field plans rather than retaining a second tuple per slot.
        by_name = {entry[0].encode_name: entry for entry in fields}
    else:
        by_name = {f.encode_name: (f, prepare, default) for f, prepare, default in fields}
    order = ((tag_field,) if tag is not None else ()) + tuple(by_name)
    getters = tuple((field.name, field.encode_name, prepare, field) for field, prepare, _ in fields)

    def struct(value: Any) -> Any:
        if type(value) is cls and not omit:
            output = {tag_field: tag} if tag is not None else {}
            unset = msgspec.UNSET
            for attr, name, prepare, field in getters:
                item = getattr(value, attr)
                if item is unset:
                    if field.default is not msgspec.NODEFAULT:
                        item = field.default
                    elif field.default_factory is not msgspec.NODEFAULT:
                        if defer_factory(field.default_factory):
                            continue
                        item = field.default_factory()
                    elif field.required:
                        raise ValueError("missing required field")
                    else:
                        continue
                output[name] = prepare(item)
            return output
        while isinstance(value, Enum):
            value = value.value
        if isinstance(value, Request):
            raise TypeError("Request context cannot be serialized as a response")
        if isinstance(value, msgspec.Struct):
            source_cls = type(value)
            if source_cls.__struct_config__.array_like:
                raise TypeError("expected an object")
            entries = struct_items(value)
        elif type(value) is not dict and is_record(value):
            entries = dataclass_items(value)
        elif isinstance(value, dict):
            entries = value.items()
        else:
            raise TypeError("expected an object")
        output = {}
        skipped: set[str] | None = None
        if tag is not None:
            output[tag_field] = tag
        for name, item in entries:
            if not isinstance(name, str):
                name = dynamic(name)
                if not isinstance(name, str):
                    raise TypeError("expected a string object key")
            if name == tag_field and tag is not None:
                if type(item) is not type(tag) or item != tag:
                    raise ValueError("invalid tag")
                continue
            field_plan = by_name.get(name)
            if field_plan is None:
                dynamic(item)
                if forbid_unknown:
                    raise ValueError("unknown field")
                continue
            field, prepare, default = field_plan
            public = prepare(item)
            if not omit or not omitted(public, default, field.default_factory, omit, wire=True):
                output[name] = public
            else:
                if skipped is None:
                    skipped = set()
                skipped.add(name)
        for field, prepare, default in fields:
            if field.encode_name in output or (
                skipped is not None and field.encode_name in skipped
            ):
                continue
            if field.default is not msgspec.NODEFAULT:
                item = field.default
            elif field.default_factory is not msgspec.NODEFAULT:
                if defer_factory(field.default_factory):
                    continue
                item = field.default_factory()
            elif not field.required:
                continue
            else:
                raise ValueError("missing required field")
            public = prepare(item)
            if omit and field.default is not msgspec.NODEFAULT:
                continue
            if not omit or not omitted(public, default, field.default_factory, omit, wire=True):
                output[field.encode_name] = public
        # Native Struct output follows target field order, independently
        # of mapping/source-subclass order.
        return {name: output[name] for name in order if name in output}

    if not wide:
        return struct
    positions = {name: i for i, name in enumerate(order)}
    missing = object()
    template = [missing] * len(fields)

    def fixed(value: Any) -> Any:
        if type(value) is not dict:
            return struct(value)
        # Decide before preparing any value: falling back must not run validators twice.
        for key in value:
            if type(key) is not str:
                return struct(value)
        # Validate in input order, then fill defaults in declaration order.
        supplied = template.copy()
        for key, item in value.items():
            index = positions.get(key)
            if index is None:
                dynamic(item)
            else:
                supplied[index] = fields[index][1](item)
        output = {}
        for index, name in enumerate(order):
            public = supplied[index]
            if public is missing:
                field, prepare, _ = fields[index]
                if field.required:
                    raise ValueError("missing required field")
                public = prepare(field.default)
            output[name] = public
        return output

    return fixed


def make_array_record_preparer(
    fields: tuple[tuple[msgspec.inspect.Field, Callable[[Any], Any], Any], ...],
    tag: str | int | None,
    forbid_unknown: bool,
    dynamic: Callable[[Any], Any],
    defer_factory: Callable[[Any], bool],
) -> Callable[[Any], Any]:
    """Prepare positional fields for array-like Structs and named tuples."""

    def array(value: Any) -> Any:
        while isinstance(value, Enum):
            value = value.value
        if isinstance(value, Request):
            raise TypeError("Request context cannot be serialized as a response")
        if isinstance(value, msgspec.Struct):
            config = type(value).__struct_config__
            if not config.array_like:
                raise TypeError("expected an array")
            source = ([config.tag] if config.tag is not None else []) + [
                getattr(value, attr) for attr in type(value).__struct_fields__
            ]
        elif isinstance(value, (list, tuple, set, frozenset)):
            source = value
        else:
            raise TypeError("expected an array")
        iterator = iter(source)
        output = []
        if tag is not None:
            actual = next(iterator, msgspec.NODEFAULT)
            if type(actual) is not type(tag) or actual != tag:
                raise ValueError("invalid array tag")
            output.append(tag)
        for field, prepare, _ in fields:
            item = next(iterator, msgspec.NODEFAULT)
            if item is msgspec.NODEFAULT:
                if field.default is not msgspec.NODEFAULT:
                    item = field.default
                elif field.default_factory is not msgspec.NODEFAULT:
                    if defer_factory(field.default_factory):
                        continue
                    item = field.default_factory()
                else:
                    raise ValueError("missing required array field")
            output.append(prepare(item))
        for extra in iterator:
            dynamic(extra)
            if forbid_unknown:
                raise ValueError("unexpected array field")
        return output

    return array


def make_set_preparer(
    info: msgspec.inspect.SetType | msgspec.inspect.FrozenSetType,
    child: Callable[[Any], Any],
    native: Callable[[Any], Any],
    deferred_count: Callable[[], int | None],
) -> Callable[[Any], Any]:
    """Skip native conversion only when this traversal deferred a user factory."""

    def native_set(value: Any) -> Any:
        # Preserve native hashing/deduplication semantics. Children are
        # fully prepared first, including recursively introduced defaults.
        deferred_before = deferred_count()
        prepared = [child(item) for item in array_items(value)]
        check_length(prepared, info)
        if deferred_before is not None and deferred_count() != deferred_before:
            return prepared
        return native(prepared)

    return native_set


def make_sequence_preparer(
    info: msgspec.inspect.ListType | msgspec.inspect.VarTupleType,
    child: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    def sequence(value: Any) -> Any:
        output = [child(item) for item in array_items(value)]
        check_length(output, info)
        return output

    return sequence


def make_fixed_tuple_preparer(
    children: tuple[Callable[[Any], Any], ...],
) -> Callable[[Any], Any]:
    def fixed_tuple(value: Any) -> Any:
        return [prepare(item) for prepare, item in zip(children, array_items(value), strict=True)]

    return fixed_tuple


def make_union_preparer(
    annotation: Any,
    members: tuple[tuple[Any, Callable[[Any], Any]], ...],
    dynamic: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    tagged = {
        member.tag: (member, prepare)
        for member, prepare in members
        if isinstance(member, msgspec.inspect.StructType) and member.tag is not None
    }

    if all(
        not isinstance(
            member,
            (
                msgspec.inspect.StructType,
                msgspec.inspect.CollectionType,
                msgspec.inspect.DictType,
                msgspec.inspect.TupleType,
                msgspec.inspect.DataclassType,
                msgspec.inspect.TypedDictType,
                msgspec.inspect.NamedTupleType,
                msgspec.inspect.AnyType,
            ),
        )
        for member, _ in members
    ):
        return native_scalar(annotation, dynamic)

    # Only bypass tag lookup when the opposite shape has a declared branch.
    tagged_sources = (dict, list, tuple)
    untagged_array_like: bool | None = None
    if tagged:
        array_tags = next(iter(tagged.values()))[0].array_like
        if array_tags:
            object_types = (
                msgspec.inspect.DictType,
                msgspec.inspect.TypedDictType,
                msgspec.inspect.DataclassType,
            )
            if any(isinstance(member, object_types) for member, _ in members):
                tagged_sources = (list, tuple)
                untagged_array_like = False
        else:
            array_types = (
                msgspec.inspect.CollectionType,
                msgspec.inspect.TupleType,
                msgspec.inspect.NamedTupleType,
            )
            if any(isinstance(member, array_types) for member, _ in members):
                tagged_sources = (dict,)
                untagged_array_like = True

    def union(value: Any) -> Any:
        while isinstance(value, Enum):
            value = value.value
        dataclass_source = untagged_array_like is not False and is_record(value)
        config = (
            type(value).__struct_config__ if tagged and isinstance(value, msgspec.Struct) else None
        )
        if tagged and (
            isinstance(value, tagged_sources)
            or dataclass_source
            or (
                config is not None
                and (config.tag is not None or config.array_like != untagged_array_like)
            )
        ):
            member = next(iter(tagged.values()))[0]
            if config is not None:
                tag = config.tag
            elif dataclass_source:
                tag = (
                    getattr(value, member.tag_field, msgspec.NODEFAULT)
                    if member.tag_field is not None
                    else msgspec.NODEFAULT
                )
            elif isinstance(value, (list, tuple)):
                tag = value[0] if member.array_like and value else msgspec.NODEFAULT
            elif isinstance(value, dict):
                tag = value.get(member.tag_field, msgspec.NODEFAULT)
            else:
                tag = msgspec.NODEFAULT
            selected = tagged.get(cast(str | int, tag)) if type(tag) in (str, int) else None
            if selected is None:
                raise ValueError("invalid or missing union tag")
            return selected[1](value)
        for member, branch in members:
            if isinstance(member, msgspec.inspect.StructType) and member.tag is not None:
                continue
            try:
                return branch(value)
            except (TypeError, ValueError, msgspec.ValidationError):
                pass
        raise ValueError("no matching response union member")

    return union


def make_mapping_preparer(
    info: msgspec.inspect.DictType,
    key_prepare: Callable[[Any], Any],
    value_prepare: Callable[[Any], Any],
    struct_items: Callable[[Any], Any],
) -> Callable[[Any], Any]:
    def mapping(value: Any) -> Any:
        entries = object_items(value, struct_items)
        output = {}
        for key, item in entries:
            public_key = key_prepare(key)
            if type(public_key) not in (str, int, float):
                public_key = msgspec.to_builtins(public_key)
            if type(public_key) not in (str, int, float):
                raise TypeError("unsupported JSON object key")
            output[public_key] = value_prepare(item)
        check_length(output, info)
        return output

    return mapping


def object_items(value: Any, struct_items: Callable[[Any], Any]) -> Any:
    while isinstance(value, Enum):
        value = value.value
    if isinstance(value, Request):
        raise TypeError("Request context cannot be serialized as a response")
    if isinstance(value, dict):
        return value.items()
    if isinstance(value, msgspec.Struct) and not type(value).__struct_config__.array_like:
        return struct_items(value)
    if is_record(value):
        return dataclass_items(value)
    raise TypeError("expected an object")


def array_items(value: Any) -> Any:
    while isinstance(value, Enum):
        value = value.value
    if isinstance(value, Request):
        raise TypeError("Request context cannot be serialized as a response")
    if isinstance(value, (list, tuple, set, frozenset)):
        return iter(value)
    if isinstance(value, msgspec.Struct) and type(value).__struct_config__.array_like:
        config = type(value).__struct_config__
        return iter(
            ([config.tag] if config.tag is not None else [])
            + [getattr(value, attr) for attr in type(value).__struct_fields__]
        )
    raise TypeError("expected an array")


def reject_nonfinite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite floats are not supported in checked responses")
    if isinstance(value, dict):
        for key, item in value.items():
            reject_nonfinite(key)
            reject_nonfinite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            reject_nonfinite(item)


def check_length(value: Any, info: Any) -> None:
    if info.min_length is not None and len(value) < info.min_length:
        raise ValueError("response collection is too short")
    if info.max_length is not None and len(value) > info.max_length:
        raise ValueError("response collection is too long")


def omitted(value: Any, default: Any, factory: Any, enabled: bool, *, wire: bool = False) -> bool:
    if not enabled:
        return False
    if default is not msgspec.NODEFAULT and value is default:
        return True
    expected = list if wire and factory is set else factory
    return factory in (list, dict, set) and type(value) is expected and not value


def record_annotations(cls: Any, *, is_struct: bool) -> dict[str, Any]:
    if is_struct:
        return {f.name: f.type for f in msgspec.structs.fields(cls)}
    origin = get_origin(cls) or cls
    parameters = getattr(origin, "__parameters__", ())
    bindings = dict(zip(parameters, get_args(cls), strict=False))
    return {
        name: substitute(hint, bindings)
        for name, hint in get_type_hints(origin, include_extras=True).items()
    }


def substitute(annotation: Any, bindings: dict[Any, Any]) -> Any:
    """Resolve generic record fields once, retaining Annotated metadata."""
    if isinstance(annotation, typing.TypeVar):
        return bindings.get(annotation, Any)
    origin = get_origin(annotation)
    if origin is None:
        return annotation
    args = tuple(substitute(arg, bindings) for arg in get_args(annotation))
    if origin is Annotated:
        return Annotated[args]
    if origin in (typing.Union, types.UnionType):
        return typing.Union[args]  # noqa: UP007 -- reconstruct a dynamic union at registration
    if hasattr(annotation, "copy_with"):
        return annotation.copy_with(args)
    return origin[args]


def type_info(annotation: Any) -> Any:
    """JSON-schema documentation metadata does not change runtime preparation."""
    info = msgspec.inspect.type_info(annotation)
    while isinstance(info, msgspec.inspect.Metadata):
        info = info.type
    return info


def is_record(value: Any) -> bool:
    return not isinstance(value, type) and (
        is_dataclass(value) or hasattr(type(value), "__attrs_attrs__")
    )

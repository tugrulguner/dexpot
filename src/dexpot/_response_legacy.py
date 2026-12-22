"""Registration-compiled preparation for checked JSON responses.

Preparers own their output containers. The encoder sees only validated public
values; unsupported preparation shapes retain the complete native checked path.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Annotated, Any, NotRequired, Required, get_args, get_origin

import msgspec

from ._response_semantics import (
    make_array_record_preparer,
    make_dynamic_preparer,
    make_fixed_tuple_preparer,
    make_mapping_preparer,
    make_object_record_preparer,
    make_sequence_preparer,
    make_set_preparer,
    make_union_preparer,
    native_scalar,
    primitive_scalar,
    record_annotations,
    type_info,
    visit_defaults,
)

Prepare = Callable[[Any], Any]


def compile_preparer(schema: Any, fallback: Callable[[Any], Prepare]) -> Prepare:
    """Compile field access and scalar validators once per endpoint."""
    memo: dict[Any, Prepare] = {}
    infos: dict[Any, Any] = {}
    defaults_to_check: list[tuple[str, Prepare, Any]] = []
    validating_defaults = False
    deferred_defaults = 0
    builtin_factories = (list, dict, set, frozenset, tuple, bytes, str, int, float, bool)

    def defer_factory(factory: Any) -> bool:
        nonlocal deferred_defaults
        if not validating_defaults or any(factory is builtin for builtin in builtin_factories):
            return False
        deferred_defaults += 1
        return True

    def compile_type(annotation: Any) -> Prepare:
        if get_origin(annotation) in (Required, NotRequired):
            annotation = get_args(annotation)[0]
        if annotation in memo:
            return lambda value: memo[annotation](value)
        info = type_info(annotation)
        infos[annotation] = info
        # Install a recursive reference before compiling child fields.
        memo[annotation] = lambda value: None
        prepare = build(annotation, info)
        memo[annotation] = prepare
        return prepare

    def build(annotation: Any, info: Any) -> Prepare:
        bare = annotation
        while get_origin(bare) in (Annotated, Required, NotRequired):
            bare = get_args(bare)[0]
        if isinstance(info, msgspec.inspect.AnyType):
            return dynamic
        if isinstance(info, msgspec.inspect.UnionType):
            members = tuple((type_info(a), compile_type(a)) for a in get_args(bare))
            return make_union_preparer(annotation, members, dynamic)
        if isinstance(info, msgspec.inspect.DictType):
            key_type, value_type = get_args(bare) or (Any, Any)
            key_prepare, value_prepare = compile_type(key_type), compile_type(value_type)
            return make_mapping_preparer(info, key_prepare, value_prepare, struct_items)
        if isinstance(
            info,
            (
                msgspec.inspect.StructType,
                msgspec.inspect.DataclassType,
                msgspec.inspect.NamedTupleType,
                msgspec.inspect.TypedDictType,
            ),
        ):
            cls = info.cls
            is_struct = isinstance(info, msgspec.inspect.StructType)
            annotations = record_annotations(cls, is_struct=is_struct)
            field_info = info.fields
            fields = tuple(
                (
                    f,
                    compile_type(annotations[f.name]),
                    f.default,
                )
                for f in field_info
            )
            for field, prepare, _ in fields:
                default = field.default
                if default is msgspec.NODEFAULT:
                    if not any(field.default_factory is factory for factory in builtin_factories):
                        continue
                    default = field.default_factory()
                defaults_to_check.append((f"{cls.__name__}.{field.name}", prepare, default))
            omit = cls.__struct_config__.omit_defaults if is_struct else False
            tag = info.tag if is_struct else None
            tag_field = info.tag_field if is_struct else None
            forbid_unknown = (
                info.forbid_unknown_fields
                if is_struct
                else isinstance(info, msgspec.inspect.NamedTupleType)
            )

            if isinstance(info, msgspec.inspect.NamedTupleType) or (is_struct and info.array_like):
                return make_array_record_preparer(
                    fields, tag, forbid_unknown, dynamic, defer_factory
                )

            return make_object_record_preparer(
                cls,
                fields,
                tag=tag,
                tag_field=tag_field,
                omit=omit,
                forbid_unknown=forbid_unknown,
                dynamic=dynamic,
                struct_items=struct_items,
                defer_factory=defer_factory,
            )
        if isinstance(info, (msgspec.inspect.SetType, msgspec.inspect.FrozenSetType)):
            args = get_args(bare)
            child = compile_type(args[0] if args else Any)
            native = fallback(annotation)
            return make_set_preparer(
                info, child, native, lambda: deferred_defaults if validating_defaults else None
            )
        if isinstance(info, (msgspec.inspect.ListType, msgspec.inspect.VarTupleType)):
            args = get_args(bare)
            child = compile_type(args[0] if args else Any)
            return make_sequence_preparer(info, child)
        if isinstance(info, msgspec.inspect.TupleType):
            children = tuple(compile_type(arg) for arg in get_args(bare))
            return make_fixed_tuple_preparer(children)
        if type(info) in (
            msgspec.inspect.IntType,
            msgspec.inspect.FloatType,
            msgspec.inspect.StrType,
            msgspec.inspect.BoolType,
            msgspec.inspect.NoneType,
        ):
            return primitive_scalar(annotation, info)
        if isinstance(
            info,
            (
                msgspec.inspect.BytesType,
                msgspec.inspect.ByteArrayType,
                msgspec.inspect.DateTimeType,
                msgspec.inspect.DateType,
                msgspec.inspect.TimeType,
                msgspec.inspect.TimeDeltaType,
                msgspec.inspect.UUIDType,
                msgspec.inspect.DecimalType,
                msgspec.inspect.EnumType,
                msgspec.inspect.LiteralType,
            ),
        ):
            return native_scalar(annotation, dynamic)
        return fallback(annotation)

    dynamic, struct_items = make_dynamic_preparer()
    prepared = compile_type(schema)
    root_info = infos.get(schema)
    if root_info is None:
        # Preserve rejection of root-only wrappers stripped by compile_type.
        root_info = type_info(schema)
    # Defaults inside a native fallback still belong to the endpoint contract.
    visit_defaults(root_info, compile_type, set())
    validating_defaults = True
    try:
        for name, prepare, default in defaults_to_check:
            try:
                prepare(default)
            except (TypeError, ValueError, msgspec.ValidationError, RecursionError) as exc:
                raise TypeError(f"invalid checked response default for {name}") from exc
    finally:
        validating_defaults = False
    if getattr(sys, "_is_gil_enabled", lambda: True)():
        from ._nested_response import compile_direct

        direct_factory, supported = compile_direct(schema, prepared, infos=infos)
        if supported and direct_factory is not None:
            return direct_factory()
    return prepared

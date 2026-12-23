"""Minimal offline stand-in for pydantic v2. It is NOT pydantic.

Purpose: this machine has no pydantic and no network, so the cv-stitch's own models.py could not be
imported. This shim implements just the parts models.py uses (BaseModel with extra="forbid", Field defaults
and ge/le, Optional / list / dict / Literal / nested models, field_validator, model_validator(mode="after"))
strictly: a str field rejects ints, unknown keys are errors, required fields must be present. It lets the
real models.py run its own validators (date format, bracket balance, unique ids) on the exported file.

Use it only when the real pydantic is missing (tests add it to sys.path last). Re-check with real pydantic:
    python3 -c "import sys; sys.path.insert(0, 'ADJUSTER/src'); from cv_stitch import models; models.load_db('out.yaml')"
"""
from __future__ import annotations

import sys
import typing

__all__ = ["BaseModel", "ConfigDict", "Field", "field_validator", "model_validator", "ValidationError", "VERSION"]
VERSION = "0-shim"
_MISSING = object()


class ValidationError(ValueError):
    pass


def ConfigDict(**kw):
    return dict(kw)


class _FieldInfo:
    def __init__(self, default=_MISSING, default_factory=None, description=None, ge=None, le=None, **_kw):
        self.default, self.default_factory, self.ge, self.le = default, default_factory, ge, le

    def get_default(self):
        if self.default_factory is not None:
            return self.default_factory()
        return self.default


def Field(default=_MISSING, **kw):
    if default is ...:
        default = _MISSING
    return _FieldInfo(default, **kw)


def field_validator(*fields, mode="after"):
    def deco(fn):
        func = fn.__func__ if isinstance(fn, classmethod) else fn
        func.__shim_fields__ = fields
        return classmethod(func)
    return deco


def model_validator(mode="after"):
    def deco(fn):
        fn.__shim_model_validator__ = mode
        return fn
    return deco


def _validate(tp, value, where):
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if tp is typing.Any:
        return value
    if origin is typing.Union:
        if value is None and type(None) in args:
            return None
        errs = []
        for a in args:
            if a is type(None):
                continue
            try:
                return _validate(a, value, where)
            except ValidationError as e:
                errs.append(str(e))
        raise ValidationError("; ".join(errs))
    if origin is typing.Literal:
        if value not in args:
            raise ValidationError(f"{where}: {value!r} not one of {args}")
        return value
    if origin in (list, typing.List):
        if not isinstance(value, list):
            raise ValidationError(f"{where}: expected a list, got {type(value).__name__}")
        return [_validate(args[0], v, f"{where}[{i}]") for i, v in enumerate(value)] if args else value
    if origin in (dict, typing.Dict):
        if not isinstance(value, dict):
            raise ValidationError(f"{where}: expected a mapping")
        return {_validate(args[0], k, where): _validate(args[1], v, f"{where}.{k}") for k, v in value.items()}
    if isinstance(tp, type) and issubclass(tp, BaseModel):
        return tp.model_validate(value, _where=where)
    if tp is str:
        if not isinstance(value, str):
            raise ValidationError(f"{where}: input should be a valid string, got {type(value).__name__} {value!r}")
        return value
    if tp is bool:
        if not isinstance(value, bool):
            raise ValidationError(f"{where}: input should be a valid boolean")
        return value
    if tp is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"{where}: input should be a valid integer")
        return value
    if tp is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(f"{where}: input should be a valid number")
        return float(value)
    raise ValidationError(f"{where}: shim cannot validate type {tp!r}")


class BaseModel:
    model_config: dict = {}

    @classmethod
    def _shim_fields(cls):
        if "_shim_cache" in cls.__dict__:
            return cls.__dict__["_shim_cache"]
        mod = sys.modules[cls.__module__]
        hints = typing.get_type_hints(cls, globalns=vars(mod))
        fields = {}
        for klass in reversed(cls.__mro__):
            for name in getattr(klass, "__annotations__", {}):
                if name.startswith("_") or name == "model_config":
                    continue
                default = klass.__dict__.get(name, _MISSING)
                info = default if isinstance(default, _FieldInfo) else _FieldInfo(default)
                fields[name] = (hints[name], info)
        validators = []
        model_validators = []
        for klass in cls.__mro__:
            for attr in vars(klass).values():
                f = attr.__func__ if isinstance(attr, classmethod) else attr
                if hasattr(f, "__shim_fields__"):
                    validators.append((f.__shim_fields__, f))
                if hasattr(f, "__shim_model_validator__"):
                    model_validators.append(f)
        cache = (fields, validators, model_validators)
        setattr(cls, "_shim_cache", cache)
        return cache

    @classmethod
    def model_validate(cls, data, _where=None):
        where = _where or cls.__name__
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            raise ValidationError(f"{where}: expected a mapping, got {type(data).__name__}")
        fields, validators, model_validators = cls._shim_fields()
        extra = (cls.model_config or {}).get("extra")
        unknown = set(data) - set(fields)
        if unknown and extra == "forbid":
            raise ValidationError(f"{where}: extra inputs are not permitted: {sorted(unknown)}")
        obj = cls.__new__(cls)
        for name, (tp, info) in fields.items():
            if name in data:
                val = _validate(tp, data[name], f"{where}.{name}")
                if info.ge is not None and val < info.ge or info.le is not None and val > info.le:
                    raise ValidationError(f"{where}.{name}: {val} out of range")
            else:
                d = info.get_default()
                if d is _MISSING:
                    raise ValidationError(f"{where}.{name}: field required")
                val = d
            for names, fn in validators:
                if name in names:
                    try:
                        val = fn(cls, val)
                    except ValueError as e:
                        raise ValidationError(f"{where}.{name}: {e}") from e
            object.__setattr__(obj, name, val)
        for fn in model_validators:
            try:
                obj = fn(obj) or obj
            except ValueError as e:
                raise ValidationError(f"{where}: {e}") from e
        return obj

    @classmethod
    def model_json_schema(cls):
        return {"title": cls.__name__, "note": "pydantic shim: no schema"}

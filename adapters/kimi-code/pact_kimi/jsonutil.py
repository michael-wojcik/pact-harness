from __future__ import annotations

import json
import math
from typing import Any


class JsonError(ValueError):
    pass


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise JsonError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _constant(value: str) -> None:
    raise JsonError(f"non-finite JSON number: {value}")


def _float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise JsonError(f"non-finite JSON number: {value}")
    return number


def loads(data: bytes, *, maximum: int) -> Any:
    if len(data) > maximum:
        raise JsonError("JSON document exceeds the configured byte limit")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise JsonError("JSON document is not UTF-8") from exc
    try:
        return json.loads(
            text,
            object_pairs_hook=_object,
            parse_constant=_constant,
            parse_float=_float,
        )
    except (json.JSONDecodeError, RecursionError) as exc:
        raise JsonError("malformed JSON document") from exc


def dumps(value: Any, *, maximum: int) -> bytes:
    try:
        data = json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise JsonError("value is not strict JSON") from exc
    if len(data) > maximum:
        raise JsonError("JSON document exceeds the configured byte limit")
    return data


def object_value(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise JsonError(f"{path} must be an object")
    return value


def exact_keys(
    value: dict[str, Any],
    path: str,
    *,
    required: set[str] | frozenset[str] = frozenset(),
    optional: set[str] | frozenset[str] = frozenset(),
) -> None:
    missing = required - value.keys()
    unknown = value.keys() - required - optional
    if missing:
        raise JsonError(f"{path} missing keys: {sorted(missing)}")
    if unknown:
        raise JsonError(f"{path} has unknown keys: {sorted(unknown)}")


def string(value: Any, path: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value):
        raise JsonError(f"{path} must be a non-empty string")
    if "\x00" in value:
        raise JsonError(f"{path} contains NUL")
    return value


def boolean(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise JsonError(f"{path} must be a boolean")
    return value

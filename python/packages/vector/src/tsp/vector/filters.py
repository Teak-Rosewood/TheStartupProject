"""One metadata filter language for every vector store.

A filter is a dict. ``{"lang": "en"}`` means equals; several keys all must hold; an operator dict
compares one field; ``$and`` / ``$or`` combine filters::

    {"lang": "en", "year": {"$gte": 2020, "$lt": 2024}}
    {"$or": [{"tier": {"$in": ["act", "rule"]}}, {"binding": True}]}
    {"repealed": {"$exists": False}}

Operators: ``$eq $ne $gt $gte $lt $lte $in $nin $exists $and $or``. Values are strings, numbers or
booleans. ``$gt`` and friends compare numbers with numbers and strings with strings, and never match
a field of another type. ``$ne`` and ``$nin`` match only chunks that have the field. Field names are
plain (letters, digits, underscore): no nested paths. ``$not`` does not exist, because S3 Vectors
cannot express it; use the opposite operator.

``validate`` checks a filter, ``to_pg`` and ``to_s3`` translate it, and ``matches`` is the reference
implementation the contract tests compare both stores to.
"""

from __future__ import annotations

import json
import re
from typing import Any

MAX_DEPTH = 4
MAX_CONDITIONS = 50
MAX_IN = 100
_FIELD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_COMPARE = {"$gt": ">", "$gte": ">=", "$lt": "<", "$lte": "<="}
_OPS = {"$eq", "$ne", "$in", "$nin", "$exists", *_COMPARE}


class FilterError(ValueError):
    """The filter is malformed or uses something the language does not have."""


def _scalar(v: Any) -> bool:
    return isinstance(v, str | int | float | bool) and v == v  # NaN is neither


def _walk(flt: Any, depth: int, count: list[int]) -> list[tuple[str, str, Any]]:
    """Validate and flatten one level into ``(kind, field_or_op, value)`` conditions."""
    if not isinstance(flt, dict):
        raise FilterError("a filter is an object")
    if depth > MAX_DEPTH:
        raise FilterError(f"filters nest at most {MAX_DEPTH} deep")
    out: list[tuple[str, str, Any]] = []
    for key, val in flt.items():
        if key in ("$and", "$or"):
            if not isinstance(val, list) or not val:
                raise FilterError(f"{key} needs a non-empty list of filters")
            for sub in val:
                _walk(sub, depth + 1, count)
            out.append(("group", key, val))
            continue
        if key.startswith("$"):
            raise FilterError(f"unknown operator {key}")
        if not isinstance(key, str) or not _FIELD.match(key):
            raise FilterError(f"bad field name {key!r}")
        ops = val if isinstance(val, dict) else {"$eq": val}
        if not ops:
            raise FilterError(f"empty condition on {key}")
        for op, arg in ops.items():
            count[0] += 1
            if count[0] > MAX_CONDITIONS:
                raise FilterError(f"a filter has at most {MAX_CONDITIONS} conditions")
            if op not in _OPS:
                raise FilterError(f"unknown operator {op}")
            if op in ("$in", "$nin"):
                if not isinstance(arg, list) or not arg or len(arg) > MAX_IN:
                    raise FilterError(f"{op} needs a list of 1 to {MAX_IN} values")
                if not all(_scalar(a) for a in arg):
                    raise FilterError(f"{op} values must be strings, numbers or booleans")
            elif op == "$exists":
                if not isinstance(arg, bool):
                    raise FilterError("$exists takes true or false")
            elif not _scalar(arg):
                raise FilterError(f"{op} takes a string, number or boolean")
            elif op in _COMPARE and isinstance(arg, bool):
                raise FilterError(f"{op} compares numbers or strings, not booleans")
            out.append(("cond", key, (op, arg)))
    return out


def validate(flt: dict[str, Any] | None) -> None:
    """Raise ``FilterError`` unless ``flt`` is a well-formed filter (``None`` and ``{}`` are)."""
    if flt is not None and flt != {}:
        _walk(flt, 1, [0])


def _kind(v: Any) -> str:
    return "bool" if isinstance(v, bool) else "num" if isinstance(v, int | float) else "str"


def _cond_matches(meta: dict[str, Any], field: str, op: str, arg: Any) -> bool:
    if op == "$exists":
        return (field in meta) is arg
    if field not in meta:
        return False
    have = meta[field]
    if op in ("$eq", "$ne", "$in", "$nin"):
        same = lambda a: _kind(a) == _kind(have) and a == have  # noqa: E731
        if op == "$eq":
            return same(arg)
        if op == "$ne":
            return not same(arg)
        hit = any(same(a) for a in arg)
        return hit if op == "$in" else not hit
    if _kind(have) != _kind(arg) or _kind(have) == "bool":
        return False
    return bool(
        {"$gt": have > arg, "$gte": have >= arg, "$lt": have < arg, "$lte": have <= arg}[op]
    )


def matches(flt: dict[str, Any] | None, meta: dict[str, Any]) -> bool:
    """Whether ``meta`` satisfies ``flt``: the reference semantics for every store."""
    if not flt:
        return True
    validate(flt)
    for key, val in flt.items():
        if key == "$and":
            ok = all(matches(f, meta) for f in val)
        elif key == "$or":
            ok = any(matches(f, meta) for f in val)
        else:
            ops = val if isinstance(val, dict) else {"$eq": val}
            ok = all(_cond_matches(meta, key, op, arg) for op, arg in ops.items())
        if not ok:
            return False
    return True


def to_s3(flt: dict[str, Any] | None) -> dict[str, Any] | None:
    """The S3 Vectors ``filter`` for ``flt``, or ``None`` when it filters nothing."""
    if not flt:
        return None
    validate(flt)
    parts: list[dict[str, Any]] = []
    for key, val in flt.items():
        if key in ("$and", "$or"):
            subs = [s for s in (to_s3(f) for f in val) if s]
            if key == "$or" and len(subs) != len(val):
                return None  # an empty branch matches everything
            if subs:
                parts.append(subs[0] if len(subs) == 1 else {key: subs})
            continue
        ops = val if isinstance(val, dict) else {"$eq": val}
        for op, arg in ops.items():
            cond: dict[str, Any] = {key: {op: arg}}
            if op in ("$ne", "$nin"):  # only chunks that have the field, as everywhere else
                cond = {"$and": [{key: {"$exists": True}}, cond]}
            parts.append(cond)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"$and": parts}


def to_pg(flt: dict[str, Any] | None, column: str = "metadata") -> tuple[str, dict[str, Any]]:
    """A SQL condition over the jsonb ``column`` and its bind parameters (``f0``, ``f1``...).

    Returns ``("", {})`` when ``flt`` filters nothing; otherwise the text starts with `` AND ``.
    """
    if not flt:
        return "", {}
    validate(flt)
    params: dict[str, Any] = {}

    def jbind(value: Any) -> str:
        name = f"f{len(params)}"
        params[name] = json.dumps(value)
        return f"CAST(:{name} AS jsonb)"

    def one(field: str, op: str, arg: Any) -> str:
        col = f"{column}->'{field}'"  # field names are validated: letters, digits, underscore
        if op == "$exists":
            return (
                f"jsonb_exists({column}, '{field}')"
                if arg
                else f"NOT jsonb_exists({column}, '{field}')"
            )
        if op == "$eq":
            return f"{col} = {jbind(arg)}"
        if op == "$ne":
            return f"({col} IS NOT NULL AND {col} <> {jbind(arg)})"
        if op in ("$in", "$nin"):
            inside = f"{col} IN (SELECT jsonb_array_elements({jbind(arg)}))"
            return inside if op == "$in" else f"({col} IS NOT NULL AND NOT ({inside}))"
        name = f"f{len(params)}"
        params[name] = arg
        if isinstance(arg, str):
            test, value = (
                "string",
                f'({column}->>\'{field}\') COLLATE "C" {_COMPARE[op]} CAST(:{name} AS text) COLLATE "C"',
            )
        else:
            test, value = (
                "number",
                f"({column}->>'{field}')::numeric {_COMPARE[op]} CAST(:{name} AS numeric)",
            )
        return f"CASE WHEN jsonb_typeof({col}) = '{test}' THEN {value} ELSE false END"

    def build(f: dict[str, Any]) -> str:
        terms: list[str] = []
        for key, val in f.items():
            if key in ("$and", "$or"):
                joiner = " AND " if key == "$and" else " OR "
                terms.append("(" + joiner.join(build(s) for s in val) + ")")
            else:
                ops = val if isinstance(val, dict) else {"$eq": val}
                terms.extend(one(key, op, arg) for op, arg in ops.items())
        return "(" + " AND ".join(terms) + ")" if terms else "TRUE"

    return f" AND {build(flt)}", params

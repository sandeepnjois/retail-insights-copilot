"""Contract rules the copilot applies around every model call, whatever the endpoint is.

* registration: a `ric-model/v1` descriptor becomes registry fields (name, kind, input JSON Schema, scope input,
  examples, version); the schema must itself be a valid JSON Schema for an object.
* inputs: every call is validated against the registered input schema *before* it leaves the copilot.
* data scope: the model's scope input (the input that takes scope unit ids) is filled with the user's units when the
  agent leaves it out, and a value outside the user's access is refused. The model never sees a unit the user can't.
"""

from __future__ import annotations

import re
from typing import Any

import jsonschema
from jsonschema.validators import validator_for

KINDS = ("forecast", "simulation", "other")
KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,59}$")


class ContractError(ValueError):
    """Registration or inputs that break the contract (shown to the admin / returned to the agent)."""


class ScopeError(PermissionError):
    """Inputs that reach outside the user's data access."""


def check_schema(schema: Any) -> dict:
    if not isinstance(schema, dict) or not schema:
        raise ContractError("The input schema must be a JSON Schema object.")
    if schema.get("type") != "object":
        raise ContractError('The input schema must describe an object ("type": "object") of named inputs.')
    try:
        validator_for(schema).check_schema(schema)
    except jsonschema.SchemaError as e:
        raise ContractError(f"The input schema is not valid JSON Schema: {e.message}") from e
    return schema


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "model"


def from_descriptor(d: dict) -> dict:
    """Registry fields from a ric-model/v1 descriptor (the admin can still edit name, description, examples)."""
    key = str(d.get("key") or slug(str(d.get("name") or "")))
    if not KEY.match(key):
        raise ContractError(f"The descriptor's key '{key}' must be lowercase letters, digits, '-' or '_'.")
    kind = d.get("kind") if d.get("kind") in KINDS else "other"
    schema = check_schema(d.get("inputs"))
    scope = d.get("scope_input")
    if scope and scope not in (schema.get("properties") or {}):
        raise ContractError(f"The descriptor's scope_input '{scope}' is not one of its inputs.")
    return {"model_key": key, "name": str(d.get("name") or key)[:120],
            "description": " ".join(str(d.get("description") or "").split()), "kind": kind,
            "input_schema": schema, "scope_input": scope or None,
            "examples": [str(x)[:300] for x in d.get("examples") or []][:10],
            "model_version": str(d.get("version") or "")[:60] or None, "descriptor": d}


def prepare_inputs(model: dict, inputs: Any, scope_ids: list[str] | tuple[str, ...]) -> dict:
    """The inputs to send: scope filled / checked, validated against the registered schema."""
    if inputs is None:
        inputs = {}
    if not isinstance(inputs, dict):
        raise ContractError("inputs must be an object of the model's named inputs.")
    inputs = dict(inputs)
    scope_key = model.get("scope_input")
    if scope_key:
        if not scope_ids:
            raise ScopeError("You have no data access, so this model can't be run for you.")
        asked = inputs.get(scope_key)
        if asked in (None, "", []):
            inputs[scope_key] = list(scope_ids)
        else:
            asked = [asked] if isinstance(asked, str) else asked
            if not isinstance(asked, list):
                raise ContractError(f"{scope_key} must be a list of ids.")
            if outside := [s for s in asked if s not in scope_ids]:
                raise ScopeError(f"{', '.join(map(str, outside))} is outside your data access "
                                 f"({', '.join(scope_ids)}).")
            inputs[scope_key] = list(dict.fromkeys(asked))
    schema = model.get("input_schema") or {}
    v = validator_for(schema)(schema)
    if errors := sorted(v.iter_errors(inputs), key=lambda e: list(e.path)):
        e = errors[0]
        where = ".".join(map(str, e.path))
        raise ContractError(f"Invalid input{' ' + where if where else ''}: {e.message}")
    return inputs


def schema_brief(schema: dict) -> list[str]:
    """One line per input for prompts: `name (type, range/choices, default): description`."""
    lines = []
    required = set(schema.get("required") or [])
    for name, p in (schema.get("properties") or {}).items():
        bits = [p.get("type", "any") if not isinstance(p.get("type"), list) else "/".join(p["type"])]
        if "enum" in p:
            bits.append("one of " + ", ".join(map(str, p["enum"])))
        if "minimum" in p or "maximum" in p:
            bits.append(f"{p.get('minimum', '')}..{p.get('maximum', '')}")
        if "default" in p:
            bits.append(f"default {p['default']}")
        if name in required:
            bits.append("required")
        lines.append(f"{name} ({', '.join(bits)}): {p.get('description', '')}".rstrip(": "))
    return lines

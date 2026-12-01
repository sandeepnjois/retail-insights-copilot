"""Model registry: the admin API. Every route requires the platform_admin role.

  GET    /api/admin/models                  registered models + usage, the personas, protocols and secret names
  POST   /api/admin/models/discover         read an endpoint (or a host's /models catalog) before registering
  POST   /api/admin/models                  register a model (descriptor fetched from the endpoint for ric-model/v1)
  GET    /api/admin/models/{id}             one model: registration, model card, change log, recent runs
  PATCH  /api/admin/models/{id}             edit the registration (name, description, examples, endpoint, auth, ...)
  POST   /api/admin/models/{id}/refresh     re-read the descriptor (input schema, version, model card)
  POST   /api/admin/models/{id}/health      health check now
  POST   /api/admin/models/{id}/enabled     {enabled}: switch on (needs an input schema and a passing health check) / off
  PUT    /api/admin/models/{id}/personas    {personas}: which personas may use it (none = nobody)
  POST   /api/admin/models/{id}/test        run it with inputs under a chosen data scope (not recorded as usage)
  DELETE /api/admin/models/{id}             remove the registration (runs stay in the tool-call audit)
"""

from __future__ import annotations

import os
import uuid
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from retail_insights_copilot.admin.router import Admin
from retail_insights_copilot.predictive.clients import CONTRACT, PROTOCOLS, SECRET_REF, ModelError, client_for
from retail_insights_copilot.predictive.contract import (KEY, KINDS, ContractError, ScopeError, check_schema,
                                                         from_descriptor, prepare_inputs)
from retail_insights_copilot.predictive.repository import ModelRegistry

router = APIRouter(prefix="/api/admin/models", tags=["admin"])
Protocol = Literal["ric-model/v1", "mlflow-invocations"]
Kind = Literal["forecast", "simulation", "other"]


def reg(request: Request) -> ModelRegistry:
    return request.app.state.models


class Endpoint(BaseModel):
    endpoint_url: str = Field(min_length=8, max_length=500, pattern=r"^https?://")
    protocol: Protocol = CONTRACT
    auth_secret_ref: str | None = Field(default=None, max_length=80)
    timeout_ms: int = Field(default=20000, ge=1000, le=120000)


class Registration(Endpoint):
    model_key: str | None = Field(default=None, max_length=60)
    name: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    kind: Kind | None = None
    examples: list[str] | None = Field(default=None, max_length=10)
    input_schema: dict[str, Any] | None = None
    scope_input: str | None = Field(default=None, max_length=60)
    personas: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = False


class Patch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=4000)
    kind: Kind | None = None
    examples: list[str] | None = Field(default=None, max_length=10)
    endpoint_url: str | None = Field(default=None, min_length=8, max_length=500, pattern=r"^https?://")
    auth_secret_ref: str | None = Field(default=None, max_length=80)
    timeout_ms: int | None = Field(default=None, ge=1000, le=120000)
    input_schema: dict[str, Any] | None = None
    scope_input: str | None = Field(default=None, max_length=60)


class EnabledBody(BaseModel):
    enabled: bool


class PersonasBody(BaseModel):
    personas: list[str] = Field(default_factory=list, max_length=20)


class TestBody(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    stores: list[str] = Field(default_factory=list, max_length=200)


def _secret_ref(ref: str | None) -> str | None:
    ref = (ref or "").strip() or None
    if ref and not SECRET_REF.match(ref):
        raise HTTPException(422, "The token must come from an environment variable named MODEL_* (e.g. MODEL_HOST_TOKEN).")
    return ref


async def _tenant(request: Request, admin: dict) -> str:
    return await reg(request).tenant_of(admin["user_id"])


async def _existing(request: Request, admin: dict, model_id: str) -> tuple[str, dict]:
    try:
        model_id = str(uuid.UUID(model_id))
    except ValueError as e:
        raise HTTPException(404, "Model not found.") from e
    tenant = await _tenant(request, admin)
    m = await reg(request).get(tenant, model_id)
    if not m:
        raise HTTPException(404, "Model not found.")
    return tenant, m


async def _personas(request: Request, tenant: str, codes: list[str]) -> list[str]:
    known = {p["persona_code"] for p in await reg(request).personas(tenant)}
    if bad := [c for c in codes if c not in known]:
        raise HTTPException(422, f"Unknown persona: {', '.join(bad)}.")
    return list(dict.fromkeys(codes))


async def _check_health(request: Request, model: dict) -> dict:
    try:
        h = await client_for(model).health()
    except ModelError as e:
        await reg(request).record_health(model["model_id"], "error", None, str(e), None)
        return {"status": "error", "error": str(e)}
    await reg(request).record_health(model["model_id"], h.status, h.latency_ms, h.error, h.version)
    return {"status": h.status, "latency_ms": h.latency_ms, "version": h.version, "error": h.error}


@router.get("")
async def list_models(request: Request, admin: Admin) -> dict:
    tenant = await _tenant(request, admin)
    return {"items": await reg(request).list(tenant), "personas": await reg(request).personas(tenant),
            "protocols": list(PROTOCOLS), "kinds": list(KINDS),
            "secret_refs": sorted(k for k in os.environ if SECRET_REF.match(k))}


@router.post("/discover")
async def discover(request: Request, admin: Admin, body: Endpoint) -> dict:
    """What the endpoint says about itself. A host catalog ({"models": [...]}) lists every model it serves."""
    ep = {**body.model_dump(), "auth_secret_ref": _secret_ref(body.auth_secret_ref)}
    if body.protocol != CONTRACT:
        try:
            h = await client_for(ep).health()
        except ModelError as e:
            raise HTTPException(502, str(e)) from e
        return {"models": [], "health": h.__dict__,
                "note": "This protocol has no descriptor: enter the name, kind and input schema yourself."}
    client = client_for(ep)
    try:
        raw = await client.http.call("GET", "")
    except ModelError as e:
        raise HTTPException(502, f"Could not read the endpoint: {e}") from e
    found = raw.get("models") if isinstance(raw, dict) and isinstance(raw.get("models"), list) else [raw]
    tenant = await _tenant(request, admin)
    registered = {m["model_key"]: m["model_id"] for m in await reg(request).list(tenant)}
    out, errors = [], []
    for d in found:
        try:
            if not isinstance(d, dict) or d.get("contract") != CONTRACT:
                raise ContractError(f"not a {CONTRACT} descriptor")
            f = from_descriptor(d)
        except ContractError as e:
            errors.append(f"{(d or {}).get('key') or (d or {}).get('name') or 'model'}: {e}")
            continue
        out.append({**{k: v for k, v in f.items() if k != "descriptor"},
                    "endpoint_url": d.get("endpoint") or body.endpoint_url, "training": d.get("training"),
                    "limitations": d.get("limitations") or [], "registered_id": registered.get(f["model_key"])})
    if not out:
        raise HTTPException(422, "No usable model at this URL. " + "; ".join(errors))
    return {"models": out, "errors": errors}


@router.post("", status_code=201)
async def register(request: Request, admin: Admin, body: Registration) -> dict:
    tenant = await _tenant(request, admin)
    personas = await _personas(request, tenant, body.personas)
    ep = {"endpoint_url": body.endpoint_url.rstrip("/"), "protocol": body.protocol,
          "auth_secret_ref": _secret_ref(body.auth_secret_ref), "timeout_ms": body.timeout_ms}
    try:
        if body.protocol == CONTRACT:   # self-describing: the endpoint is the source of the contract, not the form
            desc = await client_for(ep).describe()
            fields = from_descriptor(desc)
        else:
            if not (body.model_key and body.name and body.kind and body.input_schema):
                raise ContractError("For this protocol give the model key, name, kind and input schema.")
            fields = {"model_key": body.model_key, "name": body.name, "kind": body.kind,
                      "description": body.description or "", "input_schema": check_schema(body.input_schema),
                      "scope_input": body.scope_input or None, "examples": body.examples or [],
                      "model_version": None, "descriptor": None}
            if fields["scope_input"] and fields["scope_input"] not in body.input_schema.get("properties", {}):
                raise ContractError(f"scope input '{fields['scope_input']}' is not one of the schema's inputs.")
        if not KEY.match(fields["model_key"]):
            raise ContractError("The model key must be lowercase letters, digits, '-' or '_'.")
    except ModelError as e:
        raise HTTPException(502, f"Could not read the endpoint: {e}") from e
    except ContractError as e:
        raise HTTPException(422, str(e)) from e
    for k in ("name", "description", "examples"):           # admin wording wins over the model card's
        if getattr(body, k):
            fields[k] = getattr(body, k)
    if any(m["model_key"] == fields["model_key"] for m in await reg(request).list(tenant)):
        raise HTTPException(409, f"A model with key '{fields['model_key']}' is already registered.")
    mid = await reg(request).create(tenant, {**fields, **ep}, personas, False, admin["user_id"])
    model = await reg(request).get(tenant, mid)
    health = await _check_health(request, model)
    if body.enabled and health["status"] == "ok":
        await reg(request).set_enabled(mid, True, admin["user_id"])
    return {"model_id": mid, "health": health, "enabled": body.enabled and health["status"] == "ok"}


@router.get("/{model_id}")
async def get_model(request: Request, admin: Admin, model_id: str) -> dict:
    _, m = await _existing(request, admin, model_id)
    m["events"] = await reg(request).events(m["model_id"])
    m["recent_runs"] = await reg(request).recent_runs(m["model_key"])
    return m


@router.patch("/{model_id}")
async def edit(request: Request, admin: Admin, model_id: str, body: Patch) -> dict:
    _, m = await _existing(request, admin, model_id)
    fields = body.model_dump(exclude_unset=True)
    if "auth_secret_ref" in fields:
        fields["auth_secret_ref"] = _secret_ref(fields["auth_secret_ref"])
    if "endpoint_url" in fields:
        fields["endpoint_url"] = fields["endpoint_url"].rstrip("/")
    try:
        if "input_schema" in fields:
            if m["protocol"] == CONTRACT:
                raise ContractError("This model describes its own inputs: use Refresh to re-read them.")
            check_schema(fields["input_schema"])
        schema = fields.get("input_schema") or m["input_schema"]
        if fields.get("scope_input") and fields["scope_input"] not in (schema.get("properties") or {}):
            raise ContractError(f"scope input '{fields['scope_input']}' is not one of the schema's inputs.")
    except ContractError as e:
        raise HTTPException(422, str(e)) from e
    await reg(request).update(m["model_id"], fields, admin["user_id"])
    return {"updated": sorted(fields)}


@router.post("/{model_id}/refresh")
async def refresh(request: Request, admin: Admin, model_id: str) -> dict:
    tenant, m = await _existing(request, admin, model_id)
    if m["protocol"] != CONTRACT:
        raise HTTPException(409, "Only ric-model/v1 endpoints describe themselves.")
    try:
        f = from_descriptor(await client_for(m).describe())
    except ModelError as e:
        raise HTTPException(502, f"Could not read the endpoint: {e}") from e
    except ContractError as e:
        raise HTTPException(422, str(e)) from e
    if f["model_key"] != m["model_key"]:
        raise HTTPException(409, f"The endpoint now serves '{f['model_key']}', not '{m['model_key']}'. Register it "
                                 "as a new model instead.")
    changed = {k: f[k] for k in ("input_schema", "scope_input", "model_version", "descriptor", "kind")}
    await reg(request).update(m["model_id"], changed, admin["user_id"], action="refreshed")
    return {"version": f["model_version"], "previous_version": m["model_version"],
            "schema_changed": f["input_schema"] != m["input_schema"]}


@router.post("/{model_id}/health")
async def health(request: Request, admin: Admin, model_id: str) -> dict:
    _, m = await _existing(request, admin, model_id)
    return await _check_health(request, m)


@router.post("/{model_id}/enabled")
async def set_enabled(request: Request, admin: Admin, model_id: str, body: EnabledBody) -> dict:
    _, m = await _existing(request, admin, model_id)
    if body.enabled:
        if not m["input_schema"]:
            raise HTTPException(422, "Add an input schema before enabling the model.")
        h = await _check_health(request, m)
        if h["status"] != "ok":
            raise HTTPException(409, f"The endpoint failed its health check, so the model stays off: {h.get('error')}")
    await reg(request).set_enabled(m["model_id"], body.enabled, admin["user_id"])
    return {"enabled": body.enabled}


@router.put("/{model_id}/personas")
async def set_personas(request: Request, admin: Admin, model_id: str, body: PersonasBody) -> dict:
    tenant, m = await _existing(request, admin, model_id)
    personas = await _personas(request, tenant, body.personas)
    await reg(request).set_personas(tenant, m["model_id"], personas, admin["user_id"])
    return {"personas": personas}


@router.post("/{model_id}/test")
async def test(request: Request, admin: Admin, model_id: str, body: TestBody) -> dict:
    """Run the model as an agent would, under the given stores (default: every store of the tenant)."""
    _, m = await _existing(request, admin, model_id)
    async with request.app.state.pool.connection() as conn:
        rows = await (await conn.execute("SELECT store_id FROM tenant.dim_store ORDER BY store_id")).fetchall()
    all_stores = [r["store_id"] for r in rows]
    stores = [s for s in body.stores if s in all_stores] or all_stores
    try:
        inputs = prepare_inputs(m, body.inputs, stores)
        res = await client_for(m).predict(inputs, f"admin-test-{uuid.uuid4().hex[:8]}")
    except (ContractError, ScopeError) as e:
        raise HTTPException(422, str(e)) from e
    except ModelError as e:
        raise HTTPException(502 if e.status is None or e.status >= 500 else 422, str(e)) from e
    return {"inputs": inputs, **res.__dict__}


@router.delete("/{model_id}", status_code=204)
async def delete(request: Request, admin: Admin, model_id: str) -> None:
    _, m = await _existing(request, admin, model_id)
    await reg(request).delete(m["model_id"])

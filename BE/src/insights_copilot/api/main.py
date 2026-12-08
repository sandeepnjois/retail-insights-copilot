"""Chat API (FastAPI). REST for sessions and history, Server-Sent Events for live turns.

Auth: password sign-in with a server-side session in an HttpOnly cookie (accounts/). Every route resolves
the caller through `current_user`; swap it for OIDC/JWT validation (SSO) and nothing else changes.
Each user has a daily credit allowance (accounts/credits.py); /api/me reports what is left.

Run:  uv run uvicorn insights_copilot.api.main:app --port 8010
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import yaml
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_mcp_adapters.client import MultiServerMCPClient
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from insights_copilot import observability as obs
from insights_copilot.accounts.credits import CreditService
from insights_copilot.accounts.preferences import PreferenceRepository, fingerprint
from insights_copilot.accounts.repository import AccountRepository
from insights_copilot.accounts.router import COOKIE
from insights_copilot.accounts.router import router as auth_router
from insights_copilot.accounts.settings_router import router as settings_router
from insights_copilot.admin.repository import AdminRepository
from insights_copilot.admin.router import router as admin_router
from insights_copilot.api.guide import router as guide_router
from insights_copilot.alerts.router import router as alerts_router
from insights_copilot.alerts.service import AlertService
from insights_copilot.api.voice import router as voice_router
from insights_copilot.api.voice_live import router as voice_live_router
from insights_copilot.chat.answer_cache import AnswerCache
from insights_copilot.chat.assist import vocabulary
from insights_copilot.chat.context_cache import ConversationContext
from insights_copilot.chat.repository import ChatRepository
from insights_copilot.chat.service import ChatService, TurnRejected
from insights_copilot.config import settings
from insights_copilot.copilot.a2a_client import AgentDirectory
from insights_copilot.copilot.orchestrator import Copilot
from insights_copilot.db import open_pool
from insights_copilot.diagnostics.repository import TreeRegistry
from insights_copilot.diagnostics.router import router as trees_router
from insights_copilot.outputs.repository import OutputRepository
from insights_copilot.outputs.router import router as outputs_router
from insights_copilot.predictive.repository import ModelRegistry
from insights_copilot.predictive.router import router as models_router
from insights_copilot.prompts.session import SessionContextStore
from insights_copilot.security.scope import internal_headers
from insights_copilot.uploads import storage
from insights_copilot.uploads.ingest import Ingestor
from insights_copilot.uploads.repository import UploadRepository
from insights_copilot.uploads.router import router as uploads_router
from insights_copilot.usecase import usecase
from insights_copilot.verified.repository import VerifiedQueryRepository
from insights_copilot.verified.router import router as verified_router

logging.basicConfig(level=logging.INFO, format="[api] %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = settings()
    obs.init_tracing("api")
    pool = await open_pool("admin", "copilot-api", max_size=10)
    redis = Redis.from_url(s.redis_url, decode_responses=True)
    directory = AgentDirectory(s.a2a_agent_urls)
    repo = ChatRepository(pool)
    context = ConversationContext(redis, pool)
    uploads = UploadRepository(pool)
    sessions = SessionContextStore(redis, pool)
    app.state.sessions = sessions
    app.state.repo, app.state.context, app.state.directory, app.state.redis, app.state.pool = (
        repo, context, directory, redis, pool)
    app.state.uploads, app.state.ingestor = uploads, Ingestor(uploads)
    app.state.accounts, app.state.credits = AccountRepository(pool), CreditService(pool)
    app.state.answer_cache = AnswerCache(pool)
    app.state.outputs = OutputRepository(pool)
    app.state.models = ModelRegistry(pool)          # predictive models registered by admins (forecasts, what-ifs)
    app.state.trees = TreeRegistry(pool)            # KPI driver trees (diagnosis blueprints) managed by admins
    app.state.preferences = PreferenceRepository(pool)   # user settings: prompts, voice, answer cache, UI
    # alerts: rules set in chat or the form, checked by the scheduler process (alerts/worker.py); the chat tools,
    # "check now" and the first check of a new alert run here
    app.state.alerts = AlertService(pool)
    copilot = Copilot(directory, redis=redis, models=app.state.models.available_for_user,
                      trees=app.state.trees.available_for_user, kpis=repo.kpi_definitions,
                      alerts=app.state.alerts if s.alerts_enabled else None)
    app.state.chat = ChatService(repo, context, copilot, uploads, sessions, app.state.credits, app.state.answer_cache)
    try:
        await asyncio.to_thread(storage.ensure_bucket)
        await app.state.ingestor.resume_pending()
    except Exception as e:  # noqa: BLE001 - chat works without uploads; upload calls report the error
        log.warning("object store unavailable at %s: %s", s.s3_endpoint, e)
    app.state.admin_repo = AdminRepository(pool)
    app.state.verified = VerifiedQueryRepository(pool)
    # least-privilege role (RLS applies) for admin test runs of verified queries
    app.state.agent_pool = await open_pool("agent", "copilot-api-agent", max_size=2)
    app.state.current_user = current_user
    try:
        yield
    finally:
        await directory.close()
        await app.state.agent_pool.close()
        await redis.aclose()
        await pool.close()


app = FastAPI(title="Insights Copilot API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Voice-Parts"])
app.include_router(auth_router)
app.include_router(voice_router)
app.include_router(voice_live_router)
app.include_router(admin_router)
app.include_router(verified_router)
app.include_router(models_router)
app.include_router(trees_router)
app.include_router(settings_router)
app.include_router(alerts_router)
app.include_router(uploads_router)
app.include_router(outputs_router)
app.include_router(guide_router)


def repo(request: Request) -> ChatRepository:
    return request.app.state.repo


async def current_user(request: Request) -> dict:
    """The signed-in user, from the session cookie (401 when there is none or it expired)."""
    session = await request.app.state.accounts.resolve(request.cookies.get(COOKIE, ""))
    user = await request.app.state.repo.get_user(session["username"]) if session else None
    if not user:
        raise HTTPException(401, "Please sign in.")
    user["metered"] = session["metered"]          # False only for local scripts (chat_cli, eval runs)
    # what in the user's settings changes an answer's text: part of the answer-cache key (empty = defaults)
    prefs = await request.app.state.preferences.get(user["user_id"])
    user["prefs_fingerprint"] = fingerprint(prefs)
    user["chat_model"] = prefs.chat_model            # Settings > Answers: the model this person answers with
    return user


User = Annotated[dict, Depends(current_user)]


# -- health / identity ----------------------------------------------------------------------
@app.get("/api/usecase")
async def usecase_ui() -> dict:
    """What the web app shows before and after sign-in, from the use-case pack: product and organisation names, the
    pack's words (scope unit, period, knowledge), labels, theme and persona order. Public: no secrets in it."""
    uc = usecase()
    try:
        seed = yaml.safe_load(uc.file("seed", "personas.yaml").read_text()) or {}
    except OSError:
        seed = {}
    return {**uc.ui, "personas": [p["persona_code"] for p in seed.get("personas") or []],
            "agents": {k: c["name"] for k in uc.raw.get("agents", {}) if (c := uc.card(k)).get("name")}}


@app.get("/api/health")
async def health(request: Request) -> dict:
    out = {}
    try:
        async with request.app.state.pool.connection() as conn:
            await conn.execute("SELECT 1")
        out["postgres"] = "ok"
    except Exception as e:  # noqa: BLE001
        out["postgres"] = f"error: {e}"
    try:
        out["redis"] = "ok" if await request.app.state.redis.ping() else "error"
    except Exception as e:  # noqa: BLE001
        out["redis"] = f"error: {e}"
    out["object_store"] = "ok" if await asyncio.to_thread(storage.healthy) else "error"
    agents = await request.app.state.directory.all()
    out["a2a_agents"] = {a.key: a.card.name for a in agents}
    out["tracing"] = "mlflow" if obs.enabled() else "off"
    out["status"] = "ok" if out["postgres"] == out["redis"] == "ok" and len(agents) == len(settings().a2a_agent_urls) else "degraded"
    return out


def _need_persona(user: dict) -> None:
    """An account that hasn't picked a profile yet has no persona and no data scope."""
    if not user.get("default_persona"):
        raise HTTPException(409, "Choose a profile first.")


async def _me(request: Request, user: dict, ctx: dict) -> dict:
    persona = user["default_persona"]
    return {**{k: v for k, v in user.items() if k not in ("tenant_id", "metered")},
            "credits": (await request.app.state.credits.balance(user["user_id"])).to_dict(),
            "pinned_kpis": await repo(request).pinned_kpis(user["user_id"], persona),
            "suggestions": ctx.get("starter_questions", [])}


@app.post("/api/session")
async def start_session(request: Request, user: User) -> dict:
    """Sign-in: build the user's session context (the prompt variables every agent is filled with: use-case
    profile + persona + data scope + KPIs + knowledge sources) and keep it in Redis with a TTL. Chat turns read
    it from there; an expired key is rebuilt on the next turn. Returns the same body as GET /api/me."""
    _need_persona(user)
    ctx = await request.app.state.sessions.warm(user, user["default_persona"])
    return await _me(request, user, ctx)


@app.delete("/api/session", status_code=204)
async def end_session(request: Request, user: User) -> None:
    """Sign-out: drop the user's session context from Redis."""
    await request.app.state.sessions.clear(user["user_id"])


@app.get("/api/session/context")
async def session_context(request: Request, user: User) -> dict:
    """Debug view of the session context: the prompt variables the next turn will use."""
    ctx, source = await request.app.state.sessions.get(user, user["default_persona"])
    ttl = await request.app.state.redis.ttl(SessionContextStore.key(user["user_id"], user["default_persona"]))
    return {"source": source, "ttl_seconds": ttl, **ctx}


@app.get("/api/me")
async def me(request: Request, user: User) -> dict:
    _need_persona(user)
    ctx, _ = await request.app.state.sessions.get(user, user["default_persona"])
    return await _me(request, user, ctx)


@app.get("/api/agents")
async def agents(request: Request, user: User) -> dict[str, str]:
    """Display names of the specialist agents, from their Agent Cards (the use-case profile can rename them):
    the one place the UI takes agent names from."""
    return {a.key: a.card.name for a in await request.app.state.directory.all()}


@app.get("/api/me/credits")
async def my_credits(request: Request, user: User) -> dict:
    """Today's credit balance: used, remaining, and when it resets (the user's local midnight)."""
    return (await request.app.state.credits.balance(user["user_id"])).to_dict()


@app.get("/api/me/kpi-definitions")
async def my_kpi_definitions(request: Request, user: User) -> list[dict]:
    """Help panel: the user's KPIs with definitions, formulas and targets."""
    return await repo(request).kpi_definitions(user["user_id"], user["default_persona"])


@app.get("/api/me/models")
async def my_models(user: User) -> dict:
    """The chat models the user can pick for a message (CHAT_MODELS + LLM_MODEL_ID, the default, first)."""
    from insights_copilot.llm import chat_models
    models = chat_models()
    return {"models": models, "default": next(m["id"] for m in models if m["default"])}


@app.get("/api/me/autocomplete")
async def my_autocomplete(request: Request, user: User) -> dict:
    """Vocabulary for inline completion in the composer: domain terms (KPIs, scope units, tenant values, knowledge documents, the user's
    files) and whole questions (persona starters, past suggestions, the user's own past questions)."""
    files = await request.app.state.uploads.library(user["user_id"], limit=100)
    ctx, _ = await request.app.state.sessions.get(user, user["default_persona"])
    return await vocabulary(request.app.state.pool, user, user["default_persona"], files,
                            ctx.get("starter_questions", []))


@app.get("/api/me/kpis")
async def my_kpis(request: Request, user: User) -> list[dict]:
    """Pinned KPI scorecard for the welcome screen. The API itself acts as an MCP host here."""
    persona = user["default_persona"]
    pinned = await repo(request).pinned_kpis(user["user_id"], persona)
    client = MultiServerMCPClient({"tenant": {"transport": "streamable_http", "url": settings().mcp_tenant_url,
                                              "headers": internal_headers(user["user_id"], persona)}})
    out = []
    async with client.session("tenant") as session:
        results = await asyncio.gather(*[session.call_tool("run_kpi", {"kpi_code": k["kpi_code"]}) for k in pinned],
                                       return_exceptions=True)
    for k, r in zip(pinned, results, strict=True):
        if isinstance(r, Exception) or r.isError:
            continue
        data = r.structuredContent or json.loads(r.content[0].text)
        roll = data.get("rollup") or {}
        rows = data.get("by_scope", [])
        sid = usecase().scope.id
        single = rows[0] if len(rows) == 1 else None
        out.append({"kpi_code": k["kpi_code"], "name": k["kpi_name"], "unit": k["unit"],
                    "value": (single or roll).get("value"), "status": (single or roll).get("status"),
                    "by_scope": [{"scope_id": x.get(sid), "value": x["value"], "status": x["status"]} for x in rows],
                    "period": data.get("period")})
    return out


# -- conversations ----------------------------------------------------------------------------
class NewConversation(BaseModel):
    persona_code: str | None = None


class ConversationPatch(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    is_pinned: bool | None = None
    status: Literal["active", "archived"] | None = None


@app.get("/api/conversations")
async def list_conversations(request: Request, user: User, limit: int = Query(20, ge=1, le=50),
                             cursor: str | None = None, pinned: bool | None = None) -> dict:
    """Keyset-paginated sessions, most recent first. pinned=true / false filters (sidebar sections)."""
    return await repo(request).list_conversations(user["user_id"], limit, cursor, pinned)


@app.post("/api/conversations", status_code=201)
async def create_conversation(request: Request, user: User, body: NewConversation) -> dict:
    try:
        return await repo(request).create_conversation(user, body.persona_code or user["default_persona"])
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e


@app.get("/api/conversations/{conversation_id}")
async def get_conversation(request: Request, user: User, conversation_id: str) -> dict:
    conv = await repo(request).get_conversation(conversation_id, user["user_id"])
    if not conv:
        raise HTTPException(404, "Conversation not found.")
    return conv


@app.patch("/api/conversations/{conversation_id}")
async def patch_conversation(request: Request, user: User, conversation_id: str, body: ConversationPatch) -> dict:
    r = await repo(request).update_conversation(conversation_id, user["user_id"], title=body.title,
                                                is_pinned=body.is_pinned, status=body.status)
    if not r:
        raise HTTPException(404, "Conversation not found.")
    return r


@app.delete("/api/conversations/{conversation_id}", status_code=204)
async def delete_conversation(request: Request, user: User, conversation_id: str) -> None:
    if not await repo(request).update_conversation(conversation_id, user["user_id"], status="deleted"):
        raise HTTPException(404, "Conversation not found.")
    await request.app.state.context.invalidate(conversation_id)


@app.get("/api/conversations/{conversation_id}/messages")
async def list_messages(request: Request, user: User, conversation_id: str,
                        limit: int = Query(30, ge=1, le=100), before: int | None = None) -> dict:
    if not await repo(request).get_conversation(conversation_id, user["user_id"]):
        raise HTTPException(404, "Conversation not found.")
    return await repo(request).messages_page(conversation_id, limit, before)


class NewMessage(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    parent_message_id: str | None = None
    attachment_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)   # files from POST /api/uploads
    # answer cache (first question of a chat): use a cached answer | refresh = answer anew and replace it | off
    cache: Literal["use", "refresh", "off"] = "use"
    model: str | None = Field(default=None, max_length=200)   # chat model for this turn (GET /api/me/models)


@app.post("/api/conversations/{conversation_id}/messages")
async def send_message(request: Request, user: User, conversation_id: str, body: NewMessage,
                       x_eval_experiment: Annotated[str | None, Header()] = None) -> StreamingResponse:
    """Send a message and stream the turn as Server-Sent Events:
    turn.started, agent.step*, steer.applied*, chart*, answer.delta*, answer.reset?, answer.completed | turn.cancelled (Stop),
    suggestions?, conversation.title?, error?, done.
    X-Eval-Experiment: an eval run's MLflow experiment id - the turn's trace goes there instead of the app
    experiment (ignored unless the experiment is tagged eval_type=regression). Eval turns never use the answer
    cache, so they measure the system, not the cache."""
    trace_experiment = await asyncio.to_thread(obs.eval_experiment, x_eval_experiment) if x_eval_experiment else None
    try:
        stream = await request.app.state.chat.start_turn(user, conversation_id, body.content, body.parent_message_id,
                                                         [str(a) for a in body.attachment_ids],
                                                         trace_experiment_id=trace_experiment,
                                                         cache_mode="off" if x_eval_experiment else body.cache,
                                                         model=body.model)
    except TurnRejected as e:
        raise HTTPException(e.status, e.detail) from e
    return StreamingResponse(stream, media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.post("/api/conversations/{conversation_id}/stop", status_code=202)
async def stop_turn(request: Request, user: User, conversation_id: str) -> dict:
    """Stop the reply being generated in this conversation. The turn's SSE stream then ends with `turn.cancelled`
    (the partial answer, saved with status `cancelled`) and `done`. 409 when nothing is being generated."""
    try:
        await request.app.state.chat.stop_turn(user, conversation_id)
    except TurnRejected as e:
        raise HTTPException(e.status, e.detail) from e
    return {"stopping": True}


class SteerNote(BaseModel):
    """A note that steers the reply being generated ("only the last week")."""
    content: str = Field(min_length=1, max_length=2000)


@app.post("/api/conversations/{conversation_id}/steer", status_code=202)
async def steer_turn(request: Request, user: User, conversation_id: str, body: SteerNote) -> dict:
    """Steer the reply being generated in this conversation: the note changes or narrows the request, and the
    orchestrator follows it from its next step (the stream says so with `steer.applied`). A note that arrives after
    the answer is written is not applied (the browser then sends it as the next question). 409 when nothing is
    being generated."""
    try:
        await request.app.state.chat.steer_turn(user, conversation_id, body.content)
    except TurnRejected as e:
        raise HTTPException(e.status, e.detail) from e
    return {"steering": True}


@app.get("/api/conversations/{conversation_id}/context")
async def conversation_context(request: Request, user: User, conversation_id: str) -> dict:
    """Debug view of the Redis context window for a conversation (what the next turn will see)."""
    if not await repo(request).get_conversation(conversation_id, user["user_id"]):
        raise HTTPException(404, "Conversation not found.")
    return await request.app.state.context.inspect(conversation_id)


# -- messages ------------------------------------------------------------------------------------
class Feedback(BaseModel):
    rating: Literal[-1, 1]
    reasons: list[str] = []
    comment: str | None = Field(default=None, max_length=2000)


@app.post("/api/messages/{message_id}/feedback", status_code=204)
async def feedback(request: Request, user: User, message_id: str, body: Feedback, tasks: BackgroundTasks) -> None:
    if not await repo(request).add_feedback(message_id, user["user_id"], body.rating, body.reasons, body.comment):
        raise HTTPException(404, "Message not found.")
    if obs.enabled() and (trace_id := await repo(request).trace_id_for(message_id)):
        # the rating becomes an assessment on the turn's MLflow trace (sync client -> threadpool)
        tasks.add_task(obs.log_user_feedback, trace_id, body.rating, user["username"], body.reasons, body.comment)
    # 👍: the agent SQL this answer cites becomes a verified-query candidate (👎 withdraws it)
    tasks.add_task(verified_feedback, request.app.state.verified, message_id, body.rating)
    if body.rating == -1:   # a disliked answer is never served from the answer cache again
        await request.app.state.answer_cache.invalidate_message(message_id)


async def verified_feedback(repo: VerifiedQueryRepository, message_id: str, rating: int) -> None:
    try:
        await (repo.from_feedback(message_id) if rating == 1 else repo.drop_feedback(message_id))
    except Exception:
        log.exception("verified-query candidates from feedback on %s failed", message_id)


@app.get("/api/messages/{message_id}/tool-calls")
async def tool_calls(request: Request, user: User, message_id: str) -> list[dict]:
    """Audit trail: every agent/tool call behind an answer, with the exact SQL and data scope."""
    return await repo(request).tool_calls_for(message_id, user["user_id"])


def main() -> None:
    import uvicorn

    uvicorn.run("insights_copilot.api.main:app", host="127.0.0.1", port=settings().api_port,
                log_level="info")


if __name__ == "__main__":
    main()

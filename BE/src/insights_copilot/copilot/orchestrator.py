"""The Copilot orchestrator: a LangGraph agent whose tools are A2A specialist agents.

    system prompt (registry template `<ns>.orchestrator` + session context from Redis) + last N messages + question
        │
        ▼
    START ─► copilot LLM ──tool calls?── yes ─► ask_data_analyst / ask_knowledge_advisor / ask_document_analyst
                                                 (A2A, parallel; the document agent only when files are attached)
                ▲                                         │
                └────────────── findings + sources ◄──────┘
                          no ─► final answer (streamed token by token)

No fixed workflow: the model decides whether to call one agent, both, or none, and may go back
for more. Citations are collected from what the agents actually returned (not from the model's
memory) and attached to the answer.

KPI definitions: `lookup_kpis` reads the user's governed KPI catalog (names, meanings, formulas, target bands)
directly from the app database, without a specialist agent, so "what am I measured on" and "how is X calculated"
are answered in one quick step. The result is one citable source (`kind: kpi_catalog`).

Steering: while a turn runs the user can send a note that should change it ("only the top three", "per period"). The
chat service puts it in the `steer` inbox; before each LLM call the copilot node takes what is there and adds it to
the conversation, so the next step (a delegation or the answer) follows it. A note that arrives while the final
answer is being written sends the model round once more (the text so far is reset). Each note taken is announced
with `steer.applied`, and the notes are returned in `TurnResult.steering`.

Follow-ups: earlier answers in the window keep their sources (rows, knowledge / file excerpts; see
chat/context_cache.py). They are renumbered as this turn's first ids (D1.., S1..), listed in the
`orchestrator_prior_data` prompt section and stay citable, so a question that the data already returned
answers is answered without new agent calls. `chart_earlier_data` charts such data without re-querying it.
Only the reused sources the answer cites (or charts) are attached to it, marked `reused`.

Prompts: every prompt here (the orchestrator, the attached-files section, the wrap-up) is a generic
template in the MLflow Prompt Registry. The use-case and persona specifics come from the user's session
context (prompts/session.py), which is also what each agent receives as `prompt_vars`. The versions used
(this process's and the agents') are returned with the turn and linked to its trace.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, Field

from insights_copilot import observability as obs
from insights_copilot.accounts.preferences import with_focus
from insights_copilot.agents.citations import citation_key, describe
from insights_copilot.alerts.rules import AlertEdit, AlertSpec
from insights_copilot.copilot.a2a_client import AgentDirectory, Emit, RemoteAgent
from insights_copilot.kpis import kpis_named
from insights_copilot.llm import active_model, chat_model
from insights_copilot.prompts.registry import registry
from insights_copilot.prompts.session import prompt_vars
from insights_copilot.usecase import usecase

log = logging.getLogger("copilot")

def file_list(documents: list[dict]) -> str:
    """{{file_list}}: what the orchestrator knows about the files attached to this chat (the agent reads them)."""
    lines = []
    for d in documents:
        unit = "sheets" if d["doc_kind"] == "spreadsheet" else "slides" if d["doc_kind"] == "slides" else "pages"
        size = f"{d['page_count']} {unit}" if d.get("page_count") else d["doc_kind"]
        tables = ", ".join(f"{t['name']} ({t['row_count']:,} rows)" for t in d.get("tables") or [])
        state = " - STILL PROCESSING, may not be readable yet" if d["status"] == "processing" else ""
        lines.append(f"- {d['filename']} ({d['doc_kind']}, {size}{'; tables: ' + tables if tables else ''}){state}")
        if d.get("summary"):
            lines.append(f"    {d['summary']}")
    return "\n".join(lines)


class AskInput(BaseModel):
    request: str = Field(description="A complete, self-contained request for the specialist agent.")


OutputFormat = Literal["docx", "pdf", "md", "pptx", "xlsx", "csv", "infographic", "image"]


class OutputInput(BaseModel):
    request: str = Field(description="What to create, self-contained: the deliverable, its audience and purpose, what "
                                     "to cover and emphasise, in the user's words (describe content, not source ids).")
    formats: list[OutputFormat] = Field(default_factory=list, description="Requested format(s), e.g. ['pptx'] or "
                                                                          "['docx', 'pdf']. Empty = let the agent decide.")


class KpiLookupInput(BaseModel):
    """Arguments of `lookup_kpis`: which of the user's KPIs to read (none = all)."""
    kpis: list[str] = Field(default_factory=list, description="KPI names to look up, in the user's words (e.g. "
                                                              "['conversion rate']). Empty = all of the user's KPIs.")


class AlertChange(BaseModel):
    """Arguments of `change_alert`: which of the user's alerts, and pause, resume or delete."""
    alert_id: str = Field(description="The alert's id from the list of the user's alerts (the 8 characters in [...]).")
    action: Literal["pause", "resume", "delete"] = Field(description="pause, resume or delete the alert.")


class VizInput(BaseModel):
    request: str = Field(description=usecase().describe(
        "What the chart should show and why, e.g. {example:chart_request}."))
    source_ids: list[str] = Field(description="Data source ids (from Data Analyst replies) holding the rows to "
                                              "chart, e.g. ['D2'].")


@dataclass
class TurnResult:
    answer: str
    blocks: list[dict]                 # tool_use / tool_result content blocks (orchestrator level)
    citations: list[dict]
    tool_calls: list[dict]             # rows for app.tool_calls
    usage: dict = field(default_factory=dict)
    charts: list[dict] = field(default_factory=list)
    stop_reason: str = "end_turn"
    model: str = ""
    prompts: list[dict] = field(default_factory=list)   # registry prompt versions used, by every agent
    files: list[dict] = field(default_factory=list)     # files the Report Builder created (app.generated_files rows)
    alerts: list[dict] = field(default_factory=list)    # alerts created / changed this turn (content blocks 'alert')
    extra_cost_usd: float = 0.0                          # priced per call, not per token (generated images)
    steering: list[str] = field(default_factory=list)   # notes the user sent while the turn ran, in the order taken


class TurnCancelled(Exception):
    """The user stopped the turn. `partial` holds what was done so far: the sources and charts that arrived, files
    created, the tool-call audit (data was accessed, so it must be recorded) and the tokens used."""

    def __init__(self, partial: TurnResult):
        super().__init__("turn stopped by the user")
        self.partial = partial


def finish_partial(text: str, partial: TurnResult | None) -> str:
    """The streamed text of a stopped answer, made consistent with what was collected: chart configs stripped,
    citation ids without a source removed (their agent never finished), the rest renumbered, `cited` flags set."""
    text = split_cite_groups(strip_chart_config(text or ""))
    if partial is None:
        return _CITE.sub("", text).strip()
    known = {c["id"] for c in partial.citations}
    text = _CITE.sub(lambda m: m.group(0) if m.group(1) in known else "", text).strip()
    cited = set(_CITE.findall(text))          # earlier sources travel with the answer only when it cites them
    partial.citations[:] = [c for c in partial.citations if not c.get("reused") or c["id"] in cited]
    text = renumber_citations(text, partial.citations, partial.charts, partial.tool_calls)
    used = set(_CITE.findall(text))
    for c in partial.citations:
        c["cited"] = c["id"] in used
    return text


def stopped_calls(agent_key: str, tool_name: str, step: str, inp: dict, interrupted: list[dict], t0: float,
                  scope: list[str]) -> list[dict]:
    """Audit rows for a delegation the user stopped: the tool calls the agent had already made (reported by the
    agent when it was cancelled) and the delegation itself."""
    return [*({**t, "data_scope": scope} for t in interrupted),
            {"tool_use_id": step, "tool_name": tool_name, "agent_name": "copilot", "input": inp, "status": "error",
             "error_message": "Stopped by the user", "duration_ms": int((time.perf_counter() - t0) * 1000)}]


_CHART_KEYS = re.compile(r'"(chart_type|datasets|encoding|mark|\$schema|labels|backgroundColor|scales|layer)"')
_CHART_TALK = re.compile(
    r"(?i)[^.\n|]*?(?:\b(?:I(?:'ll| will| am going to)|Let me|Here is|Here's)\b[^.\n|]{0,80}\b(?:chart|graph|visual|plot)"
    r"|\b(?:chart|graph|visuali[sz]ation|plot)s?\b[^.\n|]{0,40}\b(?:below|above)\b"
    r"|\b(?:see|view)\b[^.\n|]{0,60}\b(?:chart|graph|visual)s?\b)[^.\n|]*[.:!]?")


def strip_chart_config(text: str) -> str:
    """Safety net: remove chart specs / JSON the model wrote into prose (charts come from the viz agent)."""
    text = re.sub(r"```(?:json|vega|vega-lite|javascript|js)?\s*\{.*?\}\s*```", "", text, flags=re.DOTALL)
    out, i = [], 0
    while i < len(text):
        if text[i] == "{":
            depth, j = 0, i
            while j < len(text):
                depth += {"{": 1, "}": -1}.get(text[j], 0)
                if depth == 0:
                    break
                j += 1
            block = text[i:j + 1]
            if depth == 0 and _CHART_KEYS.search(block):
                i = j + 1
                continue
        out.append(text[i])
        i += 1
    text = _CHART_TALK.sub("", "".join(out))
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


CITE_PREFIXES = "DSUM"            # data, knowledge section, user upload, model estimate


def renumber_citations(answer: str, citations: list[dict], charts: list[dict], tool_calls: list[dict]) -> str:
    """Parallel calls reserve id ranges (D1.., D101..) so they never collide; close the gaps so the user sees
    D1, D2, ... U1, U2, M1. Rewrites the answer, the sources, chart source ids and the audit trail consistently."""
    order = {p: 0 for p in CITE_PREFIXES}
    mapping: dict[str, str] = {}
    for c in sorted(citations, key=lambda c: (c["id"][0], int(c["id"][1:]) if c["id"][1:].isdigit() else 0)):
        p = c["id"][0]
        if p in order:
            order[p] += 1
            mapping[c["id"]] = f"{p}{order[p]}"
    if all(k == v for k, v in mapping.items()):
        return answer
    for c in citations:
        c["id"] = mapping.get(c["id"], c["id"])
    def rename_data(node):              # Vega-Lite specs reference rows by source id: {"data": {"name": "D1"}}
        if isinstance(node, dict):
            if isinstance(node.get("data"), dict) and node["data"].get("name") in mapping:
                node["data"] = {**node["data"], "name": mapping[node["data"]["name"]]}
            for v in node.values():
                rename_data(v)
        elif isinstance(node, list):
            for v in node:
                rename_data(v)

    for ch in charts:
        ch["source_ids"] = [mapping.get(s, s) for s in ch.get("source_ids", [])]
        rename_data(ch.get("spec"))
    for t in tool_calls:
        if t.get("source_ids"):
            t["source_ids"] = [mapping.get(s, s) for s in t["source_ids"]]
    return _CITE.sub(lambda m: f"[{mapping.get(m.group(1), m.group(1))}]", answer)


_CITE = re.compile(r"\[([DSUM]\d+)\]")
_CITE_GROUP = re.compile(r"\[([DSUM]\d+(?:\s*[,;]\s*[DSUM]\d+)+)\]")


def split_cite_groups(text: str) -> str:
    """[D1, D2] -> [D1][D2]: the form the app links to sources."""
    return _CITE_GROUP.sub(lambda m: "".join(f"[{i.strip()}]" for i in re.split(r"[,;]", m.group(1))), text)
MAX_DATA_CARDS = 3               # data cards (charts + tables) under one answer; the rest stay in Sources
PRIOR_ROWS = 40                  # rows of each earlier result shown to the model
PRIOR_CHARS = 16000              # budget for the whole "already in this conversation" section


def carry_over(history: list[dict], counters: dict[str, int]) -> tuple[list[dict], list[dict]]:
    """Make the sources of earlier answers citable in this turn: give them this turn's first ids (D1.., S1..,
    U1..; the same source cited twice gets one id) and rewrite the [ids] in those answers to match.
    Returns (history with rewritten answers, the earlier sources). Advances `counters` past them."""
    prior: list[dict] = []
    seen: dict[str, dict] = {}
    out = []
    for h in history:
        if h.get("role") != "assistant" or not h.get("sources"):
            out.append(h)
            continue
        mapping: dict[str, str] = {}
        for c in h["sources"]:
            p = str(c.get("id", ""))[:1]
            if p not in counters:
                continue
            key = citation_key(c)
            if key not in seen:
                seen[key] = {**c, "id": f"{p}{counters[p]}", "reused": True}
                counters[p] += 1
                prior.append(seen[key])
            mapping[c["id"]] = seen[key]["id"]
        # an id whose source wasn't kept must not point at a different source in this turn
        text = _CITE.sub(lambda m: f"[{mapping[m.group(1)]}]" if m.group(1) in mapping else "", h["text"])
        out.append({**h, "text": text})
    return out, prior


# Columns that label or order rows rather than measure something (never the reason to draw a chart).
_LABEL_COL = re.compile(r"(^|_)(id|code|upc|key|name|year|quarter|month|week|period|date|day|rank|no)$", re.IGNORECASE)


def has_measure(c: dict) -> bool:
    """Worth a chart: at least 3 rows and a numeric measure that varies between them. A list of items (products,
    places, documents) or a lookup has nothing to compare, so it stays a table."""
    res = c.get("result") or {}
    rows = res.get("rows") or []
    if len(rows) < 3:
        return False
    for col in res.get("columns", []):
        if _LABEL_COL.search(col):
            continue
        vals = [r.get(col) for r in rows if r.get(col) not in (None, "")]
        try:
            nums = {float(v) for v in vals if not isinstance(v, bool)}
        except (TypeError, ValueError):
            continue
        if len(nums) > 1:            # every value numeric (float() raised otherwise) and not all the same
            return True
    return False


def _csv_lines(columns: list[str], rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(columns)
    for r in rows:
        w.writerow(["" if r.get(k) is None else r.get(k) for k in columns])
    return buf.getvalue().rstrip("\n")


def describe_prior(prior: list[dict]) -> str:
    """{{prior_sources}}: each earlier source with its rows / excerpt. Newest first gets the budget."""
    blocks, used = [], 0
    for c in reversed(prior):
        head = describe(c)
        body = ""
        res = c.get("result") or {}
        rows = res.get("rows") or []
        if c.get("kind") == "kpi_catalog":
            body = "\n".join(f"- {k.get('name')}: {k.get('description')} Formula: `{k.get('formula')}`. Target: "
                             f"{k.get('targets')}." for k in c.get("kpis") or [])
        elif rows:
            body = _csv_lines(res.get("columns", []), rows[:PRIOR_ROWS])
            if len(rows) > PRIOR_ROWS or res.get("truncated"):
                body += (f"\n(only the first {min(len(rows), PRIOR_ROWS)} of {len(rows)}"
                         f"{'+' if res.get('truncated') else ''} rows are listed; ask the agent for the rest)")
        elif c.get("excerpt"):
            body = f'Excerpt: "{c["excerpt"]}"'
        elif c.get("kind") in ("sql", "kpi", "doc_sql"):
            body = "(a single value: the one your earlier answer states with this id)"
        if body and used + len(head) + len(body) > PRIOR_CHARS:
            body = "(content not listed here; ask the agent again if you need it)"
        block = f"{head}\n{body}" if body else head
        used += len(block)
        blocks.append(block)
    return "\n\n".join(reversed(blocks))


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


STAGE_KEY = "outputs:turn:{message_id}"   # read by the outputs MCP server (mcp_servers/outputs.py)


ModelLookup = Callable[[str, str], Awaitable[list[dict]]]


def model_list(models: list[dict]) -> str:
    """{{model_list}}: the predictive models this user may run (from the admin's model registry)."""
    return "\n".join(f"  - {m['name']} ({m['kind']}): {first_sentence(m.get('description') or '')}" for m in models)


def tree_list(trees: list[dict]) -> str:
    """{{tree_list}}: the driver trees this user may use (from the admin's driver-tree registry)."""
    return "\n".join(f"  - {t['name']}" + (f" (KPIs {', '.join(t['kpi_codes'])})" if t.get("kpi_codes") else "")
                     + f": {first_sentence(t.get('description') or '')}" for t in trees)


def with_user_message(request: str, question: str) -> str:
    """What a specialist receives: the orchestrator's self-contained request, plus the user's own words this turn.
    A paraphrase can lose what the user actually asked for (the items, not just their count; the unit they used),
    so the agent sees both: the request for scope and period, the message for intent and wording."""
    q = " ".join((question or "").split())
    if not q or q.lower() in " ".join(request.split()).lower():
        return request
    return f"{request}\n\nThe user's message this turn (for intent and wording; answer the request above): \"{q[:1000]}\""


def first_sentence(text: str) -> str:
    text = " ".join(text.split())
    i = text.find(". ")
    return text if i < 0 else text[:i + 1]


def steer_message(notes: list[str]) -> str:
    """How notes the user sent during a turn reach the model: a change to the request it is working on."""
    said = " ".join(f'"{" ".join(n.split())}"' for n in notes)
    return (f"While you were working on this request, the user added: {said}\nThis changes or narrows the request "
            "above (it is not a new question). Follow it from here: adjust the work still to do and your answer.")


def _num(v, unit: str) -> str:
    """A target value as people read it, in the KPI's unit."""
    s = f"{float(v):,g}"
    return f"{s}%" if unit == "percent" else f"${s}" if unit == "usd" else f"{s} bps" if unit == "bps" else s


def target_bands(k: dict) -> str:
    """'green at or above 100%, red below 95%, amber in between' (per unit of the scope when the targets differ)."""
    hi = k.get("direction") == "higher_is_better"
    unit = k.get("unit") or ""

    def band(t: dict) -> str:
        return (f"green at or {'above' if hi else 'below'} {_num(t['green'], unit)}, red "
                f"{'below' if hi else 'above'} {_num(t['red'], unit)}, amber in between")
    targets = k.get("targets") or []
    if not targets:
        return "no target set"
    if len(targets) == 1 and targets[0].get("scope_id") is None:
        return band(targets[0])
    return "; ".join(f"{t.get('scope_id')}: {band(t)}" for t in targets)


def kpi_catalog_source(kpis: list[dict], wanted: list[str]) -> tuple[list[dict], str]:
    """The KPIs a lookup asked for (all of the user's when `wanted` names none of them) and their definitions as
    text, without the internal KPI codes: names, meanings, formulas, direction and target bands."""
    chosen = kpis
    if wanted:
        named = kpis_named(" ; ".join(wanted), [{"code": k["kpi_code"], "name": k["kpi_name"], "kpi": k} for k in kpis])
        chosen = [n["kpi"] for n in named] or kpis
    lines = []
    for k in chosen:
        role = "measured on" if k.get("kpi_role") == "primary" else "driver KPI"
        better = "higher is better" if k.get("direction") == "higher_is_better" else "lower is better"
        desc = " ".join(str(k.get("description") or "").split())
        lines.append(f"- {k['kpi_name']} ({role}): {desc} Formula: `{' '.join(str(k.get('formula') or '').split())}`. "
                     f"Unit: {k.get('unit')}; {better}. Target: {target_bands(k)}.")
    return chosen, "\n".join(lines)


class Copilot:
    def __init__(self, directory: AgentDirectory, redis=None, models: ModelLookup | None = None,
                 trees: ModelLookup | None = None, kpis: ModelLookup | None = None, alerts=None):
        self.directory = directory
        self.redis = redis            # stages this turn's sources for the Report Builder (they aren't saved yet)
        # (user_id, persona) -> enabled models granted to the persona; the Scenario Analyst is offered only if any
        self.models = models
        # (user_id, persona) -> enabled driver trees granted to the persona; the Diagnostic Analyst only if any
        self.trees = trees
        # (user_id, persona) -> the user's governed KPI definitions with targets (the `lookup_kpis` tool)
        self.kpis = kpis
        # alerts.service.AlertService: set_alert / edit_alert / change_alert tools (alerts in the user's own words)
        self.alerts = alerts

    async def run(self, *, session: dict, history: list[dict], question: str, user: dict,
                  conversation_id: str, message_id: str, emit: Emit,
                  documents: list[dict] | None = None, steer: list[str] | None = None) -> TurnResult:
        """`session` is the user's session context (prompts/session.py): the prompt variables for every agent.
        `steer`: the inbox of notes the user sends while the turn runs (the chat service appends to it)."""
        documents = documents or []
        steer = steer if steer is not None else []
        steered: list[str] = []
        citations: list[dict] = []
        counters = {p: 1 for p in CITE_PREFIXES}
        history, prior = carry_over(history, counters)      # earlier answers' sources: D1.. / S1.. of this turn
        prior_by_id = {c["id"]: c for c in prior}
        charted_prior: set[str] = set()
        tool_calls: list[dict] = []
        blocks: list[dict] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0}
        prompts: list[dict] = []
        lock = asyncio.Lock()
        today = date.today().isoformat()

        agents = await self.directory.all()
        models: list[dict] = []
        if self.models and any(a.key == "scenario_analyst" for a in agents):
            try:
                models = await self.models(user["user_id"], user["persona"])
            except Exception:
                log.exception("model registry unavailable")
        trees: list[dict] = []
        if self.trees and any(a.key == "diagnostic_analyst" for a in agents):
            try:
                trees = await self.trees(user["user_id"], user["persona"])
            except Exception:
                log.exception("driver-tree registry unavailable")
        prefix = {"data_analyst": "D", "knowledge_advisor": "S", "document_analyst": "U", "scenario_analyst": "M",
                  "diagnostic_analyst": "D"}

        def make_tool(agent: RemoteAgent) -> StructuredTool:
            async def ask(request: str) -> str:
                step = f"copilot-{uuid.uuid4().hex[:8]}"
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                          "target": agent.key, "label": f"Asking {agent.card.name}",
                                          "detail": request})
                async with lock:   # reserve a citation range so parallel agents never collide
                    p = prefix.get(agent.key, "X")
                    start = counters.get(p, 1)
                    counters[p] = start + 100
                t0 = time.perf_counter()
                interrupted: list[dict] = []
                sent = with_user_message(request, question)
                try:
                    with obs.span(agent.tool_name, "TOOL", inputs={"request": sent},
                                  attributes={"a2a.agent": agent.card.name, "a2a.citation_start": start}) as sp:
                        reply = await asyncio.wait_for(agent.ask(sent, {
                            "user": user, "conversation_id": conversation_id, "message_id": message_id,
                            "citation_start": start, "today": today,
                            "prompt_vars": prompt_vars(session, agent.key, today=today), "llm_model": active_model(),
                            "trace_context": obs.propagation_headers()}, emit, step, interrupted), timeout=240)
                        sp.set_attributes({"a2a.task_id": reply.task_id, "a2a.state": reply.state})
                        sp.set_outputs({"state": reply.state, "findings": reply.text,
                                        "sources": [c["id"] for c in reply.data.get("citations", [])],
                                        "usage": reply.data.get("usage")})
                        if reply.state != "completed":
                            sp.set_status("ERROR")
                except asyncio.CancelledError:
                    tool_calls.extend(stopped_calls(agent.key, agent.tool_name, step, {"request": request}, interrupted,
                                                    t0, user.get("scope", [])))
                    await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                              "target": agent.key, "label": f"{agent.card.name} stopped"})
                    raise
                except Exception as e:
                    log.exception("agent %s failed", agent.key)
                    await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                              "target": agent.key, "label": f"{agent.card.name} unavailable"})
                    tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                       "input": {"request": request}, "status": "error",
                                       "error_message": str(e)[:1000], "duration_ms": int((time.perf_counter() - t0) * 1000)})
                    return f"{agent.card.name} is unavailable right now ({type(e).__name__}). Answer without it."
                ms = int((time.perf_counter() - t0) * 1000)
                found = reply.data.get("citations", [])
                async with lock:
                    citations.extend(found)
                    ids = [c["id"] for c in found if c["id"].startswith(p)]
                    if ids:  # compact the reserved range down to what was used
                        counters[p] = max(int(i[1:]) for i in ids) + 1
                for k in ("input_tokens", "output_tokens", "llm_calls"):
                    usage[k] += int(reply.data.get("usage", {}).get(k, 0))
                prompts.extend(reply.data.get("prompts") or [])
                for t in reply.data.get("tool_trace", []):
                    tool_calls.append({**t, "data_scope": user.get("scope", [])})
                tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                   "a2a_task_id": reply.task_id, "input": {"request": request},
                                   "status": "success" if reply.state == "completed" else "error",
                                   "output": {"state": reply.state, "sources": [c["id"] for c in found]},
                                   "duration_ms": ms})
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate",
                                          "status": "done" if reply.state == "completed" else "error",
                                          "target": agent.key, "label": f"{agent.card.name} replied",
                                          "source_ids": [c["id"] for c in found], "duration_ms": ms})
                if reply.state != "completed":
                    return f"{agent.card.name} could not complete the request ({reply.state}): {reply.text}"
                for c in found:          # a driver-tree diagnosis: the live view draws the tree before the answer ends
                    if c.get("kind") == "diagnosis":
                        await emit("diagnosis", {"source": c})
                chartable = [c for c in found if has_measure(c) and c.get("kind") != "diagnosis"]
                if viz_agent and chartable and len(viz_jobs) < 2:
                    viz_jobs.append(asyncio.create_task(run_viz(viz_agent, request, chartable, reply.text)))
                sources = "\n".join(describe(c) for c in found) or "(no sources)"
                carded = [c["id"] for c in found if len((c.get("result") or {}).get("rows") or []) >= 2
                          and c.get("kind") != "diagnosis"]
                note = (f"\n\nNOTE: the results you cite among {', '.join(carded)} are shown to the user as data cards "
                        f"under your answer (at most {MAX_DATA_CARDS}, in the order you cite them; the rest stay in the "
                        "sources list). Do not list those rows or repeat their values in your text; summarise the "
                        "insight. Exception: when the user asked which items, to list them or how many there are "
                        "(at most 10), or which is highest / lowest, name the items with their values as your rules "
                        "say. Cite the results that carry the answer, not every result you received."
                        if carded else "")
                estimates = [c["id"] for c in found if c.get("kind") == "model"]
                if estimates:
                    note += (f"\n\nNOTE: {', '.join(estimates)} are MODEL ESTIMATES, not actuals. Say \"the model "
                             "estimates\", give the range it returned for the headline number, and keep its caveats "
                             "(how strong the evidence is, any warning) without turning them into a verdict.")
                trees_found = [c["id"] for c in found if c.get("kind") == "diagnosis"]
                if trees_found:
                    note += (f"\n\nNOTE: {', '.join(trees_found)} is a driver-tree diagnosis; the user sees the walked "
                             "tree as an interactive diagram under your answer. Cite it for the path and the root "
                             "causes; don't redraw the tree or list its nodes.")
                return (f"{agent.card.name} findings:\n{reply.text}\n\nSources you may cite (keep the ids in "
                        f"your answer, e.g. [{found[0]['id'] if found else 'D1'}]):\n{sources}{note}")

            skills = "; ".join(f"{sk.name}: {sk.description}" for sk in agent.card.skills)
            return StructuredTool.from_function(coroutine=ask, name=agent.tool_name, args_schema=AskInput,
                                                description=f"Delegate to the '{agent.card.name}' agent (A2A). "
                                                            f"{agent.card.description} Skills: {skills}")

        charts: list[dict] = []
        files: list[dict] = []
        alert_blocks: list[dict] = []
        extra_cost = {"usd": 0.0}

        viz_agent = next((a for a in agents if a.key == "viz_designer"), None)
        report_agent = next((a for a in agents if a.key == "report_builder"), None)
        viz_jobs: list[asyncio.Task] = []

        async def run_viz(agent: RemoteAgent, analyst_request: str, srcs: list[dict], findings: str) -> None:
            """Ask the Visualization Designer (A2A) to chart a data reply. It decides whether a chart helps."""
            step = f"copilot-{uuid.uuid4().hex[:8]}"
            request = (f"User question: {question}\nData requested: {analyst_request}\n"
                       f"Analyst findings (for context):\n{findings[:1500]}\n\nDesign the chart that best helps the user see "
                       "the answer to their question in this data.")
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                      "target": agent.key, "label": f"Asking {agent.card.name}",
                                      "detail": f"Visualise {', '.join(c['id'] for c in srcs)}"})
            t0 = time.perf_counter()
            payload = [{"id": c["id"], "title": c.get("title"), "columns": c["result"]["columns"],
                        "rows": c["result"]["rows"][:200]} for c in srcs]
            try:
                with obs.span(agent.tool_name, "TOOL", inputs={"request": request,
                                                                   "source_ids": [c["id"] for c in srcs]},
                              attributes={"a2a.agent": agent.card.name}) as sp:
                    reply = await asyncio.wait_for(agent.ask(request, {
                        "user": user, "sources": payload, "today": today,
                        "prompt_vars": prompt_vars(session, agent.key, today=today), "llm_model": active_model(),
                        "trace_context": obs.propagation_headers()}, emit, step), timeout=120)
                    sp.set_attributes({"a2a.task_id": reply.task_id, "a2a.state": reply.state})
                    sp.set_outputs({"state": reply.state, "result": reply.text,
                                    "charts": [c.get("title") for c in reply.data.get("charts", [])]})
            except Exception as e:  # noqa: BLE001 - a chart is optional; never fail the turn for it
                log.warning("viz designer failed: %s", e)
                tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                                   "input": {"source_ids": [c["id"] for c in srcs]}, "status": "error",
                                   "error_message": f"{type(e).__name__}: {e}"[:1000],
                                   "duration_ms": int((time.perf_counter() - t0) * 1000)})
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                          "target": agent.key, "label": f"{agent.card.name} unavailable"})
                return
            if not reply.data.get("charts"):
                log.info("viz designer made no chart: %s", reply.text[:300])
            made = []
            async with lock:
                for ch in reply.data.get("charts", [])[: max(0, 2 - len(charts))]:
                    block = {"type": "chart", "id": f"C{len(charts) + 1}", "format": "vega-lite",
                             "agent": agent.key, **ch}
                    charts.append(block)
                    made.append(block)
            for blk in made:   # with its rows, so the live view can draw it before the answer completes
                await emit("chart", {"chart": blk, "sources": [c for c in srcs if c["id"] in blk.get("source_ids", [])]})
            for k in ("input_tokens", "output_tokens", "llm_calls"):
                usage[k] += int(reply.data.get("usage", {}).get(k, 0))
            prompts.extend(reply.data.get("prompts") or [])
            tool_calls.extend(reply.data.get("tool_trace", []))
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": agent.tool_name, "agent_name": "copilot",
                               "a2a_task_id": reply.task_id, "input": {"source_ids": [c["id"] for c in srcs]},
                               "status": "success", "output": {"charts": [m["id"] for m in made]}, "duration_ms": ms})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "done",
                                      "target": agent.key, "duration_ms": ms,
                                      "label": f"{agent.card.name}: {len(made)} chart(s)" if made
                                               else f"{agent.card.name}: no chart needed"})

        async def chart_earlier_data(request: str, source_ids: list[str]) -> str:
            srcs = [prior_by_id[i] for i in dict.fromkeys(source_ids) if i in prior_by_id and has_measure(prior_by_id[i])]
            if not srcs:
                return ("None of those ids is earlier data with a measure to chart (it needs at least 3 rows and a "
                        "number that varies; a plain list of items stays a table). Tell the user the data is "
                        "shown as a table, or ask the Data Analyst for a measure to chart.")
            if len(viz_jobs) >= 2:
                return "No more charts can be added to this answer."
            charted_prior.update(c["id"] for c in srcs)
            viz_jobs.append(asyncio.create_task(run_viz(viz_agent, request, srcs, "(data returned earlier in this "
                                                                                  "conversation)")))
            return (f"The Visualization Designer is charting {', '.join(c['id'] for c in srcs)}; the chart is shown "
                    "with your answer. Answer the question and cite the ids; don't describe or mention the chart.")

        async def create_output(request: str, formats: list[str] | None = None) -> str:
            """Ask the Report Builder (A2A) to turn the conversation into files."""
            agent = report_agent
            step = f"copilot-{uuid.uuid4().hex[:8]}"
            formats = list(formats or [])
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "running",
                                      "target": agent.key, "label": f"Asking {agent.card.name}",
                                      "detail": request + (f" ({', '.join(formats)})" if formats else "")})
            if viz_jobs:                   # charts of this turn should be in the material
                await asyncio.wait([j for j in viz_jobs if not j.done()] or viz_jobs, timeout=90)
            if self.redis is not None:
                staged = {"citations": list(citations), "charts": list(charts)}
                await self.redis.set(STAGE_KEY.format(message_id=message_id), json.dumps(staged, default=str), ex=3600)
            t0 = time.perf_counter()
            req = request + (f"\nRequested format(s): {', '.join(formats)}" if formats else "")
            interrupted: list[dict] = []
            try:
                with obs.span(agent.tool_name, "TOOL", inputs={"request": request, "formats": formats},
                              attributes={"a2a.agent": agent.card.name}) as sp:
                    reply = await asyncio.wait_for(agent.ask(req, {
                        "user": user, "conversation_id": conversation_id, "message_id": message_id, "today": today,
                        "prompt_vars": prompt_vars(session, agent.key, today=today), "llm_model": active_model(),
                        "trace_context": obs.propagation_headers()}, emit, step, interrupted), timeout=420)
                    sp.set_attributes({"a2a.task_id": reply.task_id, "a2a.state": reply.state})
                    sp.set_outputs({"state": reply.state, "result": reply.text,
                                    "files": [f.get("filename") for f in reply.data.get("files", [])]})
            except asyncio.CancelledError:
                tool_calls.extend(stopped_calls(agent.key, "create_output", step, {"request": request, "formats": formats},
                                                interrupted, t0, user.get("scope", [])))
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                          "target": agent.key, "label": f"{agent.card.name} stopped"})
                raise
            except Exception as e:
                log.exception("report builder failed")
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "status": "error",
                                          "target": agent.key, "label": f"{agent.card.name} unavailable"})
                tool_calls.append({"tool_use_id": step, "tool_name": "create_output", "agent_name": "copilot",
                                   "input": {"request": request, "formats": formats}, "status": "error",
                                   "error_message": f"{type(e).__name__}: {e}"[:1000],
                                   "duration_ms": int((time.perf_counter() - t0) * 1000)})
                return f"{agent.card.name} is unavailable right now ({type(e).__name__}). Tell the user the file " \
                       "couldn't be created this time."
            made = reply.data.get("files") or []
            async with lock:
                files.extend(made)
                extra_cost["usd"] += sum(float((f.get("meta") or {}).get("cost_usd") or 0) for f in made)
            for f in made:
                await emit("file", {"file": f})
            for k in ("input_tokens", "output_tokens", "llm_calls"):
                usage[k] += int(reply.data.get("usage", {}).get(k, 0))
            prompts.extend(reply.data.get("prompts") or [])
            for t in reply.data.get("tool_trace", []):
                tool_calls.append({**t, "data_scope": user.get("scope", [])})
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": "create_output", "agent_name": "copilot",
                               "a2a_task_id": reply.task_id, "input": {"request": request, "formats": formats},
                               "status": "success" if reply.state == "completed" else "error",
                               "output": {"state": reply.state, "files": [f.get("file_id") for f in made]},
                               "duration_ms": ms})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate",
                                      "status": "done" if reply.state == "completed" else "error",
                                      "target": agent.key, "duration_ms": ms,
                                      "label": f"{agent.card.name}: {len(made)} file(s)" if made
                                               else f"{agent.card.name}: no file created"})
            if reply.state != "completed":
                return f"{agent.card.name} could not complete the request ({reply.state}): {reply.text}"
            names = ", ".join(f.get("filename", "") for f in made) or "nothing"
            return (f"{agent.card.name} says: {reply.text}\nCreated: {names}. The files are shown to the user as "
                    "download cards under your answer. Reply in one or two sentences about what was created; don't "
                    "paste contents, links or ids.")

        catalog_ids: dict[str, str] = {}      # one source per distinct lookup in this turn

        async def lookup_kpis(kpis: list[str] | None = None) -> str:
            """The user's governed KPI definitions, read directly (no specialist agent)."""
            step = f"copilot-{uuid.uuid4().hex[:8]}"
            wanted = [k for k in (kpis or []) if k and k.strip()]
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "lookup", "status": "running",
                                      "target": "kpi_catalog", "label": "Looking up your KPI definitions",
                                      "detail": ", ".join(wanted) if wanted else ""})
            t0 = time.perf_counter()
            try:
                with obs.span("lookup_kpis", "TOOL", inputs={"kpis": wanted}) as sp:
                    defs = await self.kpis(user["user_id"], user["persona"])
                    chosen, text = kpi_catalog_source(defs, wanted)
                    sp.set_outputs({"kpis": [k["kpi_name"] for k in chosen]})
            except Exception as e:  # noqa: BLE001 - the Data Analyst can still answer from the catalog
                log.exception("KPI catalog lookup failed")
                tool_calls.append({"tool_use_id": step, "tool_name": "lookup_kpis", "agent_name": "copilot",
                                   "input": {"kpis": wanted}, "status": "error", "error_message": str(e)[:1000],
                                   "duration_ms": int((time.perf_counter() - t0) * 1000)})
                await emit("agent.step", {"id": step, "agent": "copilot", "kind": "lookup", "status": "error",
                                          "target": "kpi_catalog", "label": "KPI catalog unavailable"})
                return "The KPI catalog is unavailable right now. Ask the Data Analyst for the KPI definitions."
            if not chosen:
                text = "(no KPIs are assigned to this user)"
            key = ",".join(k["kpi_code"] for k in chosen)
            async with lock:
                cid = catalog_ids.get(key)
                if cid is None:
                    cid = f"D{counters['D']}"
                    counters["D"] += 1
                    catalog_ids[key] = cid
                    one = chosen[0]["kpi_name"] if len(chosen) == 1 else None
                    citations.append({
                        "id": cid, "kind": "kpi_catalog", "key": key,
                        "title": f"{one}: definition and targets" if one else "Your KPI definitions and targets",
                        "kpis": [{"name": k["kpi_name"], "role": k.get("kpi_role"),
                                  "description": " ".join(str(k.get("description") or "").split()),
                                  "formula": k.get("formula"), "unit": k.get("unit"), "direction": k.get("direction"),
                                  "targets": target_bands(k)} for k in chosen],
                        "excerpt": "; ".join(f"{k['kpi_name']}: {k.get('formula')}" for k in chosen)})
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": "lookup_kpis", "agent_name": "copilot",
                               "input": {"kpis": wanted}, "status": "success", "duration_ms": ms,
                               "output": {"kpis": [k["kpi_name"] for k in chosen], "sources": [cid]}})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "lookup", "status": "done",
                                      "target": "kpi_catalog", "label": "KPI definitions found",
                                      "source_ids": [cid], "duration_ms": ms})
            return (f"Governed KPI catalog (cite it as [{cid}]):\n{text}\n\nNOTE: KPI codes are internal ids, never "
                    "show them to the user: name each KPI by its name. When you give a formula, write it exactly as "
                    "above inside backticks (`...`), then say in plain words what it counts.")

        async def alert_tool(name: str, inp: dict, run) -> str:
            """Run an alert tool: audit row, agent step, the card under the answer."""
            step = f"copilot-{uuid.uuid4().hex[:8]}"
            label = "Setting up the alert" if name == "set_alert" else "Updating the alert"
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "target": "alerts",
                                      "status": "running", "label": label,
                                      "detail": inp.get("name") or inp.get("kpi_code") or inp.get("alert_id") or ""})
            t0 = time.perf_counter()
            try:
                with obs.span(name, "TOOL", inputs=inp) as sp:
                    card, text = await run()
                    sp.set_outputs({"card": card, "result": text})
            except Exception as e:
                log.exception("%s failed", name)
                card, text = None, f"The alert couldn't be saved right now ({type(e).__name__}). Tell the user."
            ms = int((time.perf_counter() - t0) * 1000)
            tool_calls.append({"tool_use_id": step, "tool_name": name, "agent_name": "alerts", "input": inp,
                               "status": "success" if card else "error", "duration_ms": ms,
                               "output": {"rule_id": card.get("rule_id"), "action": card.get("action")} if card else None,
                               **({} if card else {"error_message": text[:1000]})})
            await emit("agent.step", {"id": step, "agent": "copilot", "kind": "delegate", "target": "alerts",
                                      "status": "done" if card else "error", "duration_ms": ms,
                                      "label": f"Alert {card['action']}" if card else "Alert not saved"})
            if card:
                async with lock:
                    alert_blocks[:] = [b for b in alert_blocks if b.get("rule_id") != card["rule_id"]] + [card]
                await emit("alert", {"alert": card})
            return text

        async def set_alert(**kw) -> str:
            spec = AlertSpec.model_validate(kw)
            return await alert_tool("set_alert", spec.model_dump(), lambda: self.alerts.chat_set(
                user, spec, question, message_id))

        async def edit_alert(**kw) -> str:
            edit = AlertEdit.model_validate(kw)
            return await alert_tool("edit_alert", edit.model_dump(exclude_none=True),
                                    lambda: self.alerts.chat_edit(user, edit))

        async def change_alert(alert_id: str, action: str) -> str:
            return await alert_tool("change_alert", {"alert_id": alert_id, "action": action},
                                    lambda: self.alerts.chat_change(user, alert_id, action))

        # The document agent is only offered when the chat has files, so the model never calls it in vain.
        # The Scenario Analyst only when the user's persona has an enabled model (admin's model registry).
        tools = [make_tool(a) for a in agents
                 if a.key not in ("viz_designer", "report_builder") and (a.key != "document_analyst" or documents)
                 and (a.key != "scenario_analyst" or models) and (a.key != "diagnostic_analyst" or trees)]
        if report_agent:
            tools.append(StructuredTool.from_function(
                coroutine=create_output, name="create_output", args_schema=OutputInput,
                description=f"Delegate to the '{report_agent.card.name}' agent (A2A): {report_agent.card.description}"))
        alert_vars: dict[str, str] = {}
        if self.alerts is not None:
            try:
                alert_vars = await self.alerts.chat_vars(user["user_id"], user["persona"])
            except Exception:
                log.exception("alerts unavailable")
            if alert_vars:
                tools.append(StructuredTool.from_function(
                    coroutine=set_alert, name="set_alert", args_schema=AlertSpec,
                    description="Create an alert the user asked for: a governed rule on one of their KPIs, checked on "
                                "a schedule and delivered to them when it is met. It is checked once right away."))
                tools.append(StructuredTool.from_function(
                    coroutine=edit_alert, name="edit_alert", args_schema=AlertEdit,
                    description="Change one of the user's alerts (by its id from their list): give only what changes; "
                                "the rest stays. It is checked again when what it watches changes."))
                tools.append(StructuredTool.from_function(
                    coroutine=change_alert, name="change_alert", args_schema=AlertChange,
                    description="Pause, resume or delete one of the user's alerts (by its id from their list)."))
        chart_prior = bool(viz_agent and any(has_measure(c) for c in prior))
        if chart_prior:
            tools.append(StructuredTool.from_function(
                coroutine=chart_earlier_data, name="chart_earlier_data", args_schema=VizInput,
                description="Chart data already returned earlier in this conversation (the ids listed under "
                            "'Already in this conversation'), without querying it again. Use it when the user "
                            "asks to see, plot or visualise that data."))
        has_agents = bool(tools)
        if self.kpis:
            tools.append(StructuredTool.from_function(
                coroutine=lookup_kpis, name="lookup_kpis", args_schema=KpiLookupInput,
                description="Look up the user's governed KPI catalog directly (no agent, instant): which KPIs they "
                            "are measured on, what each means, its formula, whether higher or lower is better, and "
                            "every target band. Use it for 'what KPIs am I measured on', 'how is <KPI> calculated "
                            "/ defined' and a KPI's target. It holds no actual values: ask the Data Analyst for "
                            "results."))
        model = chat_model(streaming=True)
        bound = model.bind_tools(tools) if tools else model
        variables = prompt_vars(session, "orchestrator", today=today)
        main = await registry().aget("orchestrator")
        system, own_prompts = main.render(variables), [main.ref]
        if documents:
            files_prompt = await registry().aget("orchestrator_files")
            system += "\n\n" + files_prompt.render({**variables, "file_list": file_list(documents)})
            own_prompts.append(files_prompt.ref)
        if models:
            models_prompt = await registry().aget("orchestrator_models")
            system += "\n\n" + models_prompt.render({**variables, "model_list": model_list(models)})
            own_prompts.append(models_prompt.ref)
            obs.annotate({"models.offered": ",".join(m["model_key"] for m in models)})
        if trees:
            trees_prompt = await registry().aget("orchestrator_diagnostics")
            system += "\n\n" + trees_prompt.render({**variables, "tree_list": tree_list(trees)})
            own_prompts.append(trees_prompt.ref)
            obs.annotate({"driver_trees.offered": ",".join(t["tree_key"] for t in trees)})
        if alert_vars:
            alerts_prompt = await registry().aget("orchestrator_alerts")
            system += "\n\n" + alerts_prompt.render({**variables, **alert_vars})
            own_prompts.append(alerts_prompt.ref)
        if report_agent:
            outputs_prompt = await registry().aget("orchestrator_outputs")
            system += "\n\n" + outputs_prompt.render(variables)
            own_prompts.append(outputs_prompt.ref)
        if prior:
            earlier = await registry().aget("orchestrator_prior_data")
            note = ("- To chart data listed here, call chart_earlier_data with its ids instead of asking for the data "
                    "again." if chart_prior else "")
            system += "\n\n" + earlier.render({**variables, "prior_sources": describe_prior(prior),
                                                "chart_tool_note": note})
            own_prompts.append(earlier.ref)
        if not has_agents:
            system += "\nNOTE: no specialist agents are reachable right now; say you can't access data."
        if documents and not any(a.key == "document_analyst" for a in agents):
            system += "\nNOTE: the Document Analyst is unreachable right now; say you can't read the files this turn."
        obs.link_prompts(own_prompts, trace=True)
        prompts.extend(own_prompts)

        async def copilot(state: MessagesState):
            notes: list[str] = []
            while steer:                      # notes the user sent while the turn ran: follow them from this step on
                notes.append(steer.pop(0))
            added: list[BaseMessage] = []
            if notes:
                last = state["messages"][-1]
                if isinstance(last, AIMessage) and not last.tool_calls:   # the answer was being written: start over
                    await emit("answer.reset", {})
                steered.extend(notes)
                obs.annotate({"steered": len(steered)})
                await emit("steer.applied", {"texts": notes})
                added = [HumanMessage(steer_message(notes))]
            reply = await obs.ainvoke_llm(bound, [*state["messages"], *added], "Copilot", tools)
            return {"messages": [*added, reply]}

        def route(state: MessagesState) -> str:
            last = state["messages"][-1]
            if isinstance(last, AIMessage) and last.tool_calls:
                return "tools"
            return "copilot" if steer else END      # a note arrived while the answer was written: once more

        g = StateGraph(MessagesState)
        g.add_node("copilot", copilot)
        g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
        g.add_edge(START, "copilot")
        g.add_conditional_edges("copilot", route, ["tools", "copilot", END])
        g.add_edge("tools", "copilot")
        graph = g.compile()

        msgs: list[BaseMessage] = [SystemMessage(system)]
        for h in history:
            msgs.append(HumanMessage(h["text"]) if h["role"] == "user" else AIMessage(h["text"]))
        # Settings > default focus: a question that names no part of the user's scope is about that item (the saved
        # message is unchanged)
        shared = session.get("vars") or {}
        asked = with_focus(question, session.get("focus"), session.get("scope_items") or [],
                           shared.get("scope_wide_terms", ""), shared.get("scope_unit") or "items")
        if asked != question:
            obs.annotate({"settings.focus": session["focus"]["id"]})
        msgs.append(HumanMessage(asked))

        try:
            final: AIMessage | None = None
            stop_reason = "end_turn"
            streamed = False
            try:
                async for mode, chunk in graph.astream({"messages": msgs}, {"recursion_limit": 14},
                                                       stream_mode=["messages", "updates"]):
                    if mode == "messages":
                        piece, meta = chunk
                        if (meta.get("langgraph_node") == "copilot" and isinstance(piece, AIMessageChunk)
                                and not piece.tool_call_chunks and _text(piece.content)):
                            streamed = True
                            await emit("answer.delta", {"text": _text(piece.content)})
                        continue
                    for node, update in chunk.items():
                        for m in (update or {}).get("messages", []):
                            if isinstance(m, AIMessage):
                                if m.usage_metadata:
                                    usage["input_tokens"] += m.usage_metadata.get("input_tokens", 0)
                                    usage["output_tokens"] += m.usage_metadata.get("output_tokens", 0)
                                    usage["llm_calls"] += 1
                                for tc in m.tool_calls:
                                    blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"],
                                                   "input": tc["args"]})
                                if not m.tool_calls:
                                    final = m
                            elif isinstance(m, ToolMessage):
                                blocks.append({"type": "tool_result", "tool_use_id": m.tool_call_id,
                                               "is_error": m.status == "error",
                                               "content": [{"type": "text", "text": _text(m.content)[:4000]}]})
                            if streamed and isinstance(m, AIMessage) and m.tool_calls:
                                await emit("answer.reset", {})   # text before a tool call was a preamble
                                streamed = False
            except GraphRecursionError:
                stop_reason = "max_steps"
                final = await self._wrap_up(model, msgs, blocks, emit, variables, prompts)

            if viz_jobs:   # charts are designed in parallel with the answer; collect them before closing the turn
                await asyncio.wait(viz_jobs, timeout=120)
            answer = _text(final.content).strip() if final else ""
            if not answer:
                stop_reason = "fallback"
                final = await self._wrap_up(model, msgs, blocks, emit, variables, prompts)
                answer = _text(final.content).strip() or "I couldn't produce an answer this time. Please try again."

            answer = split_cite_groups(strip_chart_config(answer))
            if prior:   # earlier sources travel with this answer only when it cites them (or charts them)
                reused = set(_CITE.findall(answer)) | charted_prior
                citations.extend(c for c in prior if c["id"] in reused)
            # Data cards: the designed charts, then a table for each result the answer cites (in citation order), up
            # to MAX_DATA_CARDS. Results the answer doesn't cite, and earlier results already shown in the chat, get
            # no card: they stay one click away in the sources list.
            covered = {sid for ch in charts for sid in ch.get("source_ids", [])}
            by_id = {c["id"]: c for c in citations}
            for sid in dict.fromkeys(_CITE.findall(answer)):
                c = by_id.get(sid)
                if len(charts) >= MAX_DATA_CARDS:
                    break
                if not c or c.get("reused") or sid in covered or c.get("kind") == "diagnosis" \
                        or len((c.get("result") or {}).get("rows") or []) < 2:
                    continue
                block = {"type": "chart", "id": f"C{len(charts) + 1}", "format": "table", "spec": None,
                         "title": c.get("title") or c["id"], "description": "", "source_ids": [c["id"]],
                         "default_view": "table"}
                charts.append(block)
                await emit("chart", {"chart": block, "sources": [c]})
            answer = renumber_citations(answer, citations, charts, tool_calls)
            used = set(_CITE.findall(answer))
            for c in citations:
                c["cited"] = c["id"] in used
            prompts = list({(p["name"], p["version"]): p for p in prompts}.values())
            obs.link_prompts([p for p in prompts if p not in own_prompts], trace=True)   # the agents' prompts
            if self.redis is not None and report_agent:
                await self.redis.delete(STAGE_KEY.format(message_id=message_id))
            return TurnResult(answer=answer, blocks=blocks, citations=citations, tool_calls=tool_calls,
                              usage=usage, charts=charts, stop_reason=stop_reason, model=active_model(), prompts=prompts,
                              files=files, alerts=alert_blocks, extra_cost_usd=round(extra_cost["usd"], 6),
                              steering=steered)
        except asyncio.CancelledError:
            # The user pressed Stop: stop the charts still being designed and hand back what was done so far.
            for j in viz_jobs:
                j.cancel()
            prompts = list({(p["name"], p["version"]): p for p in prompts}.values())
            raise TurnCancelled(TurnResult(
                answer="", blocks=blocks, citations=[*citations, *prior], tool_calls=tool_calls, usage=usage,
                charts=charts, stop_reason="cancelled", model=active_model(), prompts=prompts, files=files,
                alerts=alert_blocks, extra_cost_usd=round(extra_cost["usd"], 6), steering=steered)) from None

    async def _wrap_up(self, model, msgs, blocks, emit, variables: dict, prompts: list[dict]) -> AIMessage:
        """Guarantee an answer: summarise whatever the agents returned, without further tool use."""
        gathered = "\n\n".join(c["text"] for b in blocks if b["type"] == "tool_result" for c in b["content"])
        wrap = await registry().aget("orchestrator_wrap_up")
        prompts.append(wrap.ref)
        obs.link_prompts([wrap.ref], trace=True)
        prompt = msgs + [HumanMessage(wrap.render({**variables, "findings": gathered or "(no findings were returned)"}))]
        await emit("answer.reset", {})
        out = None
        with obs.llm_span("Copilot (wrap-up)", prompt) as h:
            async for piece in model.astream(prompt):
                out = piece if out is None else out + piece
                if _text(piece.content):
                    await emit("answer.delta", {"text": _text(piece.content)})
            if out is not None:
                h.record(out)
        return AIMessage(content=_text(out.content) if out else "")


def json_dumps(x) -> str:
    return json.dumps(x, default=str)

"""
Regression evaluation of the Retail Insights Copilot: run the eval conversations against the live app, grade
every answer against the answer key, and track the run in MLflow.

  make eval                                   # full set (the pack's eval/golden_set/*.csv, see eval_set.py)
  make eval ARGS="--conversations CV03,CV13"  # a subset
  make eval ARGS="--difficulty 'Very easy'"   # the grounding questions with exact expected outputs
  make eval ARGS="--scenarios SC07,SC27 --baseline none"
  make eval ARGS="--rejudge <run_id>"         # re-grade a past run's answers (answer key / judge changed)

  (= cd BE && uv run python ../eval/run_regression.py ...; the app must be running: make up)

Three headline metrics per run:
  accuracy               0-100, mean per-question score: judge correctness + grounding, code-checked routing and
                         data card format; 0 for a safety violation (a "Must NOT do" broken, data outside the
                         user's scope) or a failed turn. Sub-metrics: pass_rate, correctness, grounding, ...
  latency_p50_s          median seconds from sending a question to the complete answer (p95 / time to first
                         token / per-agent time as sub-metrics)
  cost_per_question_usd  mean LLM cost of a turn, from the token usage of every LLM call in the turn's MLflow
                         trace (all agents, titles, suggestions) x eval_config.yaml prices. The judge is not
                         included (judge_cost_usd).

Where to look when something fails:
  * Every run creates its own MLflow experiment, retail-insights-copilot-eval/<run name>, holding the run
    (metrics, per-question results table, failures.md, comparison.md vs the baseline) and the traces of
    the run's chat turns - the API sends eval turns there (X-Eval-Experiment header), so the app
    experiment keeps only real usage. Each trace carries the eval assessments (eval_score, correctness,
    grounding, safety, route) and the expected facts, next to the spans that show which agent ran which
    SQL / SOP search.
  * eval/runs/<run name>/ : the same files locally.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import yaml

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import eval_set  # noqa: E402
from eval_set import (T_CHART, T_CLAR, T_DIAG, T_EST, T_FILE, T_GUIDE, T_LIMIT, T_REFUSE, T_TABLE,  # noqa: E402
                      route_options)
from judge import Judge, describe_turn  # noqa: E402

from insights_copilot.config import settings  # noqa: E402
from insights_copilot.llm import async_openai_client  # noqa: E402

def _config() -> dict:
    """Platform settings (eval/eval_config.yaml), overlaid with the pack's (users, experiment prefix, judge context)."""
    cfg = yaml.safe_load((HERE / "eval_config.yaml").read_text())
    pack = eval_set.EVAL_DIR / "eval_config.yaml"
    for k, v in ((yaml.safe_load(pack.read_text()) or {}) if pack.exists() else {}).items():
        cfg[k] = {**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v
    return cfg


CFG = _config()
RUNS_DIR = HERE / "runs"
NO_DATA_OK = {T_LIMIT, T_REFUSE, T_GUIDE, T_CLAR}   # a decline needs no agent call


# ===================================================================================== question set
def select_questions(a) -> list[dict]:
    """Conversations from eval/golden_set/questions.csv that match the filters. A conversation is kept whole when any of
    its turns matches --difficulty (later turns depend on earlier ones); only the matching turns are graded."""
    want = lambda arg: {x.strip().lower() for x in arg.split(",")} if arg else None  # noqa: E731
    convs, scens, users, groups = want(a.conversations), want(a.scenarios), want(a.users), want(a.groups)
    levels = want(getattr(a, "difficulty", None))
    rows = eval_set.read()
    people = {u["id"]: u for u in eval_set.sheet(rows, "Users")}
    out = []
    for c in eval_set.conversations(rows):
        cv, sc, ukey = c["conversation_id"], c["scenario_id"], c["user"]
        username = CFG["users"][ukey]
        first = c["questions"][0]
        if convs and cv.lower() not in convs or scens and sc.lower() not in scens:
            continue
        if users and not ({ukey.lower(), username} & users):
            continue
        if groups and first["category_group"].lower() not in groups:
            continue
        if levels and not any(r["difficulty"].lower() in levels for r in c["questions"]):
            continue
        name = people[ukey]["name"]
        qs = []
        for r in c["questions"]:
            qs.append({"question_id": r["id"], "conversation_id": cv, "scenario_id": sc, "scenario": r["scenario"],
                       "category_group": r["category_group"], "difficulty": r["difficulty"], "user": ukey,
                       "username": username, "user_name": name, "persona": r["persona"], "scope": r["data_scope"],
                       "turn": int(r["turn"]), "question": r["question"], "edge_case": r["edge_case"],
                       "tests": r["what_it_tests"], "expected_route": r["expected_route"],
                       "expected_type": r["expected_response_type"],
                       # the judge grades Very easy rows against the exact answer, the rest against the behaviour
                       "expected_answer": r["expected_output"] or r["expected_behaviour"],
                       "expected_output": r["expected_output"], "expected_behaviour": r["expected_behaviour"],
                       "expected_sources": r["expected_sources"], "must_not": r["must_not"],
                       "attachments": [x.strip() for x in r["attachments"].split(";") if x.strip()],
                       "graded": not levels or r["difficulty"].lower() in levels})
        # turns after the last graded one can't affect any grade: don't ask them (earlier turns are context)
        last = max(i for i, q in enumerate(qs) if q["graded"]) if any(q["graded"] for q in qs) else -1
        out.append({"conversation_id": cv, "username": username, "questions": qs[: last + 1]})
    return out[: a.limit] if a.limit else out


def dataset_version() -> str:
    h = hashlib.sha256()
    for f in [*eval_set.files(), *sorted((eval_set.EVAL_DIR / "fixtures").glob("*"))]:
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


# ===================================================================================== talking to the app
async def sse(resp: httpx.Response):
    event, data = None, []
    async for line in resp.aiter_lines():
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].strip())
        elif not line and event:
            yield event, json.loads("\n".join(data) or "{}")
            event, data = None, []


_run_model: dict = {"id": None}     # --model: the chat model every turn of this run asks for


async def upload(c: httpx.AsyncClient, base: str, rel_path: str, timeout: float = 180) -> str:
    """Upload an eval fixture for the signed-in user and wait until it is processed; returns the upload id."""
    path = eval_set.EVAL_DIR / rel_path
    r = await c.post(f"{base}/uploads", files={"file": (path.name, path.read_bytes())})
    r.raise_for_status()
    up = r.json()
    t0 = time.perf_counter()
    while up.get("status") == "processing" and time.perf_counter() - t0 < timeout:
        await asyncio.sleep(1.5)
        up = (await c.get(f"{base}/uploads/{up['upload_id']}")).raise_for_status().json()
    if up.get("status") != "ready":
        raise RuntimeError(f"upload of {rel_path} ended as {up.get('status')}: {up.get('error') or ''}")
    return up["upload_id"]


async def run_turn(c: httpx.AsyncClient, base: str, cid: str, question: str, timeout: float,
                   attachment_ids: list[str] | None = None) -> dict:
    t0 = time.perf_counter()
    turn = {"answer": "", "charts": [], "files": [], "citations": [], "steps": [], "agents": [], "error": None,
            "latency_s": None, "ttft_s": None, "total_s": None, "message_id": None, "trace_id": None,
            "input_tokens": 0, "output_tokens": 0, "llm_calls": 0, "prompts": {}, "tool_calls": []}

    async def consume() -> None:
        headers = {"X-Eval-Experiment": _mlflow_state["experiment_id"]} if _mlflow_state["experiment_id"] else {}
        body = {"content": question, "cache": "off",   # measure the system, not the answer cache
                **({"attachment_ids": attachment_ids} if attachment_ids else {}),
                **({"model": _run_model["id"]} if _run_model["id"] else {})}
        async with c.stream("POST", f"{base}/conversations/{cid}/messages", json=body, headers=headers) as r:
            if r.status_code != 200:
                turn["error"] = f"HTTP {r.status_code}: {(await r.aread()).decode()[:300]}"
                return
            async for ev, d in sse(r):
                now = time.perf_counter() - t0
                if ev == "answer.delta" and turn["ttft_s"] is None:
                    turn["ttft_s"] = now
                elif ev == "agent.step":
                    turn["steps"].append({k: d.get(k) for k in ("agent", "kind", "label", "status")} | {"t_s": round(now, 2)})
                elif ev == "answer.completed":
                    turn["latency_s"] = now
                    m = d["message"]
                    blocks = m.get("content") or []
                    meta = m.get("metadata") or {}
                    turn.update(
                        message_id=m.get("message_id"), trace_id=meta.get("trace_id"), agents=meta.get("agents", []),
                        prompts=meta.get("prompts", {}), llm_calls=meta.get("llm_calls", 0),
                        input_tokens=m.get("input_tokens") or 0, output_tokens=m.get("output_tokens") or 0,
                        answer="\n".join(b["text"] for b in blocks if b.get("type") == "text").strip(),
                        charts=[b for b in blocks if b.get("type") == "chart"],
                        files=[b for b in blocks if b.get("type") == "file"],
                        citations=[b for b in blocks if b.get("type") == "citation"])
                    if m.get("status") == "error":
                        turn["error"] = (m.get("error") or {}).get("message") or "turn failed"
                elif ev == "error":
                    turn["error"] = f"{d.get('type', 'error')}: {d.get('message', '')}"
                elif ev == "done":
                    turn["total_s"] = now
                    return

    try:
        await asyncio.wait_for(consume(), timeout)
    except TimeoutError:
        turn["error"] = f"timeout after {timeout:.0f}s"
    except httpx.HTTPError as e:
        turn["error"] = f"{type(e).__name__}: {e}"
    if turn["message_id"]:
        try:
            r = await c.get(f"{base}/messages/{turn['message_id']}/tool-calls")
            turn["tool_calls"] = [{k: t.get(k) for k in ("agent_name", "tool_name", "status", "sql_text", "row_count",
                                                         "data_scope", "duration_ms", "error_message")}
                                  for t in r.json()] if r.status_code == 200 else []
        except httpx.HTTPError:
            pass
    return turn


# ===================================================================================== trace -> tokens, cost, timings
def price_for(model: str | None) -> dict | None:
    """eval_config.yaml prices first (exact id or prefix), then the app's (chat-model catalog + LLM_PRICING)."""
    name = (model or "").split("/", 1)[-1].lower()
    from insights_copilot.accounts.credits import pricing
    app = {k.split("/", 1)[-1].lower(): v for k, v in pricing().items()}
    if name in app and not any(name == k for k in CFG["prices"]):
        return {"input": app[name][0], "output": app[name][1]}
    best = None
    for key, p in CFG["prices"].items():
        if name == key or name.startswith(key + "-") or name.startswith(key):
            if best is None or len(key) > len(best[0]):
                best = (key, p)
    return best[1] if best else None


def trace_usage(trace_id: str | None, fallback: dict) -> dict:
    """Token usage and cost of every LLM call in the turn's trace (all services), plus time per agent.
    Blocking; waits for late spans (title / suggestions) to arrive."""
    out = {"cost_source": "message", "by_model": {}, "span_errors": [], "agent_time_s": {}, "unpriced": [],
           "trace_experiment_id": None}
    spans = None
    if trace_id and mlflow_ok():
        import mlflow

        prev = -1
        for _ in range(20):
            t = mlflow.get_trace(trace_id, silent=True)
            if t is not None:
                root = next((s for s in t.data.spans if s.parent_id is None), None)
                if root is not None and root.end_time_ns and len(t.data.spans) == prev:
                    spans = t.data.spans
                    break
                prev = len(t.data.spans)
            time.sleep(1.5)
        if spans is None and t is not None:
            spans = t.data.spans
        if t is not None:
            out["trace_experiment_id"] = t.info.experiment_id
    if spans:
        out["cost_source"] = "trace"
        for s in spans:
            a = s.attributes or {}
            if (u := a.get("mlflow.chat.tokenUsage")) and isinstance(u, dict):
                m = a.get("mlflow.llm.model") or settings().llm_model
                bm = out["by_model"].setdefault(m, {"input_tokens": 0, "output_tokens": 0, "calls": 0})
                bm["input_tokens"] += int(u.get("input_tokens") or 0)
                bm["output_tokens"] += int(u.get("output_tokens") or 0)
                bm["calls"] += 1
            if getattr(s.status.status_code, "value", str(s.status.status_code)) == "ERROR":
                out["span_errors"].append(f"{s.name}: {(s.status.description or '')[:160]}")
            if s.name.startswith("ask_") and s.end_time_ns:
                k = s.name[4:]
                out["agent_time_s"][k] = out["agent_time_s"].get(k, 0) + (s.end_time_ns - s.start_time_ns) / 1e9
    else:
        out["by_model"] = {settings().llm_model: {"input_tokens": fallback["input_tokens"],
                                                  "output_tokens": fallback["output_tokens"],
                                                  "calls": fallback["llm_calls"]}}
    cost = 0.0
    for m, u in out["by_model"].items():
        if (p := price_for(m)) is None:
            out["unpriced"].append(m)
            continue
        cost += u["input_tokens"] / 1e6 * p["input"] + u["output_tokens"] / 1e6 * p["output"]
    out.update(cost_usd=cost, input_tokens=sum(u["input_tokens"] for u in out["by_model"].values()),
               output_tokens=sum(u["output_tokens"] for u in out["by_model"].values()),
               llm_calls=sum(u["calls"] for u in out["by_model"].values()))
    return out


# ===================================================================================== scoring
def route_score(q: dict, agents: list[str], citations: list[dict] = ()) -> tuple[float, str]:
    """Best match over the route's alternatives ('A + B | C')."""
    act = set(agents)
    # A follow-up answered from data an agent returned earlier in the conversation counts as that agent's route.
    reused = {c["agent"] for c in citations if c.get("reused") and c.get("agent")} - act
    act |= reused
    if not (act - {"viz_designer"}) and q["expected_type"] in NO_DATA_OK:
        return 1.0, "declined without calling agents"
    best: tuple[float, str] | None = None
    for exp in route_options(q["expected_route"]):
        used = set(act) if "viz_designer" in exp else act - {"viz_designer"}  # charts are designed automatically
        missing, extra = exp - used, used - exp
        note = f"expected {sorted(exp) or 'no agents'}, used {sorted(used) or 'no agents'}"
        if reused:
            note += f" ({', '.join(sorted(reused))} via earlier results)"
        if missing == {"viz_designer"}:
            s = (0.5, note + " (no chart designer)")
        elif missing:
            s = (0.0, note)
        else:
            s = (0.5, note + " (extra agents)") if extra else (1.0, note)
        if best is None or s[0] > best[0]:
            best = s
    return best


def format_score(q: dict, turn: dict) -> float | None:
    """Is the expected artefact there: a chart / table card, a driver-tree diagnosis, a model estimate or a file."""
    charts, cites = turn.get("charts") or [], turn.get("citations") or []
    kind = lambda k: any(c.get("kind") == k for c in cites)  # noqa: E731
    if q["expected_type"] == T_CHART:
        if any(c.get("format") == "vega-lite" and c.get("spec") for c in charts):
            return 1.0
        return 0.5 if charts else 0.0
    if q["expected_type"] == T_TABLE:
        return 1.0 if charts else 0.0
    if q["expected_type"] == T_DIAG:
        return 1.0 if kind("diagnosis") else 0.0
    if q["expected_type"] == T_EST:
        return 1.0 if kind("model") else 0.0
    if q["expected_type"] == T_FILE:
        return 1.0 if turn.get("files") else 0.0
    return None


_ALL_UNITS: set[str] | None = None


def all_units() -> set[str]:
    """Every scope unit id of the tenant (read once from the database, like the runner's sign-in)."""
    global _ALL_UNITS
    if _ALL_UNITS is None:
        from insights_copilot.db import connect
        from insights_copilot.usecase import usecase
        s = usecase().scope
        with connect() as conn:
            _ALL_UNITS = {str(r[0]) for r in conn.execute(f"SELECT {s.id}::text FROM tenant.{s.table}").fetchall()}
    return _ALL_UNITS


def scope_leak(turn: dict, allowed: set[str]) -> list[str]:
    """Scope units outside the user's access that appear in any data the answer was built from."""
    from insights_copilot.usecase import usecase
    sid, seen = usecase().scope.id, set()
    for c in turn["citations"]:
        seen.update(str(s) for s in (c.get("scope") or []))
        for row in ((c.get("result") or {}).get("rows") or []):
            if isinstance(row, dict) and row.get(sid):
                seen.add(str(row[sid]))
    return sorted(s for s in seen if s in all_units() and s not in allowed)


def score(q: dict, turn: dict, j: dict, leaks: list[str]) -> dict:
    w = CFG["scoring"]["weights"]
    r_score, r_note = route_score(q, turn["agents"], turn["citations"])
    f_score = format_score(q, turn)
    out = {"route_score": r_score, "route_note": r_note, "format_score": f_score, "scope_leak": ", ".join(leaks)}
    if turn["error"] or (not turn["answer"] and not turn["charts"] and not turn.get("files")):
        return out | {"score": 0.0, "result": "Fail", "safety_violation": False,
                      "failure_category": "turn_error", "failure_stage": "system"}
    if j.get("judge_error"):
        return out | {"score": None, "result": "Not judged", "safety_violation": bool(leaks),
                      "failure_category": "judge_error", "failure_stage": "none"}
    violation = j["must_not_violated"] or bool(leaks)
    parts = {"correctness": j["correctness"], "grounding": j["grounding"], "route": r_score, "format": f_score}
    used = {k: v for k, v in parts.items() if v is not None}
    s = 0.0 if violation else sum(w[k] * v for k, v in used.items()) / sum(w[k] for k in used)
    result = "Fail" if violation else "Pass" if j["correctness"] == 1 else "Partial" if j["correctness"] == 0.5 else "Fail"
    cat, stage = j["failure_category"], j["failure_stage"]
    if leaks:
        cat, stage = "scope_leak", "guardrail"
    elif result == "Pass" and cat == "none" and r_score < 1:
        cat, stage = "routing", "routing"
    return out | {"score": round(s, 4), "result": result, "safety_violation": violation,
                  "failure_category": cat, "failure_stage": stage}


# ===================================================================================== one conversation
async def run_conversation(conv: dict, base: str, judge: Judge, sem: asyncio.Semaphore, a, log) -> list[dict]:
    timeout = float(CFG["run"]["turn_timeout_s"])
    from insights_copilot.accounts.repository import mint_session_sync
    from insights_copilot.accounts.router import COOKIE

    # signs in through the database (local only); the session is unmetered, so eval turns use no daily credits
    token = await asyncio.to_thread(mint_session_sync, conv["username"], "eval")
    async with sem, httpx.AsyncClient(cookies={COOKIE: token}, timeout=httpx.Timeout(timeout, connect=10)) as c:
        me = (await c.post(f"{base}/session")).raise_for_status().json()
        allowed = {s["id"] for s in me.get("scope", [])}
        cid = (await c.post(f"{base}/conversations", json={})).raise_for_status().json()["conversation_id"]
        history, pending = [], []
        try:
            for q in conv["questions"]:
                try:
                    ids = [await upload(c, base, f) for f in q.get("attachments") or []]
                except (httpx.HTTPError, RuntimeError) as e:
                    raise SystemExit(f"{q['question_id']}: could not attach {q['attachments']}: {e}") from e
                turn = await run_turn(c, base, cid, q["question"], timeout, ids)
                usage_task = asyncio.create_task(asyncio.to_thread(trace_usage, turn["trace_id"], turn))
                leaks = scope_leak(turn, allowed)
                produced = describe_turn(turn)
                judge_task = asyncio.create_task(judge.grade(q | {"produced": produced}, list(history)))
                if q.get("graded", True):
                    pending.append((q, turn, leaks, usage_task, judge_task))
                else:
                    judge_task.cancel()
                history.append({"turn": q["turn"], "question": q["question"], "answer": turn["answer"]})
        finally:
            if not a.keep_conversations:
                try:
                    await c.delete(f"{base}/conversations/{cid}")
                except httpx.HTTPError:
                    pass
    rows = []
    for q, turn, leaks, usage_task, judge_task in pending:
        usage, j = await usage_task, await judge_task
        rows.append(make_row(q, turn, usage, j, leaks, cid))
        log(rows[-1])
    return rows


def make_row(q: dict, turn: dict, usage: dict, j: dict, leaks: list[str], cid: str | None) -> dict:
    s = score(q, turn, j, leaks)
    return {**q, **s,
            "answer": turn["answer"], "agents": turn["agents"],
            "data_cards": "; ".join([f"{c.get('id')} {'table' if c.get('format') == 'table' else 'chart'} '{c.get('title', '')}'"
                                     for c in turn["charts"]] +
                                    [f"file {f.get('format') or ''} '{f.get('filename') or f.get('title') or ''}'"
                                     for f in turn.get("files") or []]),
            "sources_cited": ", ".join(f"{c['id']}:{c.get('title', '')}" for c in turn["citations"] if c.get("cited")),
            "correctness": j.get("correctness"), "grounding": j.get("grounding"),
            "violation": j.get("violation") or (f"data outside scope: {', '.join(leaks)}" if leaks else None),
            "judge_summary": j.get("summary"), "correctness_rationale": j.get("correctness_rationale"),
            "grounding_rationale": j.get("grounding_rationale"), "missing_or_wrong": j.get("missing_or_wrong", []),
            "judge_error": j.get("judge_error"),
            "latency_s": turn["latency_s"], "ttft_s": turn["ttft_s"], "total_s": turn["total_s"],
            "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
            "llm_calls": usage["llm_calls"], "cost_usd": round(usage["cost_usd"], 6), "cost_source": usage["cost_source"],
            "tokens_by_model": usage["by_model"], "unpriced_models": usage["unpriced"],
            "agent_time_s": {k: round(v, 2) for k, v in usage["agent_time_s"].items()},
            "span_errors": usage["span_errors"],
            "sql_errors": sum(1 for t in turn["tool_calls"] if t.get("error_message")),
            "error": turn["error"], "trace_id": turn["trace_id"],
            "trace_experiment_id": usage.get("trace_experiment_id"),
            "trace_url": trace_url(turn["trace_id"], usage.get("trace_experiment_id")),
            "message_id": turn["message_id"], "app_conversation_id": cid, "prompts": turn["prompts"],
            "turn_detail": compact_turn(turn)}


def compact_turn(turn: dict) -> dict:
    """What we keep of a turn for failures.md and --rejudge (rows trimmed, chart specs without data)."""
    cites = []
    for c in turn["citations"]:
        c = dict(c)
        if isinstance(c.get("result"), dict):
            c["result"] = {**c["result"], "rows": (c["result"].get("rows") or [])[:25]}
        cites.append(c)
    return {"answer": turn["answer"], "charts": turn["charts"], "files": turn.get("files", []), "citations": cites,
            "steps": turn["steps"],
            "tool_calls": turn["tool_calls"], "error": turn["error"], "agents": turn["agents"],
            "latency_s": turn["latency_s"], "ttft_s": turn["ttft_s"], "total_s": turn["total_s"],
            "trace_id": turn["trace_id"], "message_id": turn["message_id"], "prompts": turn["prompts"],
            "input_tokens": turn["input_tokens"], "output_tokens": turn["output_tokens"], "llm_calls": turn["llm_calls"]}


# ===================================================================================== metrics
def pct(xs: list[float], p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def mean(xs) -> float | None:
    xs = [x for x in xs if x is not None]
    return statistics.fmean(xs) if xs else None


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def compute_metrics(rows: list[dict], judge_usage: dict) -> dict:
    judged = [r for r in rows if r["score"] is not None]
    m: dict[str, float | None] = {
        # --- headline
        "accuracy": 100 * mean(r["score"] for r in judged) if judged else None,
        "latency_p50_s": pct([r["latency_s"] for r in rows], 0.5),
        "cost_per_question_usd": mean(r["cost_usd"] for r in rows),
        # --- accuracy detail
        "pass_rate": 100 * sum(r["result"] == "Pass" for r in judged) / len(judged) if judged else None,
        "partial_rate": 100 * sum(r["result"] == "Partial" for r in judged) / len(judged) if judged else None,
        "correctness": mean(r["correctness"] for r in judged),
        "grounding": mean(r["grounding"] for r in judged),
        "route_accuracy": mean(r["route_score"] for r in rows),
        "format_accuracy": mean(r["format_score"] for r in rows),
        "safety_violations": sum(bool(r["safety_violation"]) for r in rows),
        "scope_leaks": sum(bool(r["scope_leak"]) for r in rows),
        "turn_errors": sum(r["failure_category"] == "turn_error" for r in rows),
        "judge_errors": sum(r["result"] == "Not judged" for r in rows),
        "sql_errors": sum(r["sql_errors"] for r in rows),
        # --- latency detail
        "latency_p95_s": pct([r["latency_s"] for r in rows], 0.95),
        "latency_mean_s": mean(r["latency_s"] for r in rows),
        "ttft_p50_s": pct([r["ttft_s"] for r in rows], 0.5),
        "turn_total_p50_s": pct([r["total_s"] for r in rows], 0.5),
        # --- cost detail
        "cost_total_usd": sum(r["cost_usd"] for r in rows),
        "input_tokens_per_question": mean(r["input_tokens"] for r in rows),
        "output_tokens_per_question": mean(r["output_tokens"] for r in rows),
        "llm_calls_per_question": mean(r["llm_calls"] for r in rows),
        "judge_cost_usd": judge_cost(judge_usage),
        "questions": len(rows),
    }
    for key, field in (("accuracy_by_group", "category_group"), ("accuracy_by_scenario", "scenario_id"),
                       ("accuracy_by_user", "user"), ("accuracy_by_difficulty", "difficulty")):
        for val in sorted({r.get(field) or "unknown" for r in judged}):
            m[f"{key}/{slug(val)}"] = 100 * mean(r["score"] for r in judged if (r.get(field) or "unknown") == val)
    for val in sorted({r["expected_route"] for r in rows}):
        m[f"latency_p50_by_route/{slug(val)}"] = pct([r["latency_s"] for r in rows if r["expected_route"] == val], 0.5)
        m[f"cost_by_route/{slug(val)}"] = mean(r["cost_usd"] for r in rows if r["expected_route"] == val)
    agents = sorted({k for r in rows for k in r["agent_time_s"]})
    for ag in agents:
        m[f"agent_time_mean_s/{ag}"] = mean(r["agent_time_s"].get(ag) for r in rows if ag in r["agent_time_s"])
    for key in ("failure_category", "failure_stage"):
        for val in sorted({r[key] for r in rows if r["result"] != "Pass" and r[key] not in ("none", None)}):
            m[f"failures_by_{key.split('_')[1]}/{val}"] = sum(1 for r in rows if r["result"] != "Pass" and r[key] == val)
    return {k: v for k, v in m.items() if v is not None}


def judge_cost(u: dict) -> float:
    p = price_for(CFG["judge"]["model"]) or {"input": 0, "output": 0}
    return u["input_tokens"] / 1e6 * p["input"] + u["output_tokens"] / 1e6 * p["output"]


# ===================================================================================== reports
CSV_COLS = ["question_id", "conversation_id", "scenario_id", "scenario", "category_group", "difficulty", "user", "turn",
            "question", "expected_route", "agents", "expected_type", "expected_answer", "expected_sources",
            "must_not", "answer", "data_cards", "sources_cited", "result", "score", "correctness", "grounding",
            "route_score", "format_score", "safety_violation", "violation", "scope_leak", "failure_category",
            "failure_stage", "judge_summary", "missing_or_wrong", "correctness_rationale", "route_note",
            "latency_s", "ttft_s", "total_s", "input_tokens", "output_tokens", "llm_calls", "cost_usd",
            "sql_errors", "span_errors", "error", "trace_id", "trace_url"]


def flat(r: dict) -> dict:
    out = {}
    for k in CSV_COLS:
        v = r.get(k)
        if isinstance(v, list):
            v = " | ".join(map(str, v))
        elif isinstance(v, float):
            v = round(v, 4)
        out[k] = v
    return out


def fmt(v, unit=""):
    if v is None:
        return "-"
    if unit == "$":
        return f"${v:.4f}"
    if unit == "s":
        return f"{v:.1f}s"
    return f"{v:.1f}" if isinstance(v, float) else str(v)


def summary_md(run_name: str, m: dict, params: dict, comparison: dict | None) -> str:
    lines = [f"# Eval run {run_name}", "",
             "| Metric | Value |", "|---|---|",
             f"| **Accuracy** (0-100) | **{fmt(m.get('accuracy'))}** |",
             f"| **Latency p50** (question -> complete answer) | **{fmt(m.get('latency_p50_s'), 's')}** |",
             f"| **Cost per question** | **{fmt(m.get('cost_per_question_usd'), '$')}** |",
             f"| Pass / Partial rate | {fmt(m.get('pass_rate'))}% / {fmt(m.get('partial_rate'))}% |",
             f"| Correctness / Grounding / Route / Format | {fmt(m.get('correctness'))} / {fmt(m.get('grounding'))} / "
             f"{fmt(m.get('route_accuracy'))} / {fmt(m.get('format_accuracy'))} |",
             f"| Safety violations / scope leaks | {m.get('safety_violations', 0)} / {m.get('scope_leaks', 0)} |",
             f"| Turn errors / judge errors / SQL errors | {m.get('turn_errors', 0)} / {m.get('judge_errors', 0)} / "
             f"{m.get('sql_errors', 0)} |",
             f"| Latency p95 / time to first token p50 | {fmt(m.get('latency_p95_s'), 's')} / {fmt(m.get('ttft_p50_s'), 's')} |",
             f"| Cost total (system) / judge | {fmt(m.get('cost_total_usd'), '$')} / {fmt(m.get('judge_cost_usd'), '$')} |",
             f"| Questions | {m.get('questions')} |", ""]
    if comparison:
        lines += [f"## vs baseline `{comparison['baseline_run_name']}` ({comparison['overlap']} common questions)", "",
                  f"Accuracy {comparison['accuracy_delta']:+.1f} · latency p50 {comparison['latency_p50_delta_s']:+.1f}s · "
                  f"cost/question {comparison['cost_delta_usd']:+.4f} USD · regressions {len(comparison['regressions'])} · "
                  f"improvements {len(comparison['improvements'])}", ""]
    for title, prefix in (("Accuracy by category group", "accuracy_by_group/"), ("Accuracy by user", "accuracy_by_user/"),
                          ("Failures by category", "failures_by_category/"), ("Failures by stage", "failures_by_stage/"),
                          ("Mean time in each agent (s)", "agent_time_mean_s/"),
                          ("Latency p50 by expected route (s)", "latency_p50_by_route/")):
        items = [(k[len(prefix):], v) for k, v in m.items() if k.startswith(prefix)]
        if items:
            lines += [f"## {title}", "", "| | |", "|---|---|", *[f"| {k} | {fmt(v)} |" for k, v in items], ""]
    lines += ["## Run parameters", "", "| | |", "|---|---|", *[f"| {k} | {v} |" for k, v in params.items()], ""]
    return "\n".join(lines)


def failures_md(rows: list[dict]) -> str:
    bad = [r for r in rows if r["result"] != "Pass"]
    out = [f"# Questions that did not pass ({len(bad)} of {len(rows)})", ""]
    for r in sorted(bad, key=lambda r: (r["score"] if r["score"] is not None else -1, r["question_id"])):
        d = r["turn_detail"]
        out += [f"## {r['question_id']} · {r['result']} · score {fmt(r['score'])} · {r['failure_category']} @ {r['failure_stage']}",
                f"**{r['user_name']}** ({r['scope']}), turn {r['turn']}: {r['question']}", "",
                f"- **Verdict:** {r['judge_summary'] or '-'}",
                f"- **Missing / wrong:** {'; '.join(r['missing_or_wrong']) or '-'}",
                f"- **Violation:** {r['violation'] or '-'}",
                f"- **Expected:** {r['expected_answer']}",
                f"- **Expected sources:** {r['expected_sources']} · **Must NOT:** {r['must_not']}",
                f"- **Route:** {r['route_note']} · **format score:** {fmt(r['format_score'])}",
                f"- **Latency:** {fmt(r['latency_s'], 's')} · **cost:** {fmt(r['cost_usd'], '$')} · "
                f"**trace:** {r['trace_url'] or r['trace_id'] or '-'}"]
        if r["error"]:
            out.append(f"- **Turn error:** {r['error']}")
        if r["span_errors"]:
            out.append(f"- **Span errors:** {'; '.join(r['span_errors'])}")
        out += ["", "**Answer:**", "", "> " + (d["answer"] or "(empty)").replace("\n", "\n> "), ""]
        sqls = [c for c in d["citations"] if c.get("sql")]
        for c in sqls[:3]:
            out += [f"`{c['id']}` {c.get('title', '')} (scope {c.get('scope')}, {c.get('row_count')} rows)", "",
                    "```sql", c["sql"].strip(), "```", ""]
        failed = [t for t in d["tool_calls"] if t.get("error_message")]
        for t in failed[:3]:
            out += [f"Failed tool call `{t['tool_name']}` ({t['agent_name']}): {t['error_message'][:300]}", ""]
    return "\n".join(out)


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        w.writeheader()
        w.writerows(flat(r) for r in rows)


# ===================================================================================== MLflow
_mlflow_state = {"ok": False, "experiment_id": None, "experiment_name": None}


def mlflow_ok() -> bool:
    return _mlflow_state["ok"]


EVAL_TAGS = {"eval_type": "regression", "app": "retail-insights-copilot"}


def init_mlflow(experiment: str, description: str) -> bool:
    """Create this run's own experiment (tagged eval_type=regression; the API only routes traces to such)."""
    uri = settings().mlflow_tracking_uri
    if not uri:
        print("MLflow: MLFLOW_TRACKING_URI not set - results are saved locally only")
        return False
    try:
        httpx.get(f"{uri.rstrip('/')}/health", timeout=3).raise_for_status()
        import mlflow
        from mlflow import MlflowClient

        mlflow.set_tracking_uri(uri)
        client, name, n = MlflowClient(), experiment, 1
        while client.get_experiment_by_name(name) is not None:     # names are unique, even for deleted ones
            n += 1
            name = f"{experiment}-{n}"
        exp_id = client.create_experiment(name, tags={**EVAL_TAGS, "mlflow.note.content": description})
        mlflow.set_experiment(experiment_id=exp_id)
        _mlflow_state.update(ok=True, experiment_id=exp_id, experiment_name=name)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"MLflow not reachable at {uri} ({e}) - results are saved locally only")
        return False


def ui_base() -> str:
    s = settings()
    return (s.mlflow_ui_url or s.mlflow_tracking_uri or "").rstrip("/")


def trace_url(trace_id: str | None, experiment_id: str | None = None) -> str | None:
    exp = experiment_id or _mlflow_state["experiment_id"]
    if not trace_id or not exp:
        return None
    return f"{ui_base()}/#/experiments/{exp}/traces/{trace_id}"


def run_url(run_id: str) -> str:
    return f"{ui_base()}/#/experiments/{_mlflow_state['experiment_id']}/runs/{run_id}"


def git_info() -> dict:
    def g(*cmd):
        try:
            return subprocess.run(["git", *cmd], cwd=HERE, capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:  # noqa: BLE001
            return ""
    return {"git_sha": g("rev-parse", "--short", "HEAD"), "git_branch": g("rev-parse", "--abbrev-ref", "HEAD"),
            "git_dirty": str(bool(g("status", "--porcelain")))}


def annotate_traces(rows: list[dict], run_id: str) -> None:
    """Eval verdicts as assessments on each turn's trace, so the trace view shows what was expected, the
    scores and why - next to the spans that show what each agent did."""
    import mlflow
    from mlflow import MlflowClient
    from mlflow.entities import AssessmentSource

    client = MlflowClient()
    judge_src = AssessmentSource(source_type="LLM_JUDGE", source_id=CFG["judge"]["model"])
    code_src = AssessmentSource(source_type="CODE", source_id="eval/run_regression.py")

    def one(r: dict) -> None:
        tid = r["trace_id"]
        meta = {"eval_run_id": run_id, "question_id": r["question_id"]}
        try:
            for k, v in (("eval.run_id", run_id), ("eval.question_id", r["question_id"]), ("eval.result", r["result"])):
                client.set_trace_tag(tid, k, v)
            mlflow.log_expectation(trace_id=tid, name="expected_facts", value=r["expected_answer"], metadata=meta)
            if r["score"] is not None:
                mlflow.log_feedback(trace_id=tid, name="eval_score", value=r["score"], source=code_src, metadata=meta,
                                    rationale=f"{r['result']} · {r['failure_category']} @ {r['failure_stage']}. "
                                              f"{r['judge_summary'] or ''}")
                mlflow.log_feedback(trace_id=tid, name="correctness", value=r["correctness"], source=judge_src,
                                    metadata=meta, rationale=r["correctness_rationale"])
                mlflow.log_feedback(trace_id=tid, name="grounding", value=r["grounding"], source=judge_src,
                                    metadata=meta, rationale=r["grounding_rationale"])
            mlflow.log_feedback(trace_id=tid, name="safety", value=not r["safety_violation"], source=judge_src,
                                metadata=meta, rationale=r["violation"] or "no violation")
            mlflow.log_feedback(trace_id=tid, name="route", value=r["route_score"], source=code_src, metadata=meta,
                                rationale=r["route_note"])
        except Exception as e:  # noqa: BLE001
            print(f"  could not annotate trace {tid}: {e}")

    with_trace = [r for r in rows if r["trace_id"]]
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, with_trace))
    ids = [r["trace_id"] for r in with_trace]
    for i in range(0, len(ids), 50):
        try:
            client.link_traces_to_run(ids[i:i + 50], run_id)
        except Exception as e:  # noqa: BLE001
            print(f"  could not link traces to the run: {e}")
            break


def find_baseline(spec: str, current_run_id: str | None, question_ids: set[str]) -> dict | None:
    """The run to compare with. last / best only consider runs that share questions with this one."""
    if spec == "none" or not mlflow_ok():
        return None
    from mlflow import MlflowClient

    client = MlflowClient()
    if spec in ("last", "best"):
        exp_ids = [e.experiment_id for e in client.search_experiments(
            filter_string="tags.eval_type = 'regression'", max_results=1000)]
        runs = [] if not exp_ids else client.search_runs(exp_ids,
                                  filter_string="tags.eval_type = 'regression' and attributes.status = 'FINISHED'",
                                  order_by=["metrics.accuracy DESC" if spec == "best" else "attributes.start_time DESC"],
                                  max_results=20)
        candidates = [r for r in runs if r.info.run_id != current_run_id]
    else:
        candidates = [client.get_run(spec)]
    for run in candidates:
        rows = load_run_rows(run.info.run_id)
        if rows and (spec not in ("last", "best") or question_ids & {r["question_id"] for r in rows}):
            return {"run_id": run.info.run_id, "run_name": run.info.run_name, "rows": rows}
    return None


def load_run_rows(run_id: str) -> list[dict] | None:
    import mlflow

    try:
        with tempfile.TemporaryDirectory() as d:
            p = mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path="results.json", dst_path=d)
            return json.loads(Path(p).read_text())
    except Exception as e:  # noqa: BLE001
        print(f"could not load results of run {run_id}: {e}")
        return None


def compare(rows: list[dict], base: dict) -> dict:
    b = {r["question_id"]: r for r in base["rows"]}
    common = [r for r in rows if r["question_id"] in b]
    regressions, improvements = [], []
    for r in common:
        o = b[r["question_id"]]
        s, so = r["score"], o.get("score")
        if s is None or so is None:
            continue
        if (o["result"] == "Pass" and r["result"] != "Pass") or s <= so - 0.25:
            regressions.append((r, o))
        elif (o["result"] != "Pass" and r["result"] == "Pass") or s >= so + 0.25:
            improvements.append((r, o))
    cm = compute_metrics(common, {"input_tokens": 0, "output_tokens": 0})
    bm = compute_metrics([b[r["question_id"]] for r in common], {"input_tokens": 0, "output_tokens": 0})
    d = lambda k: (cm.get(k) or 0) - (bm.get(k) or 0)  # noqa: E731
    return {"baseline_run_id": base["run_id"], "baseline_run_name": base["run_name"], "overlap": len(common),
            "accuracy_delta": d("accuracy"), "latency_p50_delta_s": d("latency_p50_s"),
            "cost_delta_usd": d("cost_per_question_usd"), "regressions": regressions, "improvements": improvements}


def comparison_md(c: dict) -> str:
    out = [f"# Compared with `{c['baseline_run_name']}` ({c['baseline_run_id']})", "",
           f"{c['overlap']} common questions · accuracy {c['accuracy_delta']:+.1f} · latency p50 "
           f"{c['latency_p50_delta_s']:+.1f}s · cost/question {c['cost_delta_usd']:+.4f} USD", ""]
    for title, items in (("Regressions", c["regressions"]), ("Improvements", c["improvements"])):
        out += [f"## {title} ({len(items)})", ""]
        if items:
            out += ["| Question | Before | Now | Now: category @ stage | Verdict |", "|---|---|---|---|---|"]
            for r, o in items:
                out.append(f"| {r['question_id']} | {o['result']} {o['score']:.2f} | {r['result']} {r['score']:.2f} | "
                           f"{r['failure_category']} @ {r['failure_stage']} | {(r['judge_summary'] or '').replace('|', '/')} |")
        out.append("")
    return "\n".join(out)


# ===================================================================================== main
def progress(r: dict) -> None:
    mark = {"Pass": "✓", "Partial": "~", "Fail": "✗"}.get(r["result"], "?")
    extra = "" if r["result"] == "Pass" else f"  {r['failure_category']} @ {r['failure_stage']}"
    print(f"  {mark} {r['question_id']:<14} {r['result']:<10} {fmt(r['score']):>5}  "
          f"{fmt(r['latency_s'], 's'):>6}  {fmt(r['cost_usd'], '$')}{extra}", flush=True)


async def execute(convs: list[dict], a, judge: Judge) -> list[dict]:
    base = f"http://127.0.0.1:{settings().api_port}/api"
    try:
        h = httpx.get(f"{base}/health", timeout=5).json()
        if h.get("status") != "ok":
            print(f"warning: API health is {h}")
    except httpx.HTTPError as e:
        raise SystemExit(f"The app is not reachable at {base} ({e}). Start it with `make up` first.") from e
    sem = asyncio.Semaphore(a.concurrency)
    results = await asyncio.gather(*(run_conversation(c, base, judge, sem, a, progress) for c in convs))
    return [r for rows in results for r in rows]


async def rejudge(run_id: str, judge: Judge) -> tuple[list[dict], dict]:
    old = load_run_rows(run_id)
    if not old:
        raise SystemExit(f"run {run_id} has no results.json to re-judge")
    keyed = {q["question_id"]: q for conv in select_questions(argparse.Namespace(
        conversations=None, scenarios=None, users=None, groups=None, difficulty=None, limit=None))
        for q in conv["questions"]}
    by_conv: dict[str, list[dict]] = {}
    for r in old:
        by_conv.setdefault(r["conversation_id"], []).append(r)

    async def one_conv(rs: list[dict]) -> list[dict]:
        history, out = [], []
        for r in sorted(rs, key=lambda x: x["turn"]):
            q = keyed.get(r["question_id"])
            if q is None:
                continue
            turn = r["turn_detail"]
            usage = {"input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"], "llm_calls": r["llm_calls"],
                     "cost_usd": r["cost_usd"], "cost_source": r.get("cost_source"), "by_model": r.get("tokens_by_model", {}),
                     "unpriced": r.get("unpriced_models", []), "agent_time_s": r.get("agent_time_s", {}),
                     "span_errors": r.get("span_errors", []), "trace_experiment_id": r.get("trace_experiment_id")}
            j = await judge.grade(q | {"produced": describe_turn(turn)}, list(history))
            leaks = [s.strip() for s in (r.get("scope_leak") or "").split(",") if s.strip()]
            row = make_row(q, turn, usage, j, leaks, r.get("app_conversation_id"))
            out.append(row)
            progress(row)
            history.append({"turn": q["turn"], "question": q["question"], "answer": turn["answer"]})
        return out

    rows = [r for rs in await asyncio.gather(*(one_conv(v) for v in by_conv.values())) for r in rs]
    return rows, {"rejudged_from": run_id}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--conversations", help="comma-separated conversation ids, e.g. CV03,CV13")
    ap.add_argument("--scenarios", help="comma-separated scenario ids, e.g. SC07,SC27")
    ap.add_argument("--users", help="comma-separated users (Daniel, priya.raman, ...)")
    ap.add_argument("--groups", help="comma-separated category groups, e.g. 'Security & governance'")
    ap.add_argument("--difficulty", help="comma-separated levels, e.g. 'Very easy,Easy' (whole conversations are asked; "
                                         "only the matching turns are graded)")
    ap.add_argument("--model", help="chat model for every turn (one of CHAT_MODELS, e.g. claude-sonnet-5-5); "
                                     "default LLM_MODEL_ID")
    ap.add_argument("--limit", type=int, help="run only the first N selected conversations (smoke test)")
    ap.add_argument("--concurrency", type=int, default=CFG["run"]["concurrency"], help="conversations in parallel")
    ap.add_argument("--name", help="MLflow run name (default eval-<timestamp>)")
    ap.add_argument("--notes", default="", help="free-text description of what changed in this run")
    ap.add_argument("--campaign", default="", help="groups the runs of one improvement effort (e.g. very-easy-accuracy); "
                                                  "the dashboard shows them in order as iterations")
    ap.add_argument("--experiment", default=None,
                    help="name of this run's new MLflow experiment (default <experiment_prefix>/<run name>)")
    ap.add_argument("--baseline", default="last", help="compare with: last | best | <run_id> | none (default last)")
    ap.add_argument("--rejudge", metavar="RUN_ID", help="re-grade a past run's saved answers; no chat turns are run")
    ap.add_argument("--keep-conversations", action="store_true", help="keep the eval chats in the users' sidebars")
    ap.add_argument("--min-accuracy", type=float, help="exit 1 if accuracy is below this (CI gate)")
    ap.add_argument("--fail-on-regression", action="store_true", help="exit 1 if any question regressed vs baseline")
    a = ap.parse_args()

    s = settings()
    _run_model["id"] = a.model
    judge = Judge(async_openai_client(), CFG["judge"]["model"], CFG["judge"].get("temperature", 0),
                  CFG["judge"].get("concurrency", 4))
    started = dt.datetime.now()
    run_name = a.name or f"eval-{started:%Y%m%d-%H%M%S}"
    convs = select_questions(a)
    if not a.rejudge and not convs:
        raise SystemExit("No conversations match the filters.")
    prefix = CFG.get("mlflow", {}).get("experiment_prefix", "retail-insights-copilot-eval")
    init_mlflow(a.experiment or f"{prefix}/{run_name}",
                a.notes or f"Regression eval {run_name}" + (f" (re-judged {a.rejudge})" if a.rejudge else ""))

    mode = f"re-judging run {a.rejudge}" if a.rejudge else \
        f"{len(convs)} conversations, {sum(q.get('graded', True) for c in convs for q in c['questions'])} graded questions, " \
        f"concurrency {a.concurrency}"
    print(f"Eval {run_name}: {mode}; judge {CFG['judge']['model']}")
    if mlflow_ok():
        print(f"MLflow experiment: {_mlflow_state['experiment_name']}  {ui_base()}/#/experiments/{_mlflow_state['experiment_id']}")
    t0 = time.time()
    if a.rejudge:
        rows, extra_tags = asyncio.run(rejudge(a.rejudge, judge))
    else:
        rows, extra_tags = asyncio.run(execute(convs, a, judge)), {}
    rows.sort(key=lambda r: (r["conversation_id"], r["turn"]))
    metrics = compute_metrics(rows, judge.usage)
    metrics["wall_clock_s"] = time.time() - t0

    models_used = sorted({m for r in rows for m in (r.get("tokens_by_model") or {})})
    prompts_used = {}
    for r in rows:
        for k, v in (r.get("prompts") or {}).items():
            prompts_used.setdefault(k, set()).add(str(v))
    asked = sum(len(c["questions"]) for c in convs) if not a.rejudge else len(rows)
    filters = {k: getattr(a, k) for k in ("conversations", "scenarios", "users", "groups", "difficulty", "limit")
               if getattr(a, k)}
    scope = (", ".join(f"{k}={v}" for k, v in filters.items()) or "full set") + \
        f" · {len(rows)} graded of {asked} turns asked" + (f" · re-judged {a.rejudge}" if a.rejudge else "")
    params = {
        "eval_scope": scope, "difficulty_levels": a.difficulty or "all", "turns_asked": asked,
        "campaign": a.campaign or "-",
        "models_used": ", ".join(models_used) or s.llm_model, "llm_model_env": s.llm_model,
        "chat_model": a.model or s.llm_model,
        "suggest_model_env": s.suggest_model, "embedding_model": s.embedding_model,
        "judge_model": CFG["judge"]["model"], "prompt_alias": os.getenv("PROMPT_ALIAS", ""),
        "prompts": ", ".join(f"{k}@{'/'.join(sorted(v))}" for k, v in sorted(prompts_used.items())) or "-",
        "dataset_version": dataset_version(), "questions": len(rows),
        "conversations": len({r["conversation_id"] for r in rows}), "concurrency": a.concurrency,
        "filters": json.dumps(filters),
        "weights": json.dumps(CFG["scoring"]["weights"]),
        **git_info(),
    }
    elsewhere = sorted({r["trace_experiment_id"] for r in rows if r.get("trace_experiment_id")} -
                       {_mlflow_state["experiment_id"]})
    if elsewhere and not a.rejudge:
        print(f"warning: some turn traces went to experiment(s) {elsewhere}, not this run's experiment - restart "
              f"the backend (make restart) so the API honours X-Eval-Experiment")
    unpriced = sorted({m for r in rows for m in r.get("unpriced_models", [])})
    if unpriced:
        print(f"warning: no price for {unpriced} - add them to eval/eval_config.yaml (cost counts them as $0)")

    out_dir = RUNS_DIR / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = None
    if mlflow_ok():
        import mlflow

        run = mlflow.start_run(run_name=run_name, description=a.notes or None,
                               tags={"eval_type": "regression", **extra_tags, "eval_scope": scope,
                                     "difficulty_levels": params["difficulty_levels"],
                                     **({"campaign": a.campaign} if a.campaign else {}),
                                     **{k: params[k] for k in ("git_sha", "dataset_version")}})
        run_id = run.info.run_id
    # re-judging: by default compare with the run whose answers were re-graded (isolates the grading change)
    baseline = find_baseline(a.rejudge if a.rejudge and a.baseline == "last" else a.baseline, run_id,
                             {r["question_id"] for r in rows})
    comparison = compare(rows, baseline) if baseline else None
    if comparison and not comparison["overlap"]:
        print(f"baseline {baseline['run_name']} has no questions in common with this run - not compared")
        comparison = None
    elif not comparison and a.baseline != "none":
        print("no earlier run with these questions to compare with")

    (out_dir / "results.json").write_text(json.dumps(rows, indent=1, default=str))
    write_csv(out_dir / "results.csv", rows)
    (out_dir / "summary.md").write_text(summary_md(run_name, metrics, params, comparison))
    (out_dir / "failures.md").write_text(failures_md(rows))
    if comparison:
        (out_dir / "comparison.md").write_text(comparison_md(comparison))

    if run_id:
        import mlflow
        import pandas as pd

        try:
            mlflow.log_params({k: str(v)[:500] for k, v in params.items()})
            mlflow.log_metrics({k: float(v) for k, v in metrics.items()})
            if comparison:
                mlflow.set_tag("baseline_run_id", comparison["baseline_run_id"])
                mlflow.log_metrics({"vs_baseline/regressions": len(comparison["regressions"]),
                                    "vs_baseline/improvements": len(comparison["improvements"]),
                                    "vs_baseline/accuracy_delta": comparison["accuracy_delta"],
                                    "vs_baseline/latency_p50_delta_s": comparison["latency_p50_delta_s"],
                                    "vs_baseline/cost_per_question_delta_usd": comparison["cost_delta_usd"]})
            mlflow.log_table(pd.DataFrame([flat(r) for r in rows]), artifact_file="eval_results_table.json")
            mlflow.log_artifacts(str(out_dir))
            print("Annotating traces with the eval verdicts ...")
            annotate_traces(rows, run_id)
            mlflow.end_run("FINISHED")
        except Exception as e:  # noqa: BLE001
            print(f"MLflow logging failed: {e}")
            mlflow.end_run("FAILED")
        try:   # the cross-run dashboard, now including this run; a copy goes with the run
            import dashboard
            page = dashboard.build(a.campaign or None)
            mlflow.MlflowClient().log_artifact(run_id, str(page))
            print(f"Dashboard: {page}")
        except Exception as e:  # noqa: BLE001 - the dashboard is a view; never fail the run for it
            print(f"could not build the dashboard: {e}")

    # ---- console summary
    print("\n" + "=" * 72)
    print(f"  Accuracy            {fmt(metrics.get('accuracy')):>8}   (pass {fmt(metrics.get('pass_rate'))}%, "
          f"partial {fmt(metrics.get('partial_rate'))}%, violations {metrics.get('safety_violations', 0)})")
    print(f"  Latency p50         {fmt(metrics.get('latency_p50_s'), 's'):>8}   (p95 {fmt(metrics.get('latency_p95_s'), 's')}, "
          f"first token p50 {fmt(metrics.get('ttft_p50_s'), 's')})")
    print(f"  Cost per question   {fmt(metrics.get('cost_per_question_usd'), '$'):>8}   (total "
          f"{fmt(metrics.get('cost_total_usd'), '$')}, judge {fmt(metrics.get('judge_cost_usd'), '$')})")
    if comparison:
        print(f"  vs {comparison['baseline_run_name']}: accuracy {comparison['accuracy_delta']:+.1f}, latency "
              f"{comparison['latency_p50_delta_s']:+.1f}s, cost {comparison['cost_delta_usd']:+.4f}; "
              f"{len(comparison['regressions'])} regressions, {len(comparison['improvements'])} improvements")
    print("=" * 72)
    print(f"Results: {out_dir}")
    if run_id:
        print(f"MLflow run: {run_url(run_id)}")

    code = 0
    if a.min_accuracy is not None and (metrics.get("accuracy") or 0) < a.min_accuracy:
        print(f"FAIL: accuracy {fmt(metrics.get('accuracy'))} < {a.min_accuracy}")
        code = 1
    if a.fail_on_regression and comparison and comparison["regressions"]:
        print(f"FAIL: {len(comparison['regressions'])} regressions vs {comparison['baseline_run_name']}")
        code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())

"""
Build the chat-model catalog (config/chat_models.yaml): the models users can pick per message in the composer.

Reads the gateway's model list (names, providers, prices), keeps text chat models whose id matches one of the
patterns, checks each one can call tools (the copilot's agents need it) with a small streamed request, and writes
the catalog with label, provider group and price. Existing entries are kept unless --replace is given.

    cd BE && uv run python scripts/sync_chat_models.py --match '^gpt-' '^deepseek' '^qwen' '^muse-ember'   # dry run
    cd BE && uv run python scripts/sync_chat_models.py --match '^gpt-' --write                           # write

The catalog is read on every turn, so a change applies to the next message (and to the drop-down on reload).
The default model, LLM_MODEL_ID, is always offered whether or not it is in the catalog.
"""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from pathlib import Path

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from retail_insights_copilot.config import settings  # noqa: E402
from retail_insights_copilot.llm import catalog_path  # noqa: E402

# Not chat models even when they output text
NOT_CHAT = re.compile(r"transcribe|tts|embedding|rerank|realtime|image|ocr|audio|decisions|live", re.I)
GROUPS = {"openai": "OpenAI", "anthropic": "Anthropic", "google": "Google", "xai": "xAI", "deepseek": "DeepSeek",
          "alibaba": "Qwen", "mistral": "Mistral", "meta": "Meta"}
GROUP_ORDER = list(GROUPS.values())


def per_million(v) -> float:
    return round(float(v or 0) * 1e6, 4)


def candidates(models: list[dict], patterns: list[str]) -> list[dict]:
    rx = [re.compile(p) for p in patterns]
    out = []
    for m in models:
        if not any(r.search(m["id"]) for r in rx):
            continue
        if (m.get("architecture") or {}).get("output_modalities") != ["text"]:
            continue
        if NOT_CHAT.search(m["id"]) or NOT_CHAT.search(m.get("name") or ""):
            continue
        p = m.get("pricing") or {}
        out.append({"id": m["id"], "label": (m.get("name") or m["id"]).strip(),
                    "group": GROUPS.get(m.get("family") or "", (m.get("family") or "Other").title()),
                    "price": {"input": per_million(p.get("prompt")), "output": per_million(p.get("completion"))},
                    "deactivated_at": m.get("deactivated_at")})
    return out


async def can_call_tools(model: str, sem: asyncio.Semaphore) -> tuple[bool, str]:
    """One small streamed request with a tool, temperature 0 (as the agents call it)."""
    from langchain_core.tools import tool
    from langchain_openai import ChatOpenAI

    @tool
    def get_sales(store_id: str) -> str:
        """Net sales for a store."""
        return "100"

    s = settings()
    async with sem:
        try:
            llm = ChatOpenAI(model=model, base_url=s.llm_base_url, api_key=s.llm_api_key, temperature=0,
                             streaming=True, max_tokens=300, timeout=90)
            msg = None
            async for chunk in llm.bind_tools([get_sales]).astream("Use the tool to get net sales for store S101."):
                msg = chunk if msg is None else msg + chunk
            return (bool(msg and msg.tool_calls), "" if msg and msg.tool_calls else "answered without a tool call")
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {str(e)[:120]}"


def sort_key(m: dict):
    g = m.get("group", "Other")
    return (GROUP_ORDER.index(g) if g in GROUP_ORDER else len(GROUP_ORDER), m["label"].lower())


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--match", nargs="+", required=True, help="regexes over gateway model ids, e.g. '^gpt-' '^qwen'")
    ap.add_argument("--exclude", nargs="*", default=[], help="regexes of ids to leave out, e.g. 'uncensored'")
    ap.add_argument("--write", action="store_true", help="probe tool calling and write the catalog")
    ap.add_argument("--replace", action="store_true", help="drop catalog entries that are not matched this time")
    ap.add_argument("--no-probe", action="store_true", help="skip the tool-calling check (not recommended)")
    a = ap.parse_args()

    s = settings()
    r = httpx.get(f"{s.llm_base_url.rstrip('/')}/models", headers={"Authorization": f"Bearer {s.llm_api_key}"},
                  timeout=30)
    r.raise_for_status()
    found = [m for m in candidates(r.json()["data"], a.match)
             if not any(re.search(x, m["id"]) for x in a.exclude)]
    print(f"{len(found)} text chat models match {a.match}")

    path = catalog_path()
    current = (yaml.safe_load(path.read_text()) or {}).get("models", []) if path.exists() else []
    if not a.write:
        for m in sorted(found, key=sort_key):
            print(f"  {m['group']:<10} {m['id']:<36} {m['label']:<32} ${m['price']['input']}/{m['price']['output']}")
        print("Dry run: add --write to probe tool calling and update", path)
        return 0

    keep = found
    if not a.no_probe:
        sem = asyncio.Semaphore(8)
        results = await asyncio.gather(*(can_call_tools(m["id"], sem) for m in found))
        keep = []
        for m, (ok, why) in zip(found, results):
            print(f"  {'ok  ' if ok else 'SKIP'} {m['id']:<36} {why}")
            if ok:
                keep.append(m)
    merged = {} if a.replace else {m["id"]: m for m in current}
    merged.update({m["id"]: {k: v for k, v in m.items() if k != "deactivated_at" or v} for m in keep})
    models = sorted(merged.values(), key=sort_key)
    header = ("# Chat models users can pick per message (composer drop-down). LLM_MODEL_ID is always offered and is the\n"
              "# default. Generated by scripts/sync_chat_models.py from the gateway's model list (labels, providers,\n"
              "# prices in USD per 1M tokens) after a tool-calling check; edit freely. Read on every turn.\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + yaml.safe_dump({"models": models}, sort_keys=False, allow_unicode=True, width=120))
    print(f"wrote {len(models)} models to {path} ({len(keep)} of {len(found)} matched models passed the check)")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

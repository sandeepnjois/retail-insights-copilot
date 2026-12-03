"""Output material: everything a generated file may draw on, i.e. what the user has seen in this conversation.

    app.messages (active branch: questions, answers, citations with their rows, charts)
  + this turn's sources and charts, staged by the orchestrator (not saved yet when the Report Builder runs)
  + images generated earlier in the conversation
      ──► Material: exchanges (Q + A), sources D1.. / S1.. / U1.., charts C1.., images I1..

Each turn numbers its sources from 1, so ids are renumbered across the conversation (the same source cited in
two turns gets one id) and the answers' [ids] are rewritten to match. Charts keep their Vega-Lite spec with the
data names rewritten to the new ids.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from insights_copilot.agents.citations import citation_key

_CITE = re.compile(r"\[([DSUM]\d+)\]")
SAMPLE_ROWS = 5
DIGEST_ANSWER_CHARS = 1800


@dataclass
class Source:
    id: str
    kind: str                       # kpi | sql | knowledge | doc | doc_sql | ...
    title: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    truncated: bool = False
    tables: list[str] = field(default_factory=list)
    excerpt: str = ""
    origin: str = ""                # human-readable provenance (document id + section, file + location, tables)


@dataclass
class ChartRef:
    id: str
    title: str
    description: str
    spec: dict
    source_ids: list[str]


@dataclass
class ImageRef:
    id: str
    file_id: str
    storage_key: str
    title: str
    prompt: str = ""


@dataclass
class Exchange:
    question: str
    answer: str


@dataclass
class Material:
    title: str = ""
    exchanges: list[Exchange] = field(default_factory=list)
    sources: dict[str, Source] = field(default_factory=dict)
    charts: dict[str, ChartRef] = field(default_factory=dict)
    images: dict[str, ImageRef] = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return not (self.exchanges or self.sources)

    def numbers(self) -> list[float]:
        """Every number the user has seen: data cells, and numbers written in questions, answers and excerpts."""
        out: list[float] = []
        for s in self.sources.values():
            for r in s.rows:
                for v in r.values():
                    if isinstance(v, bool):
                        continue
                    if isinstance(v, (int, float)):
                        out.append(float(v))
                    elif isinstance(v, str):
                        out += numbers_in(v)
            out += numbers_in(f"{s.title} {s.excerpt}")
        for e in self.exchanges:
            out += numbers_in(e.question) + numbers_in(e.answer)
        for c in self.charts.values():
            out += numbers_in(f"{c.title} {c.description}")
        return out

    def digest(self) -> str:
        """What the Report Builder's LLM sees: the conversation, then every source, chart and image by id."""
        parts = [f"# Conversation: {self.title or 'untitled'}"]
        if not self.exchanges:
            parts.append("(no questions answered yet)")
        for i, e in enumerate(self.exchanges, 1):
            ans = e.answer if len(e.answer) <= DIGEST_ANSWER_CHARS else e.answer[:DIGEST_ANSWER_CHARS] + " […]"
            parts.append(f"## Q{i}: {e.question}\n{ans}")
        parts.append("# Sources (reference by id; the renderer attaches the real rows)")
        if not self.sources:
            parts.append("(none)")
        for s in self.sources.values():
            head = f"- {s.id} [{s.kind}] {s.title}"
            if s.rows:
                more = "+" if s.truncated else ""
                head += f" ({len(s.rows)}{more} rows)\n    columns: {', '.join(s.columns)}"
                head += f"\n    sample: {json.dumps(s.rows[:SAMPLE_ROWS], default=str)}"
            elif s.excerpt:
                head += f"\n    excerpt: \"{s.excerpt[:400]}\""
            if s.origin:
                head += f"\n    from: {s.origin}"
            parts.append(head)
        parts.append("# Charts the user saw (reuse with chart_id)")
        parts += [f"- {c.id}: {c.title} (data {', '.join(c.source_ids)}) {c.description}".rstrip()
                  for c in self.charts.values()] or ["(none)"]
        if self.images:
            parts.append("# Generated images (use with image_id)")
            parts += [f"- {i.id}: {i.title}" for i in self.images.values()]
        return "\n".join(parts)


_NUM = re.compile(r"(?<![\w.])[-−]?\$?\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM.finditer(text or ""):
        raw = m.group(0).replace("−", "-").replace("$", "").replace(",", "")
        try:
            out.append(float(raw))
        except ValueError:
            continue
    return out


def _rewrite_names(spec: Any, mapping: dict[str, str]) -> Any:
    if isinstance(spec, dict):
        out = {}
        for k, v in spec.items():
            if k == "data" and isinstance(v, dict) and isinstance(v.get("name"), str):
                out[k] = {**v, "name": mapping.get(v["name"], v["name"])}
            else:
                out[k] = _rewrite_names(v, mapping)
        return out
    if isinstance(spec, list):
        return [_rewrite_names(x, mapping) for x in spec]
    return spec


def _origin(c: dict) -> str:
    if c.get("kind") == "knowledge":
        return f"{c.get('doc_id', '')} section {c.get('section', '')} v{c.get('version', '')}".strip()
    if c.get("kind") == "model":
        return f"model estimate: {c.get('model_name', '')} v{c.get('model_version', '')} (not actuals)"
    if c.get("kind") in ("doc", "doc_sql"):
        return f"{c.get('filename') or ', '.join(c.get('files', []))} {c.get('location', '')}".strip()
    return ", ".join(c.get("tables", []))


class MaterialBuilder:
    def __init__(self, title: str = ""):
        self.m = Material(title=title)
        self._by_key: dict[str, str] = {}
        self._n = {"D": 0, "S": 0, "U": 0, "M": 0}

    def _add_source(self, c: dict) -> str | None:
        old = str(c.get("id", ""))
        prefix = old[:1] if old[:1] in self._n else "D"
        key = citation_key(c)
        if key in self._by_key:
            return self._by_key[key]
        self._n[prefix] += 1
        new = f"{prefix}{self._n[prefix]}"
        res = c.get("result") or {}
        self.m.sources[new] = Source(
            id=new, kind=str(c.get("kind") or "sql"), title=str(c.get("title") or new),
            columns=list(res.get("columns") or []), rows=list(res.get("rows") or []),
            truncated=bool(res.get("truncated")), tables=list(c.get("tables") or []),
            excerpt=str(c.get("excerpt") or c.get("content") or "")[:1200], origin=_origin(c))
        self._by_key[key] = new
        return new

    def add_turn(self, question: str, answer: str, citations: list[dict], charts: list[dict]) -> None:
        mapping: dict[str, str] = {}
        for c in citations:
            new = self._add_source(c)
            if new and c.get("id"):
                mapping[str(c["id"])] = new
        for ch in charts:
            if ch.get("format") != "vega-lite" or not isinstance(ch.get("spec"), dict):
                continue
            cid = f"C{len(self.m.charts) + 1}"
            srcs = [mapping.get(s, s) for s in ch.get("source_ids") or []]
            self.m.charts[cid] = ChartRef(cid, str(ch.get("title") or cid), str(ch.get("description") or ""),
                                          _rewrite_names(ch["spec"], mapping), srcs)
        text = _CITE.sub(lambda mt: f"[{mapping.get(mt.group(1), mt.group(1))}]", answer or "")
        if question or text:
            self.m.exchanges.append(Exchange(question.strip(), text.strip()))

    def add_messages(self, messages: list[dict]) -> None:
        """The active branch, oldest first: {role, content}. Pairs each answer with the question before it; a
        question still being answered is kept as `pending` (see add_staged)."""
        question = ""
        for msg in messages:
            content = msg.get("content") or []
            text = "\n".join(b.get("text", "") for b in content if b.get("type") == "text").strip()
            if msg.get("role") == "user":
                question = text
            elif msg.get("role") == "assistant" and (text or content):
                self.add_turn(question, text,
                              [b for b in content if b.get("type") == "citation"],
                              [b for b in content if b.get("type") == "chart"])
                question = ""
        self.pending = question

    def add_staged(self, staged: dict | None, question: str | None = None) -> None:
        """This turn's sources and charts so far (the answer isn't written yet)."""
        question = question if question is not None else getattr(self, "pending", "")
        if staged and (staged.get("citations") or staged.get("charts")):
            self.add_turn(question, "", staged.get("citations") or [], staged.get("charts") or [])
            if self.m.exchanges and not self.m.exchanges[-1].answer:
                self.m.exchanges[-1].answer = "(being answered now: the sources above were returned this turn)"
        elif question:
            self.m.exchanges.append(Exchange(question, "(being answered now)"))

    def add_images(self, rows: list[dict]) -> None:
        for r in rows:
            iid = f"I{len(self.m.images) + 1}"
            self.m.images[iid] = ImageRef(iid, str(r["file_id"]), r["storage_key"], r["title"],
                                          (r.get("meta") or {}).get("prompt", ""))

    def build(self) -> Material:
        return self.m

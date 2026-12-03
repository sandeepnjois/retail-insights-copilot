"""Knowledge ingestion: parse the pack's markdown documents, chunk by section, embed, save to tenant.kb_*.

Documents are markdown with YAML front matter (doc_id, title, version, effective_date, owner, applies_to,
related_kpis, related_docs, classification). Chunking follows the document's own structure, because answers are
cited by section ("<doc_id> Section 5.4"):
  * a `##` section with `###` subsections -> its intro text (if any) + one chunk per subsection
  * a `##` section without subsections    -> one chunk
Each chunk is embedded together with its document title and heading path, so a section
like "5.4 Vendor or DC supply disruption" is retrievable even when its body never repeats
the document's subject.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import yaml
from pgvector.psycopg import register_vector

from insights_copilot.config import REPO_ROOT
from insights_copilot.llm import embed
from insights_copilot.usecase import usecase

_SECTION = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.*)$")


@dataclass
class Chunk:
    chunk_id: str
    section_number: str | None
    section_title: str
    heading_path: str
    content: str
    chunk_order: int


@dataclass
class KnowledgeDoc:
    meta: dict
    title: str
    path: Path
    sha256: str
    chunks: list[Chunk] = field(default_factory=list)


def _split_heading(text: str) -> tuple[str | None, str]:
    m = _SECTION.match(text.strip())
    return (m.group(1), m.group(2).strip()) if m else (None, text.strip())


def parse_document(path: Path) -> KnowledgeDoc:
    raw = path.read_text()
    _, front, body = raw.split("---", 2)
    meta = yaml.safe_load(front)
    doc_id = str(meta["doc_id"])
    doc = KnowledgeDoc(meta=meta, title=meta["title"], path=path, sha256=hashlib.sha256(raw.encode()).hexdigest())

    sections: list[dict] = []            # [{h2, intro, subs:[{h3, lines}]}]
    for line in body.strip().splitlines():
        if line.startswith("# "):
            continue                     # document title (already in metadata)
        if line.startswith("## "):
            sections.append({"h2": line[3:].strip(), "intro": [], "subs": []})
        elif line.startswith("### ") and sections:
            sections[-1]["subs"].append({"h3": line[4:].strip(), "lines": []})
        elif sections:
            (sections[-1]["subs"][-1]["lines"] if sections[-1]["subs"] else sections[-1]["intro"]).append(line)

    order = 0

    def add(num, title, path_parts, lines):
        nonlocal order
        content = "\n".join(lines).strip()
        if not content:
            return
        key = num or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
        order += 1
        doc.chunks.append(Chunk(f"{doc_id}#{key}", num, title, " › ".join([doc_id, *path_parts]), content, order))

    for s in sections:
        n2, t2 = _split_heading(s["h2"])
        add(n2, t2, [s["h2"]], s["intro"])
        for sub in s["subs"]:
            n3, t3 = _split_heading(sub["h3"])
            add(n3, t3, [s["h2"], sub["h3"]], [f"### {sub['h3']}", *sub["lines"]])
    return doc


def readable_by(meta: dict, grants: dict[str, list[str]]) -> list[str]:
    """Who may read a document: everyone it applies to, plus personas granted it in the pack's personas.yaml."""
    granted = [p for p, docs in grants.items() if str(meta["doc_id"]) in docs]
    return sorted(set(meta.get("applies_to", [])) | set(granted))


def load_knowledge(conn: psycopg.Connection, verbose: bool = True) -> dict:
    """(Re)load every document in the pack's knowledge folder into tenant.kb_documents / tenant.kb_chunks."""
    register_vector(conn)
    uc = usecase()
    grants = (yaml.safe_load(uc.file("seed", "personas.yaml").read_text()) or {}).get("knowledge", {}) or {}
    docs = [parse_document(p) for p in sorted(uc.file(uc.knowledge.folder).rglob(uc.knowledge.pattern))]
    chunks = [(d, c) for d in docs for c in d.chunks]
    vectors = embed([f"{d.title}\n{c.heading_path}\n\n{c.content}" for d, c in chunks]) if chunks else []

    def rel(p: Path) -> str:
        return str(p.relative_to(REPO_ROOT)) if p.is_relative_to(REPO_ROOT) else str(p)

    with conn.cursor() as cur:
        cur.execute("TRUNCATE tenant.kb_chunks, tenant.kb_documents")
        for d in docs:
            m = d.meta
            cur.execute("""
                INSERT INTO tenant.kb_documents (doc_id, title, version, effective_date, next_review, owner,
                    applies_to, readable_by, related_kpis, related_docs, classification, source_path, content_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (str(m["doc_id"]), d.title, str(m.get("version", "1")), m.get("effective_date"), m.get("next_review"),
                 m.get("owner"), m.get("applies_to", []), readable_by(m, grants), m.get("related_kpis", []),
                 m.get("related_docs", []), m.get("classification"), rel(d.path), d.sha256))
        cur.executemany("""
            INSERT INTO tenant.kb_chunks (chunk_id, doc_id, section_number, section_title, heading_path, content,
                                          readable_by, chunk_order, token_estimate, embedding)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(c.chunk_id, str(d.meta["doc_id"]), c.section_number, c.section_title, c.heading_path, c.content,
              readable_by(d.meta, grants), c.chunk_order, len(c.content) // 4, v)
             for (d, c), v in zip(chunks, vectors, strict=True)])
    if verbose:
        for d in docs:
            print(f"  {d.meta['doc_id']!s:<14} {len(d.chunks):>2} chunks  readable_by={readable_by(d.meta, grants)}")
    return {"documents": len(docs), "chunks": len(chunks)}

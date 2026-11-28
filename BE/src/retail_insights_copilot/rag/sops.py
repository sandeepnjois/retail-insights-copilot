"""SOP ingestion: parse markdown SOPs, chunk by section, embed, store in tenant.sop_*.

Chunking follows the document's own structure, because SOP answers are cited by section
("SOP-SM-001 Section 5.4"):
  * a `##` section with `###` subsections -> its intro text (if any) + one chunk per subsection
  * a `##` section without subsections    -> one chunk
Each chunk is embedded together with its document title and heading path, so a section
like "5.4 Vendor or DC supply disruption" is retrievable even when its body never repeats
the SOP's subject.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
import yaml
from pgvector.psycopg import register_vector

from retail_insights_copilot.config import BE_ROOT, REPO_ROOT
from retail_insights_copilot.llm import embed

SOP_DIR = REPO_ROOT / "data" / "sops"
PERSONA_SEED = BE_ROOT / "db" / "app" / "seed" / "personas.yaml"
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
class SopDoc:
    meta: dict
    title: str
    path: Path
    sha256: str
    chunks: list[Chunk] = field(default_factory=list)


def _split_heading(text: str) -> tuple[str | None, str]:
    m = _SECTION.match(text.strip())
    return (m.group(1), m.group(2).strip()) if m else (None, text.strip())


def parse_sop(path: Path) -> SopDoc:
    raw = path.read_text()
    _, front, body = raw.split("---", 2)
    meta = yaml.safe_load(front)
    sop_id = meta["sop_id"]
    doc = SopDoc(meta=meta, title=meta["title"], path=path, sha256=hashlib.sha256(raw.encode()).hexdigest())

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
        doc.chunks.append(Chunk(f"{sop_id}#{key}", num, title, " › ".join([sop_id, *path_parts]), content, order))

    for s in sections:
        n2, t2 = _split_heading(s["h2"])
        add(n2, t2, [s["h2"]], s["intro"])
        for sub in s["subs"]:
            n3, t3 = _split_heading(sub["h3"])
            add(n3, t3, [s["h2"], sub["h3"]], [f"### {sub['h3']}", *sub["lines"]])
    return doc


def readable_by(meta: dict, persona_sops: dict[str, list[str]]) -> list[str]:
    """Who may read an SOP: everyone it applies to, plus personas granted it in personas.yaml."""
    granted = [p for p, sops in persona_sops.items() if meta["sop_id"] in sops]
    return sorted(set(meta.get("applies_to", [])) | set(granted))


def load_sops(conn: psycopg.Connection, verbose: bool = True) -> dict:
    """(Re)load every SOP under data/sops into tenant.sop_documents / tenant.sop_chunks."""
    register_vector(conn)
    persona_sops = yaml.safe_load(PERSONA_SEED.read_text()).get("sops", {})
    docs = [parse_sop(p) for p in sorted(SOP_DIR.rglob("SOP-*.md"))]
    chunks = [(d, c) for d in docs for c in d.chunks]
    vectors = embed([f"{d.title}\n{c.heading_path}\n\n{c.content}" for d, c in chunks])

    with conn.cursor() as cur:
        cur.execute("TRUNCATE tenant.sop_chunks, tenant.sop_documents")
        for d in docs:
            m = d.meta
            cur.execute("""
                INSERT INTO tenant.sop_documents (sop_id, title, version, effective_date, next_review, owner,
                    applies_to, readable_by, related_kpis, related_sops, classification, source_path, content_sha256)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (m["sop_id"], d.title, str(m["version"]), m["effective_date"], m.get("next_review"), m["owner"],
                 m.get("applies_to", []), readable_by(m, persona_sops), m.get("related_kpis", []),
                 m.get("related_sops", []), m.get("classification"), str(d.path.relative_to(REPO_ROOT)), d.sha256))
        cur.executemany("""
            INSERT INTO tenant.sop_chunks (chunk_id, sop_id, section_number, section_title, heading_path, content,
                                           readable_by, chunk_order, token_estimate, embedding)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [(c.chunk_id, d.meta["sop_id"], c.section_number, c.section_title, c.heading_path, c.content,
              readable_by(d.meta, persona_sops), c.chunk_order, len(c.content) // 4, v)
             for (d, c), v in zip(chunks, vectors, strict=True)])
    if verbose:
        for d in docs:
            print(f"  {d.meta['sop_id']:<11} {len(d.chunks):>2} chunks  readable_by={readable_by(d.meta, persona_sops)}")
    return {"documents": len(docs), "chunks": len(chunks)}

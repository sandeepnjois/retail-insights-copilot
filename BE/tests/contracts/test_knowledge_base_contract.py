"""Knowledge base port contract (ports/knowledge.py): persona access, section reads, search shape."""

from __future__ import annotations

import pytest

from retail_insights_copilot.adapters.postgres import PgVectorKnowledgeBase
from retail_insights_copilot.ports.knowledge import KnowledgeDocument, Passage
from retail_insights_copilot.security.scope import UserScope

from conftest import options_or_skip


def scope(persona: str) -> UserScope:
    return UserScope("00000000-0000-0000-0000-000000000000", "contract", "Contract Test", persona, "STORE", "D1",
                     ("S101",))


@pytest.fixture
async def kb(infra_config):
    k = PgVectorKnowledgeBase(**options_or_skip(infra_config, "knowledge_base", "pgvector"))
    if not await k.ping():
        pytest.skip("knowledge base not reachable (make infra db)")
    yield k
    await k.aclose()


async def test_documents_are_limited_to_the_persona(kb):
    sm = {d.doc_id for d in await kb.documents(scope("store_manager"))}
    lead = {d.doc_id for d in await kb.documents(scope("department_lead"))}
    assert {"SOP-SM-001", "SOP-DM-001"} <= sm
    assert "SOP-DM-001" not in lead and lead <= sm
    assert await kb.documents(scope("nobody")) == []
    doc = next(d for d in await kb.documents(scope("store_manager")) if d.doc_id == "SOP-SM-001")
    assert isinstance(doc, KnowledgeDocument) and doc.sections and {"section", "title"} <= set(doc.sections[0])


async def test_a_section_includes_its_subsections_in_order(kb):
    parts = await kb.section(scope("store_manager"), "sop-sm-001", "5")
    assert [p.section for p in parts] == ["5.1", "5.2", "5.3", "5.4", "5.5"]
    assert await kb.section(scope("department_lead"), "SOP-DM-001", "1") == []      # not readable by that persona


async def test_search_returns_ranked_passages_for_the_persona_only(kb):
    vector = [0.001] * 1536            # keyword ranking carries the result; any adapter may also use the vector
    hits = await kb.search(scope("store_manager"), "out of stock vendor delay", vector, 3)
    assert 0 < len(hits) <= 3 and all(isinstance(h, Passage) for h in hits)
    assert [h.score for h in hits] == sorted([h.score for h in hits], reverse=True)
    assert await kb.search(scope("nobody"), "out of stock vendor delay", vector, 3) == []

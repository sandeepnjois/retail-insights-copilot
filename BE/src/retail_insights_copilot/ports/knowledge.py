"""Knowledge base port: the organisation's procedure documents (SOPs, policies), split into numbered sections.

Used by the sop-knowledge MCP server. Today: pgvector + Postgres full-text in the tenant database. Alternatives: Azure
AI Search, OpenSearch / Elasticsearch, Pinecone, Qdrant, Vertex AI Search - each an adapter.

Contract:
  * Access: only documents the caller's persona may read (scope.persona) are listed, searched or read.
  * search() is given both the query text and its embedding; an adapter uses either or both (hybrid is best).
    Results are best first; `score` orders them, `similarity` (0-1, semantic) is informative and may be None.
  * section("5") returns section 5 and its subsections (5.1, 5.2.3, ...) in document order.
  * Loading documents into the index is done by the adapter's provisioning (for pgvector: make db-tenant).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from retail_insights_copilot.security.scope import UserScope


@dataclass(frozen=True)
class KnowledgeDocument:
    doc_id: str
    title: str
    version: str | None = None
    effective_date: str | None = None          # ISO date
    owner: str | None = None
    applies_to: list[str] = field(default_factory=list)
    related_kpis: list[str] = field(default_factory=list)
    sections: list[dict] = field(default_factory=list)     # [{"section": "5.4", "title": "..."}], in order


@dataclass(frozen=True)
class Passage:
    doc_id: str
    doc_title: str
    section: str | None                        # "5.4"
    section_title: str
    heading_path: str                          # "SOP title › 5 Out of stocks › 5.4 Vendor delays"
    content: str
    version: str | None = None
    score: float | None = None
    similarity: float | None = None


class KnowledgeBase(ABC):
    @abstractmethod
    async def documents(self, scope: UserScope) -> list[KnowledgeDocument]: ...

    @abstractmethod
    async def search(self, scope: UserScope, text: str, vector: list[float], k: int) -> list[Passage]: ...

    @abstractmethod
    async def section(self, scope: UserScope, doc_id: str, section: str) -> list[Passage]:
        """The section and its subsections, in order ([] if it doesn't exist or the caller may not read it)."""

    async def data_version(self) -> str:
        """Changes when documents change ('' if unknown)."""
        return ""

    @abstractmethod
    async def ping(self) -> bool: ...

    async def aclose(self) -> None:
        return None

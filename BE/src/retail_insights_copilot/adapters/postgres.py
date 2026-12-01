"""Postgres adapters: the analytics store (row-level security) and the knowledge base (pgvector + full-text).

Provisioning (make db-tenant: BE/db/tenant/*.sql, scripts/load_tenant_data.py) sets up what these rely on:
  * the data schema (default `tenant`) with business descriptions as COMMENTs (they become the catalog)
  * a least-privilege role: SELECT on the schema only, read-only by default, a statement timeout
  * RLS policies on store-scoped tables and on the SOP tables, reading the transaction settings set below
  * sop_documents / sop_chunks with embeddings (pgvector) and a tsvector column

Row scope: every statement runs in a READ ONLY transaction that first sets, transaction-locally,
    app.allowed_stores = 'S101,S102'   app.access_level = STORE | DISTRICT   app.persona = store_manager
and the RLS policies filter on them. Agent SQL can't change them: the SQL guard rejects set_config / current_setting.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import fnmatch
import hashlib
import re
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.ports.analytics import AnalyticsStore, QueryError, QueryResult, TableInfo
from retail_insights_copilot.ports.knowledge import KnowledgeBase, KnowledgeDocument, Passage

if TYPE_CHECKING:
    from retail_insights_copilot.security.scope import UserScope

_PARAM = re.compile(r"(?<!:):([A-Za-z_][A-Za-z0-9_]*)")      # portable :name (not ::casts) -> %(name)s


def jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    return v


def _message(e: psycopg.Error) -> str:
    return getattr(getattr(e, "diag", None), "message_primary", None) or str(e).strip()


class _ScopedPostgres:
    """A lazily opened pool on which every statement runs read-only under a caller's row scope."""

    def __init__(self, host: str, port: int | str, database: str, user: str, password: str, schema: str,
                 pool_max_size: int | str, application_name: str):
        self.schema = schema
        self._conninfo = make_conninfo(host=host, port=int(port), dbname=database, user=user, password=password,
                                       application_name=application_name)
        self._max = int(pool_max_size)
        self._pool: AsyncConnectionPool | None = None
        self._lock: asyncio.Lock | None = None

    async def pool(self) -> AsyncConnectionPool:
        if self._pool is None:
            self._lock = self._lock or asyncio.Lock()
            async with self._lock:
                if self._pool is None:
                    pool = AsyncConnectionPool(self._conninfo, min_size=1, max_size=self._max, open=False,
                                               kwargs={"row_factory": dict_row, "autocommit": True})
                    await pool.open(wait=True)
                    self._pool = pool
        return self._pool

    async def run(self, scope: UserScope | None, sql: str, params: dict | None = None,
                  limit: int | None = None) -> tuple[list[str], list[dict], bool]:
        pool = await self.pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                await conn.execute("SET TRANSACTION READ ONLY")
                await conn.execute(
                    "SELECT set_config('app.allowed_stores', %s, true), set_config('app.access_level', %s, true),"
                    " set_config('app.persona', %s, true), set_config('search_path', %s, true)",
                    (",".join(scope.stores) if scope else "", scope.access_level if scope else "",
                     scope.persona if scope else "", f"{self.schema}, public"))
                cur = await conn.execute(sql, params) if params is not None else await conn.execute(sql)
                cols = [d.name for d in cur.description or []]
                rows = await (cur.fetchmany(limit + 1) if limit else cur.fetchall())
        except psycopg.Error as e:
            raise QueryError(_message(e)) from e
        truncated = bool(limit and len(rows) > limit)
        rows = rows[:limit] if limit else rows
        return cols, [jsonable(dict(r)) for r in rows], truncated

    async def fingerprint(self, include: Callable[[str], bool]) -> str:
        """md5 of the write counters (relation id + inserts / updates / deletes) of the schema's tables that
        `include` accepts. Any load or edit changes it."""
        _, rows, _ = await self.run(None, """
            SELECT relname, relid::text || ':' || n_tup_ins || ':' || n_tup_upd || ':' || n_tup_del AS v
            FROM pg_stat_user_tables WHERE schemaname = %(schema)s ORDER BY relid""", {"schema": self.schema})
        picked = [r["v"] for r in rows if include(r["relname"])]
        return hashlib.md5(",".join(picked).encode()).hexdigest() if picked else ""

    async def ping(self) -> bool:
        try:
            await self.run(None, "SELECT 1")
            return True
        except Exception:  # noqa: BLE001
            return False

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None


class PostgresAnalyticsStore(AnalyticsStore):
    dialect = "postgres"
    forbidden_functions = frozenset({"set_config", "current_setting", "dblink", "dblink_exec", "lo_import",
                                     "lo_export", "query_to_xml", "table_to_xml", "cursor_to_xml", "copy",
                                     "txid_current"})
    forbidden_function_prefixes = ("pg_",)

    def __init__(self, host: str = "localhost", port: int | str = 5432, database: str = "", user: str = "",
                 password: str = "", schema: str = "public", exclude_tables: list[str] | tuple[str, ...] = (),
                 pool_max_size: int | str = 8, application_name: str = "ric-analytics"):
        self.schema = schema
        self.dialect_label = "PostgreSQL"
        self._exclude = tuple(exclude_tables or ())
        self._db = _ScopedPostgres(host, port, database, user, password, schema, pool_max_size, application_name)

    def _offered(self, table: str) -> bool:
        return not any(fnmatch.fnmatchcase(table, p) for p in self._exclude)

    async def catalog(self) -> list[TableInfo]:
        p = {"schema": self.schema}
        _, version, _ = await self._db.run(None, "SELECT current_setting('server_version_num')::int / 10000 AS major")
        self.dialect_label = f"PostgreSQL {version[0]['major']}"
        _, tables, _ = await self._db.run(None, """
            SELECT c.relname AS name, obj_description(c.oid, 'pg_class') AS description,
                   c.relrowsecurity AS store_scoped
            FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %(schema)s AND c.relkind = 'r' ORDER BY c.relname""", p)
        _, cols, _ = await self._db.run(None, """
            SELECT c.relname AS table_name, a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type,
                   col_description(c.oid, a.attnum) AS description
            FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = %(schema)s AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY c.relname, a.attnum""", p)
        _, keys, _ = await self._db.run(None, """
            SELECT rel.relname AS table_name, con.contype AS kind, pg_get_constraintdef(con.oid) AS definition
            FROM pg_constraint con JOIN pg_class rel ON rel.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = rel.relnamespace
            WHERE n.nspname = %(schema)s AND con.contype IN ('p', 'f')""", p)
        out: dict[str, TableInfo] = {
            t["name"]: {"name": t["name"], "description": t["description"], "store_scoped": bool(t["store_scoped"]),
                        "columns": [], "primary_key": None, "foreign_keys": []}
            for t in tables if self._offered(t["name"])}
        for c in cols:
            if c["table_name"] in out:
                col = {"name": c["name"], "type": c["type"]}
                if c["description"]:
                    col["description"] = c["description"]
                out[c["table_name"]]["columns"].append(col)
        for k in keys:
            if k["table_name"] in out:
                if k["kind"] == "p":
                    out[k["table_name"]]["primary_key"] = k["definition"]
                else:
                    out[k["table_name"]]["foreign_keys"].append(k["definition"])
        return list(out.values())

    async def query(self, scope: UserScope, sql: str, params: dict[str, Any] | None = None, *,
                    limit: int | None = None) -> QueryResult:
        if scope is None:
            raise QueryError("A data scope is required.")
        if params is not None:
            sql = _PARAM.sub(r"%(\1)s", sql)
        cols, rows, truncated = await self._db.run(scope, sql, params, limit)
        return QueryResult(cols, rows, truncated)

    async def data_version(self) -> str:
        return await self._db.fingerprint(self._offered)

    async def ping(self) -> bool:
        return await self._db.ping()

    async def aclose(self) -> None:
        await self._db.aclose()


# -- knowledge base ---------------------------------------------------------------------------------------------
HYBRID_SQL = """
WITH q AS (
  SELECT %(emb)s::vector AS e,
         NULLIF(replace(plainto_tsquery('english', %(text)s)::text, ' & ', ' | '), '')::tsquery AS t
),
sem AS (
  SELECT c.chunk_id, row_number() OVER (ORDER BY c.embedding <=> q.e) AS r, 1 - (c.embedding <=> q.e) AS similarity
  FROM sop_chunks c, q ORDER BY c.embedding <=> q.e LIMIT 20
),
kw AS (
  SELECT c.chunk_id, row_number() OVER (ORDER BY ts_rank_cd(c.tsv, q.t) DESC) AS r
  FROM sop_chunks c, q WHERE q.t IS NOT NULL AND c.tsv @@ q.t
  ORDER BY ts_rank_cd(c.tsv, q.t) DESC LIMIT 20
)
SELECT c.chunk_id, c.sop_id, d.title AS sop_title, d.version, c.section_number, c.section_title,
       c.heading_path, c.content,
       round((COALESCE(1.0 / (60 + sem.r), 0) + COALESCE(1.0 / (60 + kw.r), 0))::numeric, 5) AS score,
       round(sem.similarity::numeric, 3) AS similarity
FROM sop_chunks c
JOIN sop_documents d USING (sop_id)
LEFT JOIN sem USING (chunk_id)
LEFT JOIN kw USING (chunk_id)
WHERE sem.chunk_id IS NOT NULL OR kw.chunk_id IS NOT NULL
ORDER BY score DESC
LIMIT %(k)s
"""


def _passage(r: dict) -> Passage:
    return Passage(doc_id=r["sop_id"], doc_title=r["sop_title"], section=r.get("section_number"),
                   section_title=r["section_title"], heading_path=r["heading_path"], content=r["content"],
                   version=r.get("version"), score=r.get("score"), similarity=r.get("similarity"))


class PgVectorKnowledgeBase(KnowledgeBase):
    """SOPs in `<schema>.sop_documents` / `sop_chunks` (embedding vector, tsv tsvector), RLS by persona.
    Ranking: reciprocal-rank fusion (k=60) of the top 20 semantic and top 20 keyword matches."""

    def __init__(self, host: str = "localhost", port: int | str = 5432, database: str = "", user: str = "",
                 password: str = "", schema: str = "public", pool_max_size: int | str = 4,
                 application_name: str = "ric-knowledge"):
        self._db = _ScopedPostgres(host, port, database, user, password, schema, pool_max_size, application_name)

    async def documents(self, scope: UserScope) -> list[KnowledgeDocument]:
        _, rows, _ = await self._db.run(scope, """
            SELECT d.sop_id, d.title, d.version, d.effective_date, d.owner, d.applies_to, d.related_kpis,
                   (SELECT json_agg(json_build_object('section', c.section_number, 'title', c.section_title)
                                    ORDER BY c.chunk_order)
                    FROM sop_chunks c WHERE c.sop_id = d.sop_id) AS sections
            FROM sop_documents d ORDER BY d.sop_id""")
        return [KnowledgeDocument(doc_id=r["sop_id"], title=r["title"], version=r["version"],
                                  effective_date=r["effective_date"], owner=r["owner"],
                                  applies_to=list(r["applies_to"] or []), related_kpis=list(r["related_kpis"] or []),
                                  sections=list(r["sections"] or [])) for r in rows]

    async def search(self, scope: UserScope, text: str, vector: list[float], k: int) -> list[Passage]:
        emb = "[" + ",".join(f"{float(x):.7g}" for x in vector) + "]"
        _, rows, _ = await self._db.run(scope, HYBRID_SQL, {"emb": emb, "text": text, "k": int(k)})
        return [_passage(r) for r in rows]

    async def section(self, scope: UserScope, doc_id: str, section: str) -> list[Passage]:
        _, rows, _ = await self._db.run(scope, """
            SELECT c.sop_id, d.title AS sop_title, d.version, c.section_number, c.section_title, c.heading_path,
                   c.content
            FROM sop_chunks c JOIN sop_documents d USING (sop_id)
            WHERE upper(c.sop_id) = upper(%(sop)s)
              AND (c.section_number = %(sec)s OR c.section_number LIKE %(sec)s || '.%%')
            ORDER BY c.chunk_order""", {"sop": doc_id.strip(), "sec": section})
        return [_passage(r) for r in rows]

    async def data_version(self) -> str:
        return await self._db.fingerprint(lambda t: fnmatch.fnmatchcase(t, "sop_*"))

    async def ping(self) -> bool:
        return await self._db.ping()

    async def aclose(self) -> None:
        await self._db.aclose()


# -- provisioning ------------------------------------------------------------------------------------------
def load_sops(conn: psycopg.Connection, verbose: bool = True) -> dict:
    """Provisioning for PgVectorKnowledgeBase: (re)load every SOP under data/sops into tenant.sop_documents /
    tenant.sop_chunks, embedded with the configured embeddings adapter. Run by scripts/load_tenant_data.py."""
    import yaml
    from pgvector.psycopg import register_vector

    from retail_insights_copilot.config import REPO_ROOT
    from retail_insights_copilot.llm import embed
    from retail_insights_copilot.rag.sops import PERSONA_SEED, SOP_DIR, parse_sop, readable_by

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

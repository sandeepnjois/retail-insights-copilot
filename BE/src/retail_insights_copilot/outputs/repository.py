"""Postgres persistence for generated files (app.generated_files) and the reads that build output material.
Every read is scoped to the owning user."""

from __future__ import annotations

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.chat.repository import _row

COLS = """f.file_id, f.conversation_id, f.message_id, f.kind, f.format, f.title, f.filename, f.content_type,
          f.size_bytes, f.source_ids, f.meta, f.created_at"""


def public(r: dict) -> dict:
    return {k: v for k, v in r.items() if k not in ("storage_key", "storage_bucket", "spec", "tenant_id", "user_id")}


class OutputRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def create(self, *, file_id: str, tenant_id: str, user_id: str, conversation_id: str | None,
                     message_id: str | None, kind: str, fmt: str, title: str, filename: str, content_type: str,
                     size: int, bucket: str, key: str, spec: dict | None, source_ids: list[str], meta: dict) -> dict:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                INSERT INTO app.generated_files AS f (file_id, tenant_id, user_id, conversation_id, message_id, kind,
                       format, title, filename, content_type, size_bytes, storage_bucket, storage_key, spec, source_ids,
                       meta)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {COLS}""",
                (file_id, tenant_id, user_id, conversation_id or None, message_id or None, kind, fmt, title[:200],
                 filename[:255], content_type, size, bucket, key, Jsonb(spec) if spec is not None else None,
                 source_ids, Jsonb(meta)))).fetchone()
        return public(_row(dict(r)))

    async def library(self, user_id: str, limit: int = 200) -> list[dict]:
        """conversation_id is null when the chat that created the file has been deleted."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {COLS.replace("f.conversation_id", "c.conversation_id")}, c.title AS conversation_title
                FROM app.generated_files f LEFT JOIN app.conversations c
                  ON c.conversation_id = f.conversation_id AND c.status <> 'deleted'
                WHERE f.user_id = %s AND f.deleted_at IS NULL
                ORDER BY f.created_at DESC LIMIT %s""", (user_id, limit))).fetchall()
        return [public(_row(dict(r))) for r in rows]

    async def get(self, file_id: str, user_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {COLS}, f.storage_key, f.tenant_id, f.user_id FROM app.generated_files f
                WHERE f.file_id = %s AND f.user_id = %s AND f.deleted_at IS NULL""", (file_id, user_id))).fetchone()
        return _row(dict(r)) if r else None

    async def delete(self, file_id: str, user_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                UPDATE app.generated_files SET deleted_at = now()
                WHERE file_id = %s AND user_id = %s AND deleted_at IS NULL
                RETURNING file_id, storage_key""", (file_id, user_id))).fetchone()
        return _row(dict(r)) if r else None

    # -- output material ------------------------------------------------------------------------
    async def tenant_of(self, user_id: str) -> str:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT tenant_id FROM app.users WHERE user_id = %s", (user_id,))).fetchone()
        if not r:
            raise PermissionError("unknown user")
        return str(r["tenant_id"])

    async def conversation(self, conversation_id: str, user_id: str) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT conversation_id, title FROM app.conversations
                WHERE conversation_id = %s AND user_id = %s AND status <> 'deleted'""",
                (conversation_id, user_id))).fetchone()
        return _row(dict(r)) if r else None

    async def thread(self, conversation_id: str) -> list[dict]:
        """The active branch, oldest first, without the system root and the answer being written now."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT t.message_id, t.role, t.content FROM app.get_thread(%s) t
                WHERE t.role <> 'system' AND t.status <> 'streaming' ORDER BY t.depth""",
                (conversation_id,))).fetchall()
        return [dict(r) for r in rows]

    async def images(self, conversation_id: str, user_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT file_id, storage_key, title, meta FROM app.generated_files
                WHERE conversation_id = %s AND user_id = %s AND kind = 'image' AND deleted_at IS NULL
                ORDER BY created_at""", (conversation_id, user_id))).fetchall()
        return [dict(r) for r in rows]

    async def images_for_message(self, message_id: str) -> int:
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""SELECT count(*)::int AS n FROM app.generated_files
                                              WHERE message_id = %s AND kind = 'image'""", (message_id,))).fetchone()
        return r["n"]

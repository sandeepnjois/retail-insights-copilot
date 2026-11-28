"""Postgres persistence for user uploads (app.user_uploads, app.upload_chunks, app.conversation_uploads).
Every read is scoped to the owning user."""

from __future__ import annotations

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.chat.repository import _row

UPLOAD_COLS = """u.upload_id, u.filename, u.file_ext, u.content_type, u.doc_kind, u.size_bytes, u.status, u.error,
                 u.page_count, u.char_count, u.chunk_count, u.tables, u.summary, u.metadata, u.created_at,
                 u.processed_at"""


def vector_literal(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


class UploadRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    # -- write ------------------------------------------------------------------------------------
    async def create(self, *, upload_id: str, user: dict, filename: str, ext: str, content_type: str,
                     doc_kind: str, size: int, sha256: str, bucket: str, key: str) -> dict:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                INSERT INTO app.user_uploads AS u (upload_id, tenant_id, user_id, filename, file_ext, content_type,
                       doc_kind, size_bytes, sha256, storage_bucket, storage_key)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING {UPLOAD_COLS}""",
                (upload_id, user["tenant_id"], user["user_id"], filename, ext, content_type, doc_kind, size, sha256,
                 bucket, key))).fetchone()
        return {**_row(dict(r)), "conversations": []}

    async def insert_chunks(self, upload_id: str, chunks: list, vectors: list[list[float]]) -> None:
        async with self.pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
            await cur.execute("DELETE FROM app.upload_chunks WHERE upload_id = %s", (upload_id,))  # idempotent retry
            await cur.executemany("""
                INSERT INTO app.upload_chunks (upload_id, chunk_no, location, page_number, heading, content,
                                               token_estimate, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)""",
                [(upload_id, c.chunk_no, c.location, c.page_number, (c.heading or "")[:500] or None, c.content,
                  max(1, len(c.content) // 4), vector_literal(v)) for c, v in zip(chunks, vectors, strict=True)])

    async def mark_ready(self, upload_id: str, *, page_count: int, char_count: int, chunk_count: int,
                         tables: list[dict], summary: str | None, metadata: dict) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("""
                UPDATE app.user_uploads SET status = 'ready', error = NULL, page_count = %s, char_count = %s,
                       chunk_count = %s, tables = %s, summary = %s, metadata = metadata || %s, processed_at = now()
                WHERE upload_id = %s AND status = 'processing'""",
                (page_count, char_count, chunk_count, Jsonb(tables), summary, Jsonb(metadata), upload_id))

    async def mark_failed(self, upload_id: str, error: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("""UPDATE app.user_uploads SET status = 'failed', error = %s, processed_at = now()
                                  WHERE upload_id = %s AND status = 'processing'""", (error[:1000], upload_id))

    async def delete(self, upload_id: str, user_id: str) -> dict | None:
        """Soft-delete (the row stays for chat history) and purge the extracted text. Returns the row so
        the caller can remove the objects."""
        async with self.pool.connection() as conn, conn.transaction():
            r = await (await conn.execute("""
                UPDATE app.user_uploads SET status = 'deleted', deleted_at = now(), tables = '[]'
                WHERE upload_id = %s AND user_id = %s AND status <> 'deleted'
                RETURNING upload_id, tenant_id, user_id""", (upload_id, user_id))).fetchone()
            if r:
                await conn.execute("DELETE FROM app.upload_chunks WHERE upload_id = %s", (upload_id,))
        return _row(dict(r)) if r else None

    async def attach(self, conversation_id: str, upload_ids: list[str], message_id: str) -> None:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.executemany("""
                INSERT INTO app.conversation_uploads (conversation_id, upload_id, message_id) VALUES (%s, %s, %s)
                ON CONFLICT (conversation_id, upload_id) DO NOTHING""",
                [(conversation_id, u, message_id) for u in upload_ids])

    # -- read -------------------------------------------------------------------------------------
    async def get(self, upload_id: str, user_id: str, include_deleted: bool = False) -> dict | None:
        async with self.pool.connection() as conn:
            r = await (await conn.execute(f"""
                SELECT {UPLOAD_COLS}, u.storage_key FROM app.user_uploads u
                WHERE u.upload_id = %s AND u.user_id = %s AND (%s OR u.status <> 'deleted')""",
                (upload_id, user_id, include_deleted))).fetchone()
        return _row(dict(r)) if r else None

    async def library(self, user_id: str, limit: int = 200) -> list[dict]:
        """The user's uploads, newest first, with the chats each one is attached to."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {UPLOAD_COLS},
                       COALESCE((SELECT json_agg(json_build_object('conversation_id', c.conversation_id,
                                                 'title', c.title, 'attached_at', cu.attached_at)
                                                 ORDER BY cu.attached_at DESC)
                                 FROM app.conversation_uploads cu JOIN app.conversations c USING (conversation_id)
                                 WHERE cu.upload_id = u.upload_id AND c.status = 'active'), '[]') AS conversations
                FROM app.user_uploads u
                WHERE u.user_id = %s AND u.status <> 'deleted'
                ORDER BY u.created_at DESC LIMIT %s""", (user_id, limit))).fetchall()
        return [_row(dict(r)) for r in rows]

    async def for_conversation(self, conversation_id: str, user_id: str) -> list[dict]:
        """Files attached to a chat (oldest first), excluding deleted ones."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {UPLOAD_COLS}, cu.attached_at FROM app.conversation_uploads cu
                JOIN app.user_uploads u USING (upload_id)
                JOIN app.conversations c USING (conversation_id)
                WHERE cu.conversation_id = %s AND c.user_id = %s AND u.status <> 'deleted'
                ORDER BY cu.attached_at, u.filename""", (conversation_id, user_id))).fetchall()
        return [_row(dict(r)) for r in rows]

    async def owned(self, upload_ids: list[str], user_id: str) -> list[dict]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(f"""
                SELECT {UPLOAD_COLS} FROM app.user_uploads u
                WHERE u.upload_id = ANY(%s::uuid[]) AND u.user_id = %s AND u.status <> 'deleted'""",
                (upload_ids, user_id))).fetchall()
        return [_row(dict(r)) for r in rows]

    async def statuses(self, upload_ids: list[str]) -> dict[str, str]:
        async with self.pool.connection() as conn:
            rows = await (await conn.execute(
                "SELECT upload_id::text AS id, status FROM app.user_uploads WHERE upload_id = ANY(%s::uuid[])",
                (upload_ids,))).fetchall()
        return {r["id"]: r["status"] for r in rows}

    async def pending(self) -> list[dict]:
        """Uploads left 'processing' (e.g. the API restarted mid-ingestion), to resume."""
        async with self.pool.connection() as conn:
            rows = await (await conn.execute("""
                SELECT upload_id, tenant_id, user_id, filename, storage_key FROM app.user_uploads
                WHERE status = 'processing' ORDER BY created_at""")).fetchall()
        return [_row(dict(r)) for r in rows]

"""Ingestion: original file (object store) -> searchable chunks + queryable tables.

    upload ──► object store: original                      (API request, synchronous)
          ──► background task:
                extract (page / slide / section / sheet)     uploads/extract.py
                sheets -> Parquet -> object store             uploads/tables.py
                chunk -> embed -> app.upload_chunks           pgvector + full-text
                1-2 sentence summary (LLM)                    shown to the orchestrator
                status: processing -> ready | failed

The background task runs in the API process. If the API restarts mid-way, resume_pending() picks
the upload up again from the original in the object store.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import PurePath

from retail_insights_copilot.config import settings
from retail_insights_copilot.llm import aembed, async_openai_client
from retail_insights_copilot.uploads import storage
from retail_insights_copilot.uploads.extract import (Extracted, UnsupportedFile, chunk_sections, extract,
                                                     sheet_section, slug)
from retail_insights_copilot.uploads.repository import UploadRepository
from retail_insights_copilot.uploads.tables import to_parquet

log = logging.getLogger("uploads.ingest")
EMBED_BATCH = 64
MAX_CHUNKS = 2000                       # ~3.5M characters; beyond that the file is cut (with a warning)


def table_names(filename: str, sheets: list[str]) -> list[str]:
    stem = slug(PurePath(filename).stem, 28) or "upload"
    names, seen = [], set()
    for i, sheet in enumerate(sheets, start=1):
        base = stem if len(sheets) == 1 else f"{stem}_{slug(sheet, 24) or f'sheet{i}'}"
        name, n = base, 2
        while name in seen:
            name, n = f"{base}_{n}", n + 1
        seen.add(name)
        names.append(name)
    return names


async def _summarise(filename: str, ex: Extracted, chunks) -> str | None:
    head = "\n\n".join(c.content for c in chunks[:6])[:3500]
    if not head.strip():
        return None
    try:
        r = await async_openai_client().chat.completions.create(
            model=settings().llm_model, max_tokens=110, temperature=0,
            messages=[{"role": "system", "content": "Describe the uploaded file in 1-2 plain sentences for an analyst: "
                                                    "what it is, which entities / period it covers and what data or "
                                                    "topics it contains. No preamble."},
                      {"role": "user", "content": f"File: {filename} ({ex.doc_kind}, {ex.page_count} "
                                                  f"{'sheets' if ex.doc_kind == 'spreadsheet' else 'pages/sections'})\n\n{head}"}])
        return (r.choices[0].message.content or "").strip()[:600] or None
    except Exception as e:  # noqa: BLE001 - a summary is a nice-to-have
        log.warning("summary failed for %s: %s", filename, e)
        return None


class Ingestor:
    def __init__(self, repo: UploadRepository, concurrency: int = 2):
        self.repo = repo
        self._sem = asyncio.Semaphore(concurrency)
        self._tasks: set[asyncio.Task] = set()

    def start(self, upload: dict, data: bytes | None = None) -> None:
        """Process in the background (data=None: read the original back from the object store)."""
        task = asyncio.create_task(self._run(upload, data))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def resume_pending(self) -> int:
        pending = await self.repo.pending()
        for u in pending:
            log.info("resuming ingestion of %s (%s)", u["filename"], u["upload_id"])
            self.start(u)
        return len(pending)

    async def _run(self, upload: dict, data: bytes | None) -> None:
        uid, name = upload["upload_id"], upload["filename"]
        async with self._sem:
            try:
                if data is None:
                    data = await asyncio.to_thread(storage.get_bytes, upload["storage_key"])
                await self._ingest(upload, data)
            except UnsupportedFile as e:
                await self.repo.mark_failed(uid, str(e))
            except Exception as e:  # noqa: BLE001
                log.exception("ingestion failed for %s", uid)
                await self.repo.mark_failed(uid, f"Processing failed ({type(e).__name__}). Try uploading again.")

    async def _ingest(self, upload: dict, data: bytes) -> None:
        uid, name = upload["upload_id"], upload["filename"]
        ex = await asyncio.to_thread(extract, data, name)
        prefix = storage.upload_prefix(upload["tenant_id"], upload["user_id"], uid)

        sections, tables = list(ex.sections), []
        for t, tname in zip(ex.tables, table_names(name, [t.sheet for t in ex.tables]), strict=True):
            parquet, cols = await asyncio.to_thread(to_parquet, t.frame)
            key = f"{prefix}tables/{tname}.parquet"
            await storage.aput_bytes(key, parquet, "application/vnd.apache.parquet")
            tables.append({"name": tname, "sheet": t.sheet, "columns": cols, "row_count": len(t.frame),
                           "storage_key": key})
            sections.append(sheet_section(tname, t.sheet, t.frame, cols))

        chunks = chunk_sections(sections)
        if len(chunks) > MAX_CHUNKS:
            ex.warnings.append(f"very long file: only the first {MAX_CHUNKS} chunks are searchable")
            chunks = chunks[:MAX_CHUNKS]
        if not chunks:
            raise UnsupportedFile("No text or data could be extracted from this file"
                                  + (f" ({ex.warnings[0]})." if ex.warnings else "."))
        vectors: list[list[float]] = []
        for i in range(0, len(chunks), EMBED_BATCH):
            batch = chunks[i:i + EMBED_BATCH]
            vectors += await aembed([f"{name}\n{c.location}{' · ' + c.heading if c.heading else ''}\n\n{c.content}"
                                     for c in batch])
        await self.repo.insert_chunks(uid, chunks, vectors)
        summary = await _summarise(name, ex, chunks)
        await self.repo.mark_ready(uid, page_count=ex.page_count, char_count=sum(len(s.text) for s in ex.sections),
                                   chunk_count=len(chunks), tables=tables, summary=summary,
                                   metadata={"warnings": ex.warnings})
        log.info("ingested %s: %d chunks, %d tables", name, len(chunks), len(tables))

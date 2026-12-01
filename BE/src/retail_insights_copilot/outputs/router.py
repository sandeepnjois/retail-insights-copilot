"""Generated files API: the user's created files (library), downloads and previews.

  GET    /api/outputs                       files the copilot created for the user, newest first
  GET    /api/outputs/{id}/content          download (streamed from the object store); ?inline=1 to preview images
  DELETE /api/outputs/{id}                  remove from the library (the object is deleted)

Files are created during chat turns by the Report Builder agent (mcp_servers/outputs.py); each one also appears
in the answer that created it as a `file` content block.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from retail_insights_copilot.outputs.repository import OutputRepository
from retail_insights_copilot.uploads import storage

log = logging.getLogger("outputs.api")
router = APIRouter(prefix="/api", tags=["outputs"])


async def _user(request: Request) -> dict:
    return await request.app.state.current_user(request)


User = Annotated[dict, Depends(_user)]


def _repo(request: Request) -> OutputRepository:
    return request.app.state.outputs


@router.get("/outputs")
async def library(request: Request, user: User) -> list[dict]:
    return await _repo(request).library(user["user_id"])


@router.get("/outputs/{file_id}/content")
async def download(request: Request, user: User, file_id: uuid.UUID, inline: bool = False) -> StreamingResponse:
    f = await _repo(request).get(str(file_id), user["user_id"])
    if not f:
        raise HTTPException(404, "File not found.")
    try:
        body, length = await asyncio.to_thread(storage.open_stream, f["storage_key"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, "File storage is unavailable.") from e

    def chunks():
        try:
            yield from body.iter_chunks(chunk_size=256 * 1024)
        finally:
            body.close()

    disposition = "inline" if inline and f["format"] == "png" else "attachment"
    headers = {"Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(f['filename'])}",
               "Cache-Control": "private, max-age=86400"}       # files never change once created
    if length:
        headers["Content-Length"] = str(length)
    return StreamingResponse(chunks(), media_type=f["content_type"], headers=headers)


@router.delete("/outputs/{file_id}", status_code=204)
async def delete(request: Request, user: User, file_id: uuid.UUID) -> None:
    r = await _repo(request).delete(str(file_id), user["user_id"])
    if not r:
        raise HTTPException(404, "File not found.")
    try:
        await storage.adelete_prefix(r["storage_key"].rsplit("/", 1)[0] + "/")
    except Exception:  # noqa: BLE001 - the row is gone from the library; log the orphaned object
        log.exception("could not delete the object of generated file %s", file_id)

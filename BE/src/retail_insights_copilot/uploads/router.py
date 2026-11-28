"""User uploads API: the user's file library, and the files attached to a chat.

  POST   /api/uploads                          multipart `file` -> stored, processed in the background
  GET    /api/uploads                          the user's library, newest first (with the chats using each file)
  GET    /api/uploads/{id}                     one upload (poll while status = processing)
  GET    /api/uploads/{id}/content             download the original (streamed from the object store)
  DELETE /api/uploads/{id}                     remove from the library: objects + extracted text are purged
  GET    /api/conversations/{id}/uploads       files attached to a chat

Files are attached to a chat by sending a message with `attachment_ids` (see api/main.py); from
then on every turn of that conversation can use them through the Document Analyst agent.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from retail_insights_copilot.config import settings
from retail_insights_copilot.uploads import storage
from retail_insights_copilot.uploads.extract import UnsupportedFile, check_file
from retail_insights_copilot.uploads.ingest import Ingestor
from retail_insights_copilot.uploads.repository import UploadRepository

log = logging.getLogger("uploads.api")
router = APIRouter(prefix="/api", tags=["uploads"])


async def _user(request: Request) -> dict:
    return await request.app.state.current_user(request)


User = Annotated[dict, Depends(_user)]


def _repo(request: Request) -> UploadRepository:
    return request.app.state.uploads


def _public(u: dict) -> dict:
    out = {k: v for k, v in u.items() if k != "storage_key"}
    out["tables"] = [{k: v for k, v in t.items() if k != "storage_key"} for t in u.get("tables") or []]
    return out


@router.post("/uploads", status_code=201)
async def upload(request: Request, user: User, file: UploadFile) -> dict:
    s = settings()
    limit = s.upload_max_mb * 1024 * 1024
    name = (file.filename or "upload").replace("\\", "/").rsplit("/", 1)[-1].strip()[:255] or "upload"
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"File is too large (max {s.upload_max_mb} MB).")
    if not data:
        raise HTTPException(422, "The file is empty.")
    try:
        ext, kind, ctype = check_file(name, data[:8192])
    except UnsupportedFile as e:
        raise HTTPException(415, str(e)) from e

    upload_id = str(uuid.uuid4())
    key = f"{storage.upload_prefix(user['tenant_id'], user['user_id'], upload_id)}original.{ext}"
    sha = hashlib.sha256(data).hexdigest()
    try:
        await storage.aput_bytes(key, data, ctype, {"sha256": sha, "upload-id": upload_id})
    except Exception as e:  # noqa: BLE001
        log.exception("object store write failed")
        raise HTTPException(503, "File storage is unavailable. Is the object store running (make infra)?") from e
    row = await _repo(request).create(upload_id=upload_id, user=user, filename=name, ext=ext, content_type=ctype,
                                      doc_kind=kind, size=len(data), sha256=sha, bucket=storage.bucket(), key=key)
    ingestor: Ingestor = request.app.state.ingestor
    ingestor.start({"upload_id": upload_id, "tenant_id": user["tenant_id"], "user_id": user["user_id"],
                    "filename": name, "storage_key": key}, data)
    return _public(row)


@router.get("/uploads")
async def library(request: Request, user: User) -> list[dict]:
    return [_public(u) for u in await _repo(request).library(user["user_id"])]


@router.get("/uploads/{upload_id}")
async def get_upload(request: Request, user: User, upload_id: uuid.UUID) -> dict:
    u = await _repo(request).get(str(upload_id), user["user_id"])
    if not u:
        raise HTTPException(404, "Upload not found.")
    return _public(u)


@router.get("/uploads/{upload_id}/content")
async def download(request: Request, user: User, upload_id: uuid.UUID) -> StreamingResponse:
    u = await _repo(request).get(str(upload_id), user["user_id"])
    if not u:
        raise HTTPException(404, "Upload not found.")
    try:
        body, length = await asyncio.to_thread(storage.open_stream, u["storage_key"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, "File storage is unavailable.") from e

    def chunks():
        try:
            yield from body.iter_chunks(chunk_size=256 * 1024)
        finally:
            body.close()

    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(u['filename'])}"}
    if length:
        headers["Content-Length"] = str(length)
    return StreamingResponse(chunks(), media_type=u["content_type"], headers=headers)


@router.delete("/uploads/{upload_id}", status_code=204)
async def delete_upload(request: Request, user: User, upload_id: uuid.UUID) -> None:
    r = await _repo(request).delete(str(upload_id), user["user_id"])
    if not r:
        raise HTTPException(404, "Upload not found.")
    try:
        await storage.adelete_prefix(storage.upload_prefix(r["tenant_id"], r["user_id"], r["upload_id"]))
    except Exception:  # noqa: BLE001 - the row is already gone from the library; log the orphaned objects
        log.exception("could not delete objects of upload %s", upload_id)


@router.get("/conversations/{conversation_id}/uploads")
async def conversation_uploads(request: Request, user: User, conversation_id: uuid.UUID) -> list[dict]:
    if not await request.app.state.repo.get_conversation(str(conversation_id), user["user_id"]):
        raise HTTPException(404, "Conversation not found.")
    return [_public(u) for u in await _repo(request).for_conversation(str(conversation_id), user["user_id"])]

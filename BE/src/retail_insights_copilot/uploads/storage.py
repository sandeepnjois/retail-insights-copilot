"""Where user uploads live in the object store (the adapter behind ports/object_store.py: `object_store:` in
config/infrastructure.yaml - S3-compatible storage locally, a folder, or your cloud's blob store).

Layout (one prefix per upload, so deleting an upload is one prefix delete):
    tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/original.{ext}
    tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/tables/{table}.parquet

Objects are immutable (an upload never changes after it is written), so readers cache them locally by key.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from retail_insights_copilot.infrastructure import infra
from retail_insights_copilot.ports.object_store import ObjectStore

CACHE_DIR = Path(tempfile.gettempdir()) / "ric-upload-cache"


def store() -> ObjectStore:
    return infra().objects


def upload_prefix(tenant_id: str, user_id: str, upload_id: str) -> str:
    return f"tenants/{tenant_id}/users/{user_id}/uploads/{upload_id}/"


async def cached_path(key: str) -> Path:
    """Local copy of an (immutable) object, downloaded once per process host (DuckDB reads Parquet from disk)."""
    path = CACHE_DIR / key
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        await store().download(key, tmp)
        tmp.replace(path)
    return path

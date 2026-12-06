# Add an HTTP route

Routes live with their feature: a feature package has a `router.py` with an `APIRouter`, and `api/main.py`
includes it. Small, general routes (session, `me`, conversations) are in `api/main.py` itself.

## 1. Write the route

```python
"""Bookmarks API: a person's saved answers.

  GET    /api/bookmarks            the person's bookmarks, newest first
  POST   /api/bookmarks            {message_id}: bookmark an answer
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

router = APIRouter(prefix="/api/bookmarks", tags=["bookmarks"])


async def _user(request: Request) -> dict:
    return await request.app.state.current_user(request)   # the session check api/main.py registers


User = Annotated[dict, Depends(_user)]


class BookmarkIn(BaseModel):
    message_id: str


@router.get("")
async def list_bookmarks(user: User) -> list[dict]:
    """The signed-in person's bookmarks, newest first."""
    ...
```

- **Tag the router** (`tags=[...]`): the {doc}`/reference/http-api` page groups routes by tag.
- **Write a docstring on every handler**: its first paragraph is the route's description in the reference
  and in Swagger.
- **List the routes in the module docstring**, as the existing routers do: it is the quickest overview for the
  next reader.
- **Authenticate** with a `User` dependency as above (the pattern `uploads/router.py` and `outputs/router.py`
  use). Admin routes go under `/api/admin/` and take the `Admin` dependency from `admin/router.py`, which also
  checks the `platform_admin` role.
- Use pydantic models for request bodies.

## 2. Include it

In `api/main.py`:

```python
from retail_insights_copilot.bookmarks.router import router as bookmarks_router
...
app.include_router(bookmarks_router)
```

## 3. Call it from the UI

Add a typed function to `FE/src/api.ts` and the response type to `FE/src/types.ts`. Components never call
`fetch` directly.

## 4. Check it

```bash
cd BE && uv run python -m uvicorn retail_insights_copilot.api.main:app --port 8019   # a second API
open http://127.0.0.1:8019/docs                                                      # try it in Swagger
make docs                                                                            # it appears in the HTTP reference
```

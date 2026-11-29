"""Sign-in API. The browser holds an opaque HttpOnly session cookie; nothing else identifies a user.

  GET  /api/auth/options   public: whether sign-up is open, the daily credit allowance
  POST /api/auth/signup    public, needs the invite code (SIGNUP_CODE): create an account and sign in
  POST /api/auth/login     public: email (or username) + password -> session cookie
  POST /api/auth/logout    end this session (and drop the prompt session context)
  GET  /api/auth/whoami    the account behind the cookie: name, roles, the profile in use (401 if none)
  GET  /api/auth/profiles  the profiles to try (seeded persona users: persona + stores)
  POST /api/auth/profile   {"profile": "<username>"} use that profile (in the account's own workspace);
                           {"profile": null} back to choosing
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from retail_insights_copilot.accounts.repository import AccountError, AccountRepository, expires_in_seconds
from retail_insights_copilot.config import settings

COOKIE = "ric_session"
router = APIRouter(prefix="/api/auth", tags=["auth"])


def accounts(request: Request) -> AccountRepository:
    return request.app.state.accounts


def _client(request: Request) -> tuple[str, str]:
    ip = (request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
          or (request.client.host if request.client else ""))
    return request.headers.get("user-agent", ""), ip.strip()


def set_session_cookie(request: Request, response: Response, token: str) -> None:
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, token, max_age=expires_in_seconds(), httponly=True, secure=https,
                        samesite="lax", path="/")


def _fail(e: AccountError):
    raise HTTPException(e.status, e.message) from e


class SignUp(BaseModel):
    display_name: str = Field(max_length=120)
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    invite_code: str = Field("", max_length=100)
    timezone: str = Field("", max_length=60)


class Login(BaseModel):
    login: str = Field(max_length=254)
    password: str = Field(max_length=200)


@router.get("/options")
async def options(request: Request) -> dict:
    try:
        return await accounts(request).signup_options()
    except AccountError as e:
        _fail(e)


@router.post("/signup", status_code=201)
async def signup(request: Request, response: Response, body: SignUp) -> dict:
    code = settings().signup_code
    if not code:
        raise HTTPException(403, "Sign-up is closed. Ask the person who shared this link for an account.")
    if not hmac.compare_digest(body.invite_code.strip().encode(), code.encode()):
        raise HTTPException(403, "That invite code isn't right.")
    try:
        user = await accounts(request).create_user(
            display_name=body.display_name, email=body.email, password=body.password, tz=body.timezone,
            created_via="signup")
    except AccountError as e:
        _fail(e)
    token = await accounts(request).create_session(user["user_id"], *_client(request))
    set_session_cookie(request, response, token)
    return await accounts(request).whoami(token)


@router.post("/login")
async def login(request: Request, response: Response, body: Login) -> dict:
    try:
        user_id = await accounts(request).authenticate(body.login, body.password)
    except AccountError as e:
        _fail(e)
    token = await accounts(request).create_session(user_id, *_client(request))
    set_session_cookie(request, response, token)
    return await accounts(request).whoami(token)


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    token = request.cookies.get(COOKIE, "")
    if token:
        username = await accounts(request).session_user(token)
        if username and (user := await request.app.state.repo.get_user(username)):
            await request.app.state.sessions.clear(user["user_id"])
        await accounts(request).delete_session(token)
    response.delete_cookie(COOKIE, path="/")


@router.get("/whoami")
async def whoami(request: Request) -> dict:
    who = await accounts(request).whoami(request.cookies.get(COOKIE, ""))
    if not who:
        raise HTTPException(401, "Not signed in.")
    return who


class UseProfile(BaseModel):
    profile: str | None = Field(default=None, max_length=60)


@router.get("/profiles")
async def profiles(request: Request) -> list[dict]:
    if not await accounts(request).resolve(request.cookies.get(COOKIE, "")):
        raise HTTPException(401, "Please sign in.")
    return await accounts(request).profiles()


@router.post("/profile")
async def use_profile(request: Request, body: UseProfile) -> dict:
    """Switch to a profile (its own private workspace for this account) or back to the profile picker."""
    token = request.cookies.get(COOKIE, "")
    try:
        await accounts(request).use_profile(token, body.profile)
    except AccountError as e:
        _fail(e)
    return await accounts(request).whoami(token)

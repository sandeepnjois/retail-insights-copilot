"""Sign-in API. The browser holds an opaque HttpOnly session cookie; nothing else identifies a user.

  GET  /api/auth/options   public: whether sign-up is open, the daily credit allowance, where Google sign-in works
  POST /api/auth/google/start     public: begin "Continue with Google" (optionally with the invite code) -> {url}
  GET  /api/auth/google/callback  Google sends the browser back here; signs in and redirects to the app
  POST /api/auth/signup    public, needs the invite code (SIGNUP_CODE): create an account and sign in
  POST /api/auth/login     public: email (or username) + password -> session cookie
  POST /api/auth/logout    end this session (and drop the prompt session context)
  GET  /api/auth/whoami    the account behind the cookie: name, roles, the profile in use, tour offer (401 if none)
  POST /api/auth/tour      {"event": "shown" | "taken"}: the guided-tour prompt was offered on a role entry / taken
  GET  /api/auth/profiles  the profiles to try (seeded persona users: persona + stores)
  POST /api/auth/profile   {"profile": "<username>"} use that profile (in the account's own workspace);
                           {"profile": null} back to choosing
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from retail_insights_copilot.accounts import google
from retail_insights_copilot.accounts.repository import AccountError, AccountRepository, expires_in_seconds
from retail_insights_copilot.config import settings

log = logging.getLogger(__name__)
COOKIE = "ric_session"
OAUTH_COOKIE = "ric_oauth"                 # binds a Google sign-in to the browser that started it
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


def _google_origins() -> list[str]:
    s = settings()
    return google.allowed_origins(s.share_hosts) if s.google_client_id and s.google_client_secret else []


def _invite_ok(code: str) -> bool:
    expected = settings().signup_code
    return bool(expected) and hmac.compare_digest(code.strip().encode(), expected.encode())


@router.get("/options")
async def options(request: Request) -> dict:
    try:
        return {**await accounts(request).signup_options(), "google_origins": _google_origins()}
    except AccountError as e:
        _fail(e)


class GoogleStart(BaseModel):
    origin: str = Field(max_length=200)            # window.location.origin: where Google sends the browser back
    invite_code: str = Field("", max_length=100)   # needed only to create a new account
    timezone: str = Field("", max_length=60)


@router.post("/google/start")
async def google_start(request: Request, response: Response, body: GoogleStart) -> dict:
    s, allowed = settings(), _google_origins()
    if not allowed:
        raise HTTPException(404, "Google sign-in isn't set up.")
    if not google.origin_allowed(body.origin, allowed):
        raise HTTPException(400, "Google sign-in isn't set up for this address. Use " + " or ".join(allowed) + ".")
    if body.invite_code.strip() and not _invite_ok(body.invite_code):
        raise HTTPException(403, "That invite code isn't right.")
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    verifier, challenge = google.pkce_pair()
    origin = body.origin.rstrip("/")
    await request.app.state.redis.set(f"oauth:google:{state}", json.dumps({
        "verifier": verifier, "nonce": nonce, "origin": origin, "timezone": body.timezone,
        "may_create": bool(body.invite_code.strip())}), ex=google.FLOW_TTL)
    response.set_cookie(OAUTH_COOKIE, state, max_age=google.FLOW_TTL, httponly=True, samesite="lax",
                        secure=origin.startswith("https://"), path="/api/auth/google")
    return {"url": google.authorize_url(s.google_client_id, origin, state, nonce, challenge)}


@router.get("/google/callback")
async def google_callback(request: Request, state: str = "", code: str = "", error: str = "") -> RedirectResponse:
    """Google's redirect. Always answers with a redirect into the app: home when signed in, else the sign-in page
    with a reason (#/signin?error=...) the UI explains."""
    s = settings()
    raw = await request.app.state.redis.getdel(f"oauth:google:{state}") if state else None
    flow = json.loads(raw) if raw else None
    # Redirects are relative: the browser is already on this app's address (the callback URL), whichever it is

    def back(reason: str) -> RedirectResponse:
        r = RedirectResponse(f"/#/signin?error={reason}", status_code=303)
        r.delete_cookie(OAUTH_COOKIE, path="/api/auth/google")
        return r

    if error:
        return back("cancelled" if error == "access_denied" else "failed")
    if not flow or not hmac.compare_digest(request.cookies.get(OAUTH_COOKIE, ""), state):
        return back("expired")
    try:
        claims = google.check_claims(
            await google.exchange_code(code, flow["verifier"], flow["origin"], s.google_client_id,
                                       s.google_client_secret),
            s.google_client_id, flow["nonce"])
        user_id = await accounts(request).sign_in_external(
            provider="google", subject=claims["subject"], email=claims["email"],
            email_verified=claims["email_verified"], name=claims["name"], tz=flow.get("timezone") or "",
            may_create=flow.get("may_create", False) and bool(s.signup_code))
    except google.GoogleError as e:
        log.warning("Google sign-in failed: %s", e)
        return back(e.code)
    except AccountError as e:
        return back(e.message if e.message in ("needs_invite", "unverified", "inactive") else "failed")
    r = RedirectResponse("/", status_code=303)
    r.delete_cookie(OAUTH_COOKIE, path="/api/auth/google")
    set_session_cookie(request, r, await accounts(request).create_session(user_id, *_client(request)))
    return r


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


class TourEvent(BaseModel):
    event: str = Field(max_length=10)


@router.post("/tour")
async def tour(request: Request, body: TourEvent) -> dict:
    try:
        return await accounts(request).tour_event(request.cookies.get(COOKIE, ""), body.event)
    except AccountError as e:
        _fail(e)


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

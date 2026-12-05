"""Sign in with Google: OpenID Connect authorization-code flow with PKCE, for a confidential client.

    1. POST /api/auth/google/start   the app makes a state, a nonce and a PKCE verifier, keeps them in Redis for
                                     10 minutes (the state also in a short-lived cookie, which binds the flow to this
                                     browser) and sends the browser to Google's consent page.
    2. Google -> GET /api/auth/google/callback?code&state
                                     the state must match the cookie; the code is exchanged at Google's token endpoint
                                     (client secret + PKCE verifier) for an ID token.
    3. The ID token comes straight from Google's token endpoint over TLS, so per OpenID Connect Core 3.1.3.7 its
       signature need not be checked again; its issuer, audience, expiry and nonce are (`check_claims`).

Configuration: GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET (an OAuth client of type "Web application" in Google
Cloud). Its authorized redirect URIs must list <origin>/api/auth/google/callback for every origin people use.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from urllib.parse import urlencode, urlparse

import httpx

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
CALLBACK_PATH = "/api/auth/google/callback"
FLOW_TTL = 600                                   # seconds a sign-in may take, from start to callback
_LOCAL = re.compile(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$")


class GoogleError(Exception):
    """A failed sign-in. `code` is what the browser is sent back with (the UI turns it into a message)."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def allowed_origins(share_hosts: str, local_origins: tuple[str, ...] = ("http://localhost:5173",)) -> list[str]:
    """The origins Google sign-in is offered on: the local UI, and https://<host> for each SHARE_HOSTS entry (the
    fixed `make share` address). Random quick-tunnel addresses can't be registered with Google, so they're left out."""
    hosts = [h.strip().lower() for h in (share_hosts or "").split(",") if h.strip()]
    return [*local_origins, *(f"https://{h}" for h in hosts)]


def origin_allowed(origin: str, allowed: list[str]) -> bool:
    origin = (origin or "").rstrip("/").lower()
    parsed = urlparse(origin)
    if not parsed.scheme or parsed.path or parsed.query:
        return False
    return origin in allowed or bool(_LOCAL.match(origin) and any(_LOCAL.match(a) for a in allowed))


def redirect_uri(origin: str) -> str:
    return origin.rstrip("/") + CALLBACK_PATH


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(client_id: str, origin: str, state: str, nonce: str, challenge: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri(origin), "response_type": "code",
        "scope": "openid email profile", "state": state, "nonce": nonce,
        "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"})


def decode_id_token(id_token: str) -> dict:
    """The claims of a JWT (no signature check: see the module docstring for why that is right here)."""
    try:
        payload = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as e:
        raise GoogleError("failed", "Malformed ID token") from e


def check_claims(claims: dict, client_id: str, nonce: str, now: float | None = None) -> dict:
    """Issuer, audience, expiry and nonce; returns {subject, email, email_verified, name}."""
    now = time.time() if now is None else now
    aud = claims.get("aud")
    if claims.get("iss") not in ISSUERS or (aud != client_id and not (isinstance(aud, list) and client_id in aud)):
        raise GoogleError("failed", "ID token is not for this app")
    if float(claims.get("exp") or 0) < now - 60:
        raise GoogleError("expired", "ID token expired")
    if not nonce or not secrets.compare_digest(str(claims.get("nonce") or ""), nonce):
        raise GoogleError("failed", "Nonce mismatch")
    if not claims.get("sub"):
        raise GoogleError("failed", "No subject")
    return {"subject": str(claims["sub"]), "email": str(claims.get("email") or "").strip().lower(),
            "email_verified": claims.get("email_verified") in (True, "true"),
            "name": " ".join(str(claims.get("name") or "").split())}


async def exchange_code(code: str, verifier: str, origin: str, client_id: str, client_secret: str) -> dict:
    """Authorization code -> the ID token's claims (unchecked; pass them to `check_claims`)."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(TOKEN_URL, data={
                "code": code, "client_id": client_id, "client_secret": client_secret,
                "redirect_uri": redirect_uri(origin), "grant_type": "authorization_code", "code_verifier": verifier})
    except httpx.HTTPError as e:
        raise GoogleError("failed", f"Token endpoint unreachable: {e}") from e
    if r.status_code != 200:
        raise GoogleError("failed", f"Token endpoint said {r.status_code}: {r.text[:200]}")
    id_token = (r.json() or {}).get("id_token")
    if not id_token:
        raise GoogleError("failed", "No ID token in the response")
    return decode_id_token(id_token)

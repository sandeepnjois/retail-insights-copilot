"""Sign in with Google (accounts/google.py): where it is offered, the consent URL, PKCE and the ID-token checks."""

from __future__ import annotations

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest

from retail_insights_copilot.accounts import google

CLIENT = "client-123.apps.googleusercontent.com"


def _claims(**over):
    return {"iss": "https://accounts.google.com", "aud": CLIENT, "exp": 2_000_000_000, "nonce": "n-1",
            "sub": "1057", "email": "Ana@Example.org", "email_verified": True, "name": "Ana  Lee", **over}


def test_offered_on_the_local_ui_and_the_fixed_share_hosts_only():
    allowed = google.allowed_origins("app.example.com, other.example.org")
    assert allowed == ["http://localhost:5173", "https://app.example.com", "https://other.example.org"]
    assert google.origin_allowed("https://app.example.com", allowed)
    assert google.origin_allowed("https://app.example.com/", allowed)
    assert google.origin_allowed("http://127.0.0.1:5173", allowed)
    assert not google.origin_allowed("http://app.example.com", allowed)              # not https
    assert not google.origin_allowed("https://random-words.trycloudflare.com", allowed)
    assert not google.origin_allowed("https://app.example.com/evil", allowed)
    assert not google.origin_allowed("", allowed)


def test_consent_url_carries_state_nonce_and_pkce():
    verifier, challenge = google.pkce_pair()
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert challenge == expected
    url = urlparse(google.authorize_url(CLIENT, "https://app.example.com", "st", "no", challenge))
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.google.com"
    assert q["redirect_uri"] == "https://app.example.com/api/auth/google/callback"
    assert q["state"] == "st" and q["nonce"] == "no" and q["code_challenge_method"] == "S256"
    assert q["response_type"] == "code" and set(q["scope"].split()) == {"openid", "email", "profile"}


def test_id_token_claims_are_checked():
    ok = google.check_claims(_claims(), CLIENT, "n-1", now=1_900_000_000)
    assert ok == {"subject": "1057", "email": "ana@example.org", "email_verified": True, "name": "Ana Lee"}
    for bad, code in [(_claims(aud="someone-else"), "failed"), (_claims(iss="https://evil.example"), "failed"),
                      (_claims(nonce="other"), "failed"), (_claims(exp=1_000), "expired"), (_claims(sub=""), "failed")]:
        with pytest.raises(google.GoogleError) as e:
            google.check_claims(bad, CLIENT, "n-1", now=1_900_000_000)
        assert e.value.code == code
    assert not google.check_claims(_claims(email_verified=False), CLIENT, "n-1", now=1_900_000_000)["email_verified"]


def test_id_token_payload_is_decoded():
    body = base64.urlsafe_b64encode(json.dumps(_claims()).encode()).rstrip(b"=").decode()
    assert google.decode_id_token(f"header.{body}.sig")["sub"] == "1057"
    with pytest.raises(google.GoogleError):
        google.decode_id_token("not-a-jwt")

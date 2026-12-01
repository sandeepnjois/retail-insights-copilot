"""Identity port: who is making this request.

The API resolves every request through this port (api/main.py: current_user) and then loads the user's personas and
data access from the app database by username. Swapping sign-in (local passwords -> OIDC / SAML single sign-on via
Entra ID, Okta, Auth0, Google, or a trusted auth proxy) is an adapter; nothing downstream changes.

Contract: identify() never raises for bad or missing credentials; it returns None (the API answers 401).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Credentials:
    """What the request presented (lower-case header names)."""
    headers: Mapping[str, str]
    cookies: Mapping[str, str]


@dataclass(frozen=True)
class Identity:
    username: str                          # app.users.username of the user to act as
    metered: bool = True                   # False only for trusted local scripts (no daily credit limit)
    claims: dict = field(default_factory=dict)


class IdentityProvider(ABC):
    @abstractmethod
    async def identify(self, credentials: Credentials) -> Identity | None: ...

    async def aclose(self) -> None:
        return None

"""Local accounts: password sign-in with a server-side session in an HttpOnly cookie (accounts/).

The cookie holds an opaque token; its hash is looked up in app.auth_sessions. The session's account may be acting as
a workspace user (a profile), which is the user returned. Sign-up, login and logout are the /api/auth routes, which
set the same cookie.
"""

from __future__ import annotations

from retail_insights_copilot.ports.identity import Credentials, Identity, IdentityProvider


class LocalAccountsIdentity(IdentityProvider):
    async def identify(self, credentials: Credentials) -> Identity | None:
        from retail_insights_copilot.accounts.repository import AccountRepository
        from retail_insights_copilot.accounts.router import COOKIE
        from retail_insights_copilot.infrastructure import infra

        token = credentials.cookies.get(COOKIE, "")
        if not token:
            return None
        session = await AccountRepository(await infra().app_db()).resolve(token)
        if not session:
            return None
        return Identity(username=session["username"], metered=bool(session.get("metered", True)),
                        claims={"account": session.get("account_username"),
                                "account_user_id": session.get("account_user_id")})

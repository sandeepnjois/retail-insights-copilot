"""Accounts, sign-in sessions, demo profiles and workspaces.

    account     a real person (self sign-up with the invite code, or added by an admin). Has a password,
                no persona and no data access of its own.
    profile     a seeded persona user (the use-case pack's security/user_access.csv): a person, a persona and
                their data scope. Profiles are what people try; the list of tiles after sign-in.
    workspace   an account using a profile: an `app.users` row (account_user_id -> account,
                profile_of -> profile) holding a copy of the profile's persona, data access and KPIs.
                Created the first time the account picks that profile, reused after that.

The session (`app.auth_sessions`) belongs to the account; `acting_user_id` is the workspace it is using.
Everything downstream (row-level security, chats, uploads, prompts, audit) keys on the workspace's
user_id, so each person's chats stay private and scoped to the profile's data, and every turn records
which person used which profile. Seeded users can also sign in directly once they have a password
(`make set-password`); they then act as themselves.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from psycopg_pool import AsyncConnectionPool

from insights_copilot.accounts.passwords import (
    check_strength,
    hash_password,
    verify_password,
)
from insights_copilot.config import settings
from insights_copilot.security.scope import scope_items
from insights_copilot.usecase import usecase

MAX_FAILED, LOCK_MINUTES = 10, 15
TOUR_PROMPTS = 3               # role entries (any role, per account) that offer the guided tour
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
WORKSPACE_SEP = "~"            # workspace username = <account username>~<profile username>


class AccountError(Exception):
    """A problem to show the user (status 400/401/403/404/409)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def _tour(prompts: int, taken: bool) -> dict:
    """Whether the next role entry offers the guided tour: until it was taken or offered TOUR_PROMPTS times."""
    return {"prompts": int(prompts), "taken": bool(taken), "offer": not taken and prompts < TOUR_PROMPTS}


def _clean_account(display_name: str, email: str, tz: str) -> tuple[str, str, str]:
    """A new account's name, email and time zone, checked (AccountError 400) and normalised."""
    display_name = " ".join((display_name or "").split())[:120]
    email = (email or "").strip().lower()
    if len(display_name) < 2:
        raise AccountError(400, "Enter your name.")
    if not _EMAIL.match(email) or len(email) > 254:
        raise AccountError(400, "Enter a valid email address.")
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        tz = "UTC"
    return display_name, email, tz


def _profiles_sql() -> str:
    """A profile: a seeded user with a persona (not a workspace, not an admin-only account). Narrowest scope first."""
    c = usecase().app_columns
    return f"""
    SELECT u.user_id, u.username, u.display_name, p.persona_code, p.display_name AS persona_name,
           p.description AS persona_description, p.data_scope_level,
           array_agg(a.{c.scope}::text ORDER BY a.{c.scope}) AS scope_ids, max(a.{c.group})::text AS scope_group
    FROM app.users u
    JOIN app.user_personas up ON up.user_id = u.user_id AND up.is_default
    JOIN app.personas p ON p.persona_id = up.persona_id
    JOIN app.user_data_access a ON a.user_id = u.user_id
    WHERE u.tenant_id = %s AND u.is_active AND u.created_via = 'seed' AND u.account_user_id IS NULL
    GROUP BY u.user_id, p.persona_id
    ORDER BY count(*), u.username"""


class AccountRepository:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def _tenant(self, conn) -> dict:
        t = await (await conn.execute(
            "SELECT tenant_id, data_schema FROM app.tenants WHERE is_active ORDER BY created_at LIMIT 1")).fetchone()
        if not t:
            raise AccountError(503, "No tenant is set up yet.")
        return t

    # -- sign-in -----------------------------------------------------------------------------
    async def authenticate(self, login: str, password: str) -> str:
        """Username or email + password -> account user_id. Raises AccountError(401) with a generic message."""
        login = (login or "").strip().lower()
        async with self.pool.connection() as conn:
            u = await (await conn.execute("""
                SELECT u.user_id, c.password_hash, c.failed_attempts, c.locked_until, u.is_active
                FROM app.users u LEFT JOIN app.user_credentials c USING (user_id)
                WHERE (lower(u.username) = %s OR lower(u.email) = %s) AND u.account_user_id IS NULL
                ORDER BY (lower(u.email) = %s) DESC LIMIT 1""", (login, login, login))).fetchone()
            wrong = AccountError(401, "Wrong email, username or password.")
            if not u or not u["is_active"] or not u["password_hash"]:
                verify_password(password, hash_password("timing-equaliser"))   # same work either way
                raise wrong
            if u["locked_until"] and u["locked_until"] > datetime.now(UTC):
                raise AccountError(403, "Too many wrong passwords. Try again in a few minutes.")
            if not verify_password(password, u["password_hash"]):
                await conn.execute("""
                    UPDATE app.user_credentials SET failed_attempts = failed_attempts + 1,
                        locked_until = CASE WHEN failed_attempts + 1 >= %s THEN now() + %s * interval '1 minute' END
                    WHERE user_id = %s""", (MAX_FAILED, LOCK_MINUTES, u["user_id"]))
                raise wrong
            await conn.execute("UPDATE app.user_credentials SET failed_attempts = 0, locked_until = NULL "
                               "WHERE user_id = %s", (u["user_id"],))
            await conn.execute("UPDATE app.users SET last_login_at = now() WHERE user_id = %s", (u["user_id"],))
        return str(u["user_id"])

    async def create_session(self, user_id: str, user_agent: str = "", ip: str = "") -> str:
        token = new_token()
        async with self.pool.connection() as conn:
            await conn.execute("""
                INSERT INTO app.auth_sessions (token_hash, user_id, expires_at, user_agent, ip)
                VALUES (%s, %s, now() + %s * interval '1 day', %s, %s)""",
                (token_hash(token), user_id, settings().auth_session_days, user_agent[:300], ip[:64]))
            await conn.execute("DELETE FROM app.auth_sessions WHERE user_id = %s AND expires_at < now()", (user_id,))
        return token

    async def resolve(self, token: str) -> dict | None:
        """Cookie value -> {username (the workspace in use, else the account), account_username,
        account_user_id, metered}. Slides the expiry (written at most every 5 minutes)."""
        if not token:
            return None
        th = token_hash(token)
        async with self.pool.connection() as conn:
            await conn.execute("""
                UPDATE app.auth_sessions SET last_seen_at = now(), expires_at = now() + %s * interval '1 day'
                WHERE token_hash = %s AND expires_at > now() AND last_seen_at < now() - interval '5 minutes'""",
                (settings().auth_session_days, th))
            r = await (await conn.execute("""
                SELECT COALESCE(w.username, a.username) AS username, a.username AS account_username,
                       a.user_id::text AS account_user_id, s.metered
                FROM app.auth_sessions s JOIN app.users a ON a.user_id = s.user_id
                LEFT JOIN app.users w ON w.user_id = s.acting_user_id AND w.is_active
                WHERE s.token_hash = %s AND a.is_active AND s.expires_at > now()""", (th,))).fetchone()
        return dict(r) if r else None

    async def session_user(self, token: str) -> str | None:
        r = await self.resolve(token)
        return r["username"] if r else None

    async def delete_session(self, token: str) -> None:
        async with self.pool.connection() as conn:
            await conn.execute("DELETE FROM app.auth_sessions WHERE token_hash = %s", (token_hash(token),))

    async def whoami(self, token: str) -> dict | None:
        """The account behind the cookie, its roles, whether it has a persona of its own (seeded users), and the
        profile it is currently using (None = choosing one)."""
        s = await self.resolve(token)
        if not s:
            return None
        async with self.pool.connection() as conn:
            a = await (await conn.execute("""
                SELECT u.username, u.display_name, u.email,
                       COALESCE((SELECT array_agg(role) FROM app.user_roles r WHERE r.user_id = u.user_id), '{}') AS roles,
                       EXISTS (SELECT 1 FROM app.user_personas up WHERE up.user_id = u.user_id) AS has_persona,
                       (SELECT default_profile FROM app.user_preferences pf WHERE pf.user_id = u.user_id) AS default_profile,
                       COALESCE((SELECT tour_prompts FROM app.user_preferences pf WHERE pf.user_id = u.user_id), 0) AS tour_prompts,
                       COALESCE((SELECT tour_taken FROM app.user_preferences pf WHERE pf.user_id = u.user_id), false) AS tour_taken
                FROM app.users u WHERE u.user_id = %s""", (s["account_user_id"],))).fetchone()
            acting = None
            if s["username"] != s["account_username"]:
                acting = await (await conn.execute("""
                    SELECT pr.username AS profile, pr.display_name AS profile_name, p.persona_code,
                           p.display_name AS persona_name
                    FROM app.users w JOIN app.users pr ON pr.user_id = w.profile_of
                    JOIN app.user_personas up ON up.user_id = w.user_id AND up.is_default
                    JOIN app.personas p ON p.persona_id = up.persona_id
                    WHERE w.username = %s""", (s["username"],))).fetchone()
        a = dict(a)
        tour = _tour(a.pop("tour_prompts"), a.pop("tour_taken"))
        return {**a, "tour": tour, "acting": dict(acting) if acting else None}

    async def tour_event(self, token: str, event: str) -> dict:
        """The guided-tour prompt: `shown` counts a role entry that offered it, `taken` stops further offers.
        Per account (the person), whichever role they are in."""
        s = await self.resolve(token)
        if not s:
            raise AccountError(401, "Please sign in.")
        if event not in ("shown", "taken"):
            raise AccountError(400, "Unknown tour event.")
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                INSERT INTO app.user_preferences AS p (user_id, tour_prompts, tour_taken)
                VALUES (%(u)s, CASE WHEN %(shown)s THEN 1 ELSE 0 END, NOT %(shown)s)
                ON CONFLICT (user_id) DO UPDATE SET
                    tour_prompts = LEAST(p.tour_prompts + CASE WHEN %(shown)s THEN 1 ELSE 0 END, 32767),
                    tour_taken = p.tour_taken OR NOT %(shown)s
                RETURNING tour_prompts, tour_taken""", {"u": s["account_user_id"], "shown": event == "shown"})).fetchone()
        return _tour(r["tour_prompts"], r["tour_taken"])

    # -- profiles and workspaces -------------------------------------------------------------
    async def profiles(self) -> list[dict]:
        """The profile tiles: each seeded persona user, with persona and data scope (generic scope items)."""
        async with self.pool.connection() as conn:
            t = await self._tenant(conn)
            rows = await (await conn.execute(_profiles_sql(), (t["tenant_id"],))).fetchall()
            items = {i["id"]: i for i in await scope_items(conn, None, t["data_schema"])}
        return [{"profile": r["username"], "display_name": r["display_name"], "persona_code": r["persona_code"],
                 "persona_name": r["persona_name"], "persona_description": " ".join((r["persona_description"] or "").split()),
                 "data_scope_level": r["data_scope_level"], "scope_group": r["scope_group"],
                 "scope": [items[x] for x in r["scope_ids"] if x in items]} for r in rows]

    async def use_profile(self, token: str, profile: str | None) -> None:
        """Switch the session to the account's workspace for `profile` (created on first use), or back to
        choosing one (profile=None). The workspace's persona and data access are re-copied from the profile
        each time, so a change to the profile's entitlements reaches every workspace."""
        s = await self.resolve(token)
        if not s:
            raise AccountError(401, "Please sign in.")
        async with self.pool.connection() as conn, conn.transaction():
            if profile is None:
                await conn.execute("UPDATE app.auth_sessions SET acting_user_id = NULL WHERE token_hash = %s",
                                   (token_hash(token),))
                return
            t = await self._tenant(conn)
            pr = next((r for r in await (await conn.execute(_profiles_sql(), (t["tenant_id"],))).fetchall()
                       if r["username"] == profile), None)
            if not pr:
                raise AccountError(404, "That profile doesn't exist.")
            acc = await (await conn.execute("""
                SELECT user_id, tenant_id, username, email, display_name, timezone FROM app.users
                WHERE user_id = %s""", (s["account_user_id"],))).fetchone()
            ws = await (await conn.execute(
                "SELECT user_id FROM app.users WHERE account_user_id = %s AND profile_of = %s",
                (acc["user_id"], pr["user_id"]))).fetchone()
            if ws:
                wid = ws["user_id"]
                await conn.execute("UPDATE app.users SET display_name = %s, timezone = %s, is_active = true "
                                   "WHERE user_id = %s", (acc["display_name"], acc["timezone"], wid))
            else:
                wid = (await (await conn.execute("""
                    INSERT INTO app.users (tenant_id, username, email, display_name, timezone, created_via,
                                           account_user_id, profile_of)
                    VALUES (%s, %s, %s, %s, %s, 'profile', %s, %s) RETURNING user_id""",
                    (acc["tenant_id"], f"{acc['username']}{WORKSPACE_SEP}{pr['username']}"[:60], acc["email"],
                     acc["display_name"], acc["timezone"], acc["user_id"], pr["user_id"]))).fetchone())["user_id"]
                await conn.execute("INSERT INTO app.user_preferences (user_id) VALUES (%s)", (wid,))
            # persona, data access and KPIs mirror the profile. Personas are synced in place, not deleted and
            # re-inserted: the workspace's conversations reference (user_id, persona_id), so a persona that has
            # chats must stay (it is only removed once the profile drops it and no chat uses it).
            await conn.execute("UPDATE app.user_personas SET is_default = false WHERE user_id = %s AND is_default",
                               (wid,))
            await conn.execute("""INSERT INTO app.user_personas (user_id, persona_id, is_default, assigned_by)
                                  SELECT %s, persona_id, is_default, 'profile' FROM app.user_personas
                                  WHERE user_id = %s
                                  ON CONFLICT (user_id, persona_id) DO UPDATE
                                      SET is_default = EXCLUDED.is_default, assigned_by = EXCLUDED.assigned_by""",
                               (wid, pr["user_id"]))
            await conn.execute("""DELETE FROM app.user_personas wp
                                  WHERE wp.user_id = %s
                                    AND NOT EXISTS (SELECT 1 FROM app.user_personas pp
                                                    WHERE pp.user_id = %s AND pp.persona_id = wp.persona_id)
                                    AND NOT EXISTS (SELECT 1 FROM app.conversations c
                                                    WHERE c.user_id = wp.user_id AND c.persona_id = wp.persona_id)""",
                               (wid, pr["user_id"]))
            await conn.execute("DELETE FROM app.user_kpis WHERE user_id = %s", (wid,))   # re-copied below
            await conn.execute("DELETE FROM app.user_data_access WHERE user_id = %s", (wid,))
            c = usecase().app_columns
            await conn.execute(f"""INSERT INTO app.user_data_access (user_id, {c.scope}, {c.group}, access_level,
                                      valid_from, valid_to, granted_by)
                                  SELECT %s, {c.scope}, {c.group}, access_level, valid_from, valid_to, 'profile'
                                  FROM app.user_data_access WHERE user_id = %s""", (wid, pr["user_id"]))
            await conn.execute("""INSERT INTO app.user_kpis (user_id, persona_id, kpi_id, kpi_role, display_order,
                                      is_pinned, source)
                                  SELECT %s, persona_id, kpi_id, kpi_role, display_order, is_pinned, 'persona_default'
                                  FROM app.user_kpis WHERE user_id = %s ON CONFLICT DO NOTHING""", (wid, pr["user_id"]))
            await conn.execute("UPDATE app.auth_sessions SET acting_user_id = %s WHERE token_hash = %s",
                               (wid, token_hash(token)))

    # -- accounts ----------------------------------------------------------------------------
    async def signup_options(self) -> dict:
        s = settings()
        return {"signup_open": bool(s.signup_code), "credits_per_day": s.credits_per_day,
                "usd_per_credit": s.usd_per_credit}

    async def create_user(self, *, display_name: str, email: str, password: str, tz: str = "",
                          created_via: str = "signup") -> dict:
        """A new account: name, email, password. It picks profiles after signing in."""
        display_name, email, tz = _clean_account(display_name, email, tz)
        if problem := check_strength(password or ""):
            raise AccountError(400, problem)
        async with self.pool.connection() as conn, conn.transaction():
            u = await self._insert_account(conn, display_name, email, tz, created_via)
            await conn.execute("INSERT INTO app.user_credentials (user_id, password_hash) VALUES (%s, %s)",
                               (u["user_id"], hash_password(password)))
        return u

    async def _insert_account(self, conn, display_name: str, email: str, tz: str, created_via: str) -> dict:
        """The account row and its preferences (no password); 409 if the email already has an account."""
        t = await self._tenant(conn)
        if await (await conn.execute("""SELECT 1 FROM app.users WHERE tenant_id = %s AND lower(email) = %s
                                        AND account_user_id IS NULL""", (t["tenant_id"], email))).fetchone():
            raise AccountError(409, "An account with this email already exists. Sign in instead.")
        base = re.sub(r"[^a-z0-9._-]+", ".", email.split("@")[0]).strip(".")[:40] or "user"
        taken = {r["username"] for r in await (await conn.execute(
            "SELECT username FROM app.users WHERE tenant_id = %s AND username LIKE %s",
            (t["tenant_id"], f"{base}%"))).fetchall()}
        username = base if base not in taken else next(f"{base}{i}" for i in range(2, 10_000)
                                                       if f"{base}{i}" not in taken)
        u = await (await conn.execute("""
            INSERT INTO app.users (tenant_id, username, email, display_name, timezone, created_via)
            VALUES (%s, %s, %s, %s, %s, %s) RETURNING user_id""",
            (t["tenant_id"], username, email, display_name, tz, created_via))).fetchone()
        await conn.execute("INSERT INTO app.user_preferences (user_id) VALUES (%s)", (u["user_id"],))
        return {"user_id": str(u["user_id"]), "username": username, "email": email, "display_name": display_name}

    async def sign_in_external(self, *, provider: str, subject: str, email: str, email_verified: bool,
                               name: str = "", tz: str = "", may_create: bool = False) -> str:
        """An identity the provider vouched for -> account user_id. In order: the account already linked to this
        identity; else the account with the same verified email (now linked); else, when `may_create` (the person
        brought the invite code), a new account without a password. Otherwise AccountError(403, "needs_invite")."""
        async with self.pool.connection() as conn, conn.transaction():
            linked = await (await conn.execute("""
                SELECT u.user_id, u.is_active FROM app.user_identities i JOIN app.users u USING (user_id)
                WHERE i.provider = %s AND i.subject = %s""", (provider, subject))).fetchone()
            if linked:
                if not linked["is_active"]:
                    raise AccountError(403, "inactive")
                user_id = linked["user_id"]
            else:
                if not email_verified or not _EMAIL.match(email or ""):
                    raise AccountError(403, "unverified")
                t = await self._tenant(conn)
                same = await (await conn.execute("""
                    SELECT user_id, is_active FROM app.users WHERE tenant_id = %s AND lower(email) = %s
                      AND account_user_id IS NULL""", (t["tenant_id"], email))).fetchone()
                if same and not same["is_active"]:
                    raise AccountError(403, "inactive")
                if same:
                    user_id = same["user_id"]
                elif may_create:
                    display_name, email, tz = _clean_account(name or email.split("@")[0], email, tz)
                    user_id = (await self._insert_account(conn, display_name, email, tz, provider))["user_id"]
                else:
                    raise AccountError(403, "needs_invite")
                await conn.execute("""INSERT INTO app.user_identities (provider, subject, user_id, email)
                                      VALUES (%s, %s, %s, %s)""", (provider, subject, user_id, email))
            await conn.execute("UPDATE app.user_identities SET last_used_at = now(), email = %s "
                               "WHERE provider = %s AND subject = %s", (email or None, provider, subject))
            await conn.execute("UPDATE app.users SET last_login_at = now() WHERE user_id = %s", (user_id,))
        return str(user_id)

    async def set_password(self, username: str, password: str) -> None:
        if problem := check_strength(password):
            raise AccountError(400, problem)
        async with self.pool.connection() as conn:
            r = await (await conn.execute("SELECT user_id FROM app.users WHERE username = %s AND account_user_id IS NULL",
                                          (username,))).fetchone()
            if not r:
                raise AccountError(404, f"No user {username!r}.")
            await conn.execute("""
                INSERT INTO app.user_credentials (user_id, password_hash) VALUES (%s, %s)
                ON CONFLICT (user_id) DO UPDATE SET password_hash = EXCLUDED.password_hash, failed_attempts = 0,
                    locked_until = NULL, updated_at = now()""", (r["user_id"], hash_password(password)))
            await conn.execute("DELETE FROM app.auth_sessions WHERE user_id = %s", (r["user_id"],))

    # -- admin -------------------------------------------------------------------------------
    async def list_users(self) -> list[dict]:
        """Accounts and seeded users (not workspaces), with the profiles each one tried, sign-in status and
        today's credits (summed over the account's workspaces)."""
        s, c = settings(), usecase().app_columns
        async with self.pool.connection() as conn:
            t = await self._tenant(conn)
            rows = await (await conn.execute(f"""
                SELECT u.user_id, u.username, u.display_name, u.email, u.created_via, u.created_at, u.last_login_at,
                       u.timezone, u.daily_credit_limit,
                       p.persona_code, p.display_name AS persona_name, p.description AS persona_description,
                       p.data_scope_level,
                       COALESCE((SELECT array_agg(a.{c.scope}::text ORDER BY a.{c.scope}) FROM app.user_data_access a
                                 WHERE a.user_id = u.user_id), '{{}}') AS scope_ids,
                       (SELECT max(a.{c.group})::text FROM app.user_data_access a
                        WHERE a.user_id = u.user_id) AS scope_group,
                       array_remove(ARRAY[
                           CASE WHEN EXISTS (SELECT 1 FROM app.user_credentials c WHERE c.user_id = u.user_id)
                                THEN 'password' END,
                           CASE WHEN EXISTS (SELECT 1 FROM app.user_identities i WHERE i.user_id = u.user_id
                                             AND i.provider = 'google') THEN 'google' END], NULL) AS sign_in_methods,
                       COALESCE((SELECT array_agg(role) FROM app.user_roles r WHERE r.user_id = u.user_id), '{{}}') AS roles,
                       COALESCE((SELECT array_agg(pr.display_name || ' · ' || pp.display_name ORDER BY pr.username)
                                 FROM app.users w JOIN app.users pr ON pr.user_id = w.profile_of
                                 JOIN app.user_personas wp ON wp.user_id = w.user_id AND wp.is_default
                                 JOIN app.personas pp ON pp.persona_id = wp.persona_id
                                 WHERE w.account_user_id = u.user_id), '{{}}') AS profiles_used,
                       COALESCE((SELECT sum(l.cost_usd) FROM app.usage_ledger l JOIN app.users x USING (user_id)
                                 WHERE COALESCE(x.account_user_id, x.user_id) = u.user_id
                                   AND l.usage_date = (now() AT TIME ZONE u.timezone)::date), 0) AS used_usd_today
                FROM app.users u
                LEFT JOIN app.user_personas up ON up.user_id = u.user_id AND up.is_default
                LEFT JOIN app.personas p ON p.persona_id = up.persona_id
                WHERE u.is_active AND u.tenant_id = %s AND u.account_user_id IS NULL
                ORDER BY u.created_at DESC""", (t["tenant_id"],))).fetchall()
            items = {i["id"]: i for i in await scope_items(conn, None, t["data_schema"])}
        out = []
        for r in rows:
            limit = float(r["daily_credit_limit"]) if r["daily_credit_limit"] is not None else s.credits_per_day
            used = float(r["used_usd_today"]) / s.usd_per_credit
            out.append({**{k: v for k, v in r.items() if k not in ("user_id", "used_usd_today", "daily_credit_limit")},
                        "can_sign_in": bool(r["sign_in_methods"]),
                        "created_at": r["created_at"].isoformat(),
                        "last_login_at": r["last_login_at"].isoformat() if r["last_login_at"] else None,
                        "scope": [items[x] for x in r["scope_ids"] if x in items],
                        "credits_used_today": round(used, 2), "credits_limit": limit,
                        "unlimited": "platform_admin" in r["roles"]})
        return out


def mint_session_sync(username: str, purpose: str = "script", hours: int = 12) -> str:
    """For local scripts (chat_cli, eval runs): sign in as a user without a password, straight through the
    database, so it only works where the app's database is reachable. The session is unmetered: its turns
    don't use (and aren't blocked by) the user's daily credits."""
    from insights_copilot.db import connect

    token = new_token()
    with connect() as conn:
        r = conn.execute("SELECT user_id FROM app.users WHERE username = %s AND is_active", (username,)).fetchone()
        if not r:
            raise SystemExit(f"No active user {username!r}.")
        conn.execute("""INSERT INTO app.auth_sessions (token_hash, user_id, expires_at, user_agent, metered)
                        VALUES (%s, %s, now() + %s * interval '1 hour', %s, false)""",
                     (token_hash(token), r[0], hours, purpose[:300]))
    return token


def expires_in_seconds() -> int:
    return int(timedelta(days=settings().auth_session_days).total_seconds())

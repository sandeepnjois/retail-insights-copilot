"""Daily credits: every LLM call made for a user is priced and charged against a daily allowance.

    price   = input_tokens × input $/1M + output_tokens × output $/1M      (LLM_PRICING, per model)
    credits = cost_usd / USD_PER_CREDIT        default: 5 credits/day × $0.05 = $0.25/day
    day     = the user's local calendar day (app.users.timezone); the allowance resets at their midnight

Credits belong to the account: a person trying several profiles (workspaces, see accounts/repository.py)
shares one allowance; each charge is recorded on the workspace, so usage per profile stays visible.

A turn is only *started* when the user has credit left; a started turn always finishes (it is never cut off
mid-answer), so the last turn of the day can take the balance slightly below zero. Platform admins are not
metered. Voice (speech-to-text / text-to-speech) needs credit left but is not priced; embeddings used for
search are not priced (fractions of a cent).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache

from psycopg_pool import AsyncConnectionPool

from retail_insights_copilot.config import settings

log = logging.getLogger("credits")


def _pair(v: str) -> tuple[float, float]:
    a, b = v.split("/")
    return float(a), float(b)


@lru_cache
def pricing() -> dict[str, tuple[float, float]]:
    """USD per 1M tokens per model: the chat-model catalog's prices, then LLM_PRICING (which wins)."""
    from retail_insights_copilot.llm import catalog_prices
    out = dict(catalog_prices())
    for item in filter(None, (x.strip() for x in settings().llm_pricing.split(","))):
        model, prices = item.rsplit("=", 1)
        out[model.strip()] = _pair(prices)
    return out


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = pricing().get(model) or _pair(settings().llm_price_default)
    if model not in pricing():
        log.warning("no price for model %s in LLM_PRICING; using LLM_PRICE_DEFAULT", model)
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


@dataclass
class Balance:
    limit_credits: float
    used_credits: float
    remaining_credits: float
    used_usd: float
    limit_usd: float
    usd_per_credit: float
    resets_at: str            # ISO timestamp of the user's next local midnight
    unlimited: bool

    @property
    def exhausted(self) -> bool:
        return not self.unlimited and self.remaining_credits <= 0

    def to_dict(self) -> dict:
        return {**self.__dict__, "exhausted": self.exhausted}


class CreditService:
    def __init__(self, pool: AsyncConnectionPool):
        self.pool = pool

    async def balance(self, user_id: str) -> Balance:
        s = settings()
        async with self.pool.connection() as conn:
            r = await (await conn.execute("""
                SELECT u.daily_credit_limit,
                       COALESCE((SELECT sum(l.cost_usd) FROM app.usage_ledger l JOIN app.users x USING (user_id)
                                 WHERE COALESCE(x.account_user_id, x.user_id) = u.user_id
                                   AND l.usage_date = (now() AT TIME ZONE u.timezone)::date), 0) AS used_usd,
                       (date_trunc('day', now() AT TIME ZONE u.timezone) + interval '1 day')
                           AT TIME ZONE u.timezone AS resets_at,
                       EXISTS (SELECT 1 FROM app.user_roles ur WHERE ur.user_id = u.user_id
                               AND ur.role = 'platform_admin') AS unlimited
                FROM app.users u
                WHERE u.user_id = (SELECT COALESCE(account_user_id, user_id) FROM app.users WHERE user_id = %s)""",
                (user_id,))).fetchone()
        limit = float(r["daily_credit_limit"]) if r["daily_credit_limit"] is not None else s.credits_per_day
        used_usd = float(r["used_usd"])
        used = used_usd / s.usd_per_credit
        return Balance(limit_credits=limit, used_credits=round(used, 2),
                       remaining_credits=round(max(0.0, limit - used), 2), used_usd=round(used_usd, 4),
                       limit_usd=round(limit * s.usd_per_credit, 4), usd_per_credit=s.usd_per_credit,
                       resets_at=r["resets_at"].isoformat(), unlimited=bool(r["unlimited"]))

    async def charge_usd(self, user_id: str, kind: str, model: str, usd: float, message_id: str | None = None) -> float:
        """Record a call priced per unit rather than per token (a generated image). Returns the cost in USD."""
        async with self.pool.connection() as conn:
            await conn.execute("""
                INSERT INTO app.usage_ledger (user_id, message_id, kind, model, input_tokens, output_tokens,
                                              cost_usd, usage_date)
                SELECT u.user_id, %s, %s, %s, 0, 0, %s, (now() AT TIME ZONE u.timezone)::date
                FROM app.users u WHERE u.user_id = %s""", (message_id, kind, model, float(usd), user_id))
        return float(usd)

    async def charge(self, user_id: str, kind: str, model: str, input_tokens: int, output_tokens: int,
                     message_id: str | None = None) -> float:
        """Record one LLM call's cost on the user's local day. Returns the cost in USD."""
        cost = cost_usd(model, int(input_tokens or 0), int(output_tokens or 0))
        async with self.pool.connection() as conn:
            await conn.execute("""
                INSERT INTO app.usage_ledger (user_id, message_id, kind, model, input_tokens, output_tokens,
                                              cost_usd, usage_date)
                SELECT u.user_id, %s, %s, %s, %s, %s, %s, (now() AT TIME ZONE u.timezone)::date
                FROM app.users u WHERE u.user_id = %s""",
                (message_id, kind, model, int(input_tokens or 0), int(output_tokens or 0), cost, user_id))
        return cost

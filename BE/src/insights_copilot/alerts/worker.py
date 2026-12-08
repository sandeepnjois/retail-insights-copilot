"""The alert scheduler: its own process, checking due alert rules and sending due deliveries.

    Scheduler (port) ── IntervalScheduler   every ALERTS_TICK_SECONDS: AlertService.run_due()
                                            (claim due rules ─► check ─► events ─► deliveries; then held / retried
                                             deliveries that are due)

Several instances can run side by side: rules and deliveries are claimed with FOR UPDATE SKIP LOCKED and a lease.
A managed scheduler (cron, a cloud scheduler, a workflow engine) can replace the interval loop by calling `run_due`
on its own schedule: that is the Scheduler port. Automated insights (roadmap theme 3) are meant to run on the same one.

Each tick writes a heartbeat to Redis (`alerts:scheduler`), which the admin screen shows. The port only serves
GET /health (for run_backend.py and `make status`).

Run:  uv run python -m insights_copilot.alerts.worker      (http://127.0.0.1:8107/health)
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

import uvicorn
from redis.asyncio import Redis
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from insights_copilot import observability as obs
from insights_copilot.alerts.service import AlertService
from insights_copilot.config import settings
from insights_copilot.db import open_pool

log = logging.getLogger("alerts")
HEARTBEAT_KEY = "alerts:scheduler"

Job = Callable[[], Awaitable[dict]]


class Scheduler(ABC):
    """Runs a job on a schedule until stopped."""

    @abstractmethod
    async def run(self, job: Job, stop: asyncio.Event) -> None:
        """Run `job` on its schedule until `stop` is set."""


class IntervalScheduler(Scheduler):
    """Every `seconds`, one run at a time (a slow run delays the next instead of overlapping it)."""

    def __init__(self, seconds: int, on_tick: Callable[[dict], Awaitable[None]] | None = None):
        self.seconds, self.on_tick = max(5, seconds), on_tick

    async def run(self, job: Job, stop: asyncio.Event) -> None:
        """Run `job` on its schedule until `stop` is set."""
        while not stop.is_set():
            t0 = time.perf_counter()
            try:
                out = await job()
            except Exception as e:
                log.exception("scheduler tick failed")
                out = {"error": f"{type(e).__name__}: {e}"[:500]}
            out["ms"] = int((time.perf_counter() - t0) * 1000)
            if self.on_tick:
                await self.on_tick(out)
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.seconds)
            except TimeoutError:
                pass


def build_app() -> Starlette:
    """The scheduler process's app: the job loop plus /health (with a Redis heartbeat)."""
    s = settings()
    state: dict = {"started_at": time.time(), "ticks": 0, "last": None}

    @asynccontextmanager
    async def lifespan(_app):
        obs.init_tracing("alert-scheduler")
        pool = await open_pool("admin", "alert-scheduler", max_size=4)
        redis = Redis.from_url(s.redis_url, decode_responses=True)
        service = AlertService(pool)
        stop = asyncio.Event()

        async def beat(out: dict) -> None:
            state["ticks"] += 1
            state["last"] = {**out, "at": time.time()}
            if out.get("checked") or out.get("sent") or out.get("failed") or out.get("error"):
                log.info("tick: %s", out)
            try:
                await redis.set(HEARTBEAT_KEY, json.dumps({**state, "tick_seconds": s.alerts_tick_seconds}),
                                ex=max(180, s.alerts_tick_seconds * 3))
            except Exception:  # noqa: BLE001 - the heartbeat is informational
                log.warning("heartbeat not written (Redis unavailable)")

        task = asyncio.create_task(IntervalScheduler(s.alerts_tick_seconds, beat).run(service.run_due, stop))
        log.info("alert scheduler: checking due alerts every %ss", s.alerts_tick_seconds)
        try:
            yield
        finally:
            stop.set()
            await asyncio.gather(task, return_exceptions=True)
            await redis.aclose()
            await pool.close()

    async def health(_request):
        return JSONResponse({"status": "ok", "ticks": state["ticks"], "last": state["last"]})

    return Starlette(routes=[Route("/health", health)], lifespan=lifespan)


def main() -> None:
    """Start the alert scheduler process (ALERTS_SCHEDULER_PORT)."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="[alerts] %(levelname)s %(message)s")
    s = settings()
    if not s.alerts_enabled:
        log.info("ALERTS_ENABLED is off: the alert scheduler is not running checks")
    uvicorn.run(build_app() if s.alerts_enabled else Starlette(routes=[Route(
        "/health", lambda _r: JSONResponse({"status": "disabled"}))]), host="127.0.0.1", port=s.alerts_port,
        log_level="warning")


if __name__ == "__main__":
    main()

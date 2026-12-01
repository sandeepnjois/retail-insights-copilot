"""Shared fixtures. Tests that need a local service (make infra) skip when it isn't reachable."""

from __future__ import annotations

import socket

import pytest

from retail_insights_copilot.infrastructure import load_config


def reachable(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


@pytest.fixture(scope="session")
def infra_config():
    return load_config()


def options_or_skip(infra_config, port: str, adapter: str) -> dict:
    """The configured options of `port` if it uses `adapter` and its server answers, else skip."""
    cfg = infra_config.ports.get(port)
    if cfg is None or cfg.adapter != adapter:
        pytest.skip(f"{port} is not configured with the {adapter} adapter")
    o = dict(cfg.options)
    if "host" in o and not reachable(o["host"], o.get("port") or 5432):
        pytest.skip(f"{adapter} not reachable at {o['host']}:{o.get('port')} (make infra)")
    return o

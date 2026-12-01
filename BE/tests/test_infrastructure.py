"""The composition root: configuration loading, adapter resolution and overrides."""

from __future__ import annotations

import textwrap

import pytest

from retail_insights_copilot.adapters.memory_cache import MemoryCache
from retail_insights_copilot.infrastructure import (DEFAULT_FILE, PORTS, Infrastructure, InfrastructureError,
                                                    adapter_class, interpolate, load_config)


def write(tmp_path, text: str):
    p = tmp_path / "infrastructure.yaml"
    p.write_text(textwrap.dedent(text))
    return p


def test_interpolation_follows_shell_rules(monkeypatch):
    monkeypatch.setenv("RIC_SET", "value")
    monkeypatch.setenv("RIC_EMPTY", "")
    monkeypatch.delenv("RIC_UNSET", raising=False)
    assert interpolate("${RIC_SET}") == "value"
    assert interpolate("${RIC_UNSET}") == ""
    assert interpolate("${RIC_UNSET:-d}") == "d"
    assert interpolate("${RIC_EMPTY:-d}") == "d"            # :- also replaces empty
    assert interpolate("${RIC_EMPTY-d}") == ""              # -  only replaces unset (VAR= turns a feature off)
    assert interpolate("${RIC_UNSET-d}") == "d"
    assert interpolate({"a": ["x-${RIC_SET}-y"], "n": 5}) == {"a": ["x-value-y"], "n": 5}


def test_shipped_configuration_loads_and_every_adapter_constructs():
    """config/infrastructure.yaml stays valid: each port resolves and its adapter builds (constructors do no I/O)."""
    cfg = load_config(DEFAULT_FILE)
    assert set(cfg.ports) == set(PORTS)
    inf = Infrastructure(cfg)
    for port in PORTS:
        assert isinstance(inf.get(port), PORTS[port])
    assert cfg.app_database.get("database")


def test_external_adapter_by_import_path(tmp_path):
    cfg = load_config(write(tmp_path, """
        cache:
          adapter: retail_insights_copilot.adapters.memory_cache:MemoryCache
          options: {max_keys: 10}
    """))
    assert isinstance(Infrastructure(cfg).cache, MemoryCache)


def test_unknown_adapter_lists_the_builtin_ones():
    with pytest.raises(InfrastructureError, match="Built-in: redis, memory"):
        adapter_class("cache", "memcached")


def test_an_import_path_must_implement_the_port():
    with pytest.raises(InfrastructureError, match="must subclass"):
        adapter_class("cache", "collections:OrderedDict")


def test_bad_options_are_reported_with_the_port(tmp_path):
    inf = Infrastructure(load_config(write(tmp_path, """
        cache: {adapter: memory, options: {max_keyz: 10}}
    """)))
    with pytest.raises(InfrastructureError, match="cache adapter 'memory': bad options"):
        _ = inf.cache


def test_unknown_sections_and_keys_are_rejected(tmp_path):
    with pytest.raises(InfrastructureError, match="unknown section"):
        load_config(write(tmp_path, "caches: {adapter: memory}\n"))
    with pytest.raises(InfrastructureError, match="unknown key"):
        load_config(write(tmp_path, "cache: {adapter: memory, url: x}\n"))


def test_only_postgres_serves_the_app_database(tmp_path):
    with pytest.raises(InfrastructureError, match="app_database supports only"):
        load_config(write(tmp_path, "app_database: {adapter: mssql}\n"))


def test_a_missing_port_fails_only_when_used(tmp_path):
    inf = Infrastructure(load_config(write(tmp_path, "cache: {adapter: memory}\n")))
    assert isinstance(inf.cache, MemoryCache)
    with pytest.raises(InfrastructureError, match="No 'llm' section"):
        _ = inf.llm


def test_override_checks_the_port(tmp_path):
    inf = Infrastructure(load_config(write(tmp_path, "cache: {adapter: redis}\n")))
    mem = MemoryCache()
    inf.override("cache", mem)
    assert inf.cache is mem
    with pytest.raises(InfrastructureError, match="does not implement"):
        inf.override("llm", mem)


def test_adapter_choice_can_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("RIC_CACHE_ADAPTER", "memory")
    cfg = load_config(write(tmp_path, "cache: {adapter: '${RIC_CACHE_ADAPTER:-redis}'}\n"))
    assert cfg.port("cache").adapter == "memory"

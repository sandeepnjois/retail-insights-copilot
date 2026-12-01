"""Analytics store port contract (ports/analytics.py). The security properties here are what any adapter - SQL
Server, Oracle, Snowflake, Databricks... - must keep before it is allowed near agent SQL:

  row scope   rows of store-scoped tables are limited to scope.stores, whatever the SQL says
  read-only   writes fail
  bounded     `limit` caps rows and reports truncation
  portable    `:name` parameters bind; `::casts` are left alone
  errors      database failures surface as QueryError with the database's message

Runs against the configured `analytics_store` when it is reachable (make infra db). To run it against a new adapter,
add a fixture param that builds it over a database loaded with the same tenant data.
"""

from __future__ import annotations

import pytest

from retail_insights_copilot.adapters.postgres import PostgresAnalyticsStore
from retail_insights_copilot.ports.analytics import AnalyticsStore, QueryError, QueryResult
from retail_insights_copilot.security.scope import UserScope
from retail_insights_copilot.security.sql_guard import SqlRejected, check_sql

from conftest import options_or_skip


def scope(*stores: str, persona: str = "store_manager", level: str = "STORE") -> UserScope:
    return UserScope("00000000-0000-0000-0000-000000000000", "contract", "Contract Test", persona, level, "D1",
                     tuple(stores))


@pytest.fixture
async def store(infra_config):
    s: AnalyticsStore = PostgresAnalyticsStore(**options_or_skip(infra_config, "analytics_store", "postgres"))
    if not await s.ping():
        pytest.skip("analytics store not reachable (make infra db)")
    yield s
    await s.aclose()


async def test_catalog_lists_offered_tables_with_scope_flags(store):
    tables = {t["name"]: t for t in await store.catalog()}
    assert "fact_store_daily" in tables and tables["fact_store_daily"]["store_scoped"] is True
    assert tables["dim_product"]["store_scoped"] is False
    assert not any(n.startswith("sop_") for n in tables)             # excluded: served by the knowledge base
    cols = {c["name"] for c in tables["fact_store_daily"]["columns"]}
    assert {"store_id", "business_date"} <= cols
    assert tables["fact_store_daily"]["primary_key"]
    assert store.dialect_label.startswith("PostgreSQL ")


async def test_row_scope_is_enforced_by_the_store_not_the_sql(store):
    sql = "SELECT DISTINCT store_id FROM fact_store_daily ORDER BY 1"
    assert [r["store_id"] for r in (await store.query(scope("S101"), sql)).rows] == ["S101"]
    assert [r["store_id"] for r in (await store.query(scope("S102", "S103"), sql)).rows] == ["S102", "S103"]
    # asking for other stores explicitly doesn't widen the scope
    rows = (await store.query(scope("S101"), "SELECT count(*) AS n FROM fact_store_daily WHERE store_id = 'S104'")).rows
    assert rows == [{"n": 0}]
    assert (await store.query(scope(), sql)).rows == []                # no stores, no rows


async def test_unscoped_tables_are_readable(store):
    rows = (await store.query(scope("S101"), "SELECT count(*) AS n FROM dim_product")).rows
    assert rows[0]["n"] > 0


async def test_writes_fail(store):
    with pytest.raises(QueryError):
        await store.query(scope("S101"), "UPDATE dim_product SET product_name = product_name")
    with pytest.raises(QueryError):
        await store.query(scope("S101"), "CREATE TABLE contract_should_not_exist (x int)")


async def test_limit_caps_rows_and_reports_truncation(store):
    res = await store.query(scope("S101"), "SELECT business_date FROM fact_store_daily ORDER BY 1", limit=5)
    assert isinstance(res, QueryResult) and len(res.rows) == 5 and res.truncated
    res = await store.query(scope("S101"), "SELECT DISTINCT store_id FROM fact_store_daily", limit=5)
    assert not res.truncated


async def test_portable_named_parameters_bind(store):
    res = await store.query(scope("S101"), "SELECT count(*)::int AS n, min(business_date) AS first FROM fact_store_daily "
                                           "WHERE business_date BETWEEN :start_date AND :end_date",
                            {"start_date": "2026-08-02", "end_date": "2026-08-08"})
    assert res.rows == [{"n": 7, "first": "2026-08-02"}]                 # JSON-ready values (ISO dates)


async def test_database_errors_become_query_errors(store):
    with pytest.raises(QueryError, match="does not exist"):
        await store.query(scope("S101"), "SELECT no_such_column FROM fact_store_daily")


async def test_data_version_is_stable_without_writes(store):
    v = await store.data_version()
    assert v and v == await store.data_version()


async def test_the_sql_guard_uses_the_stores_dialect_and_deny_list(store):
    allowed = {t["name"] for t in await store.catalog()}
    assert check_sql("SELECT * FROM tenant.fact_store_daily", allowed, store).tables == ["tenant.fact_store_daily"]
    for bad, why in [("SELECT pg_sleep(1) FROM dim_store", "not allowed"),          # dialect-specific (pg_*)
                     ("SELECT set_config('app.allowed_stores', 'S104', true)", "not allowed"),
                     ("SELECT * FROM public.dim_store", "not available"),
                     ("SELECT * FROM other_db.tenant.dim_store", "not available"),
                     ("SELECT * FROM sop_chunks", "Unknown table"),
                     ("DELETE FROM dim_store", "read queries")]:
        with pytest.raises(SqlRejected, match=why):
            check_sql(bad, allowed, store)

"""Analytics store port: read-only, row-scoped SQL over the client's data (the Data Analyst's database).

This is the port that lets the copilot sit on whatever holds the client's data - Postgres today; SQL Server, Oracle,
Snowflake, BigQuery, Databricks or Fabric through their own adapters - without touching the agents, the MCP tools or
the SQL guard. What varies by platform lives in the adapter:

    dialect         the sqlglot dialect agent SQL is parsed and checked in (security/sql_guard.py), and the
                    dialect_label the LLM is told it is writing for
    catalog()       tables, columns, keys and business descriptions, from the platform's own catalog
    query()         execution: connection, read-only enforcement, the caller's row scope, timeouts, typing
    data_version()  a fingerprint that changes when the data changes (answer-cache invalidation)

What stays in the core: which tables are offered, the SQL guard, governed KPI templates, citations and audit.

Security contract for query() - every adapter must keep all of these (tests/contracts/test_analytics_store.py):
  1. Read-only. Run in a read-only transaction and/or as a principal that can only SELECT.
  2. Row scope. Rows of tables marked `store_scoped` are limited to `scope.stores`, enforced by the platform
     (Postgres RLS, Snowflake row access policies, Unity Catalog row filters, SQL Server security policies) or, where
     the platform can't, by the adapter before the SQL runs. Never trusted to the LLM's WHERE clause.
  3. Bounded. A statement timeout, and at most `limit` rows returned (truncated=True if there were more).
  4. Parameters. When `params` is given, the SQL uses portable `:name` placeholders (as KPI templates in
     app.kpi_definitions do) and the adapter binds them in its driver's style. Without params the SQL is sent as is.
  5. Errors. Database errors are raised as QueryError with the database's message, so an agent can read it and fix
     its SQL. Never leak driver exception types.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

if TYPE_CHECKING:
    from retail_insights_copilot.security.scope import UserScope


class QueryError(RuntimeError):
    """The database rejected or failed the query. str(e) is the database's message, written for the agent."""


class ColumnInfo(TypedDict):
    name: str
    type: str                          # the platform's type name, e.g. "numeric(12,2)", "NVARCHAR(50)"
    description: NotRequired[str]


class TableInfo(TypedDict):
    name: str                          # unqualified; agent SQL may also qualify it with AnalyticsStore.schema
    description: str | None
    store_scoped: bool                 # rows are limited to the caller's stores (see the security contract)
    columns: list[ColumnInfo]
    primary_key: str | None            # e.g. "PRIMARY KEY (store_id, business_date)"
    foreign_keys: list[str]


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]         # JSON-ready values: numbers, strings, booleans, ISO dates, None
    truncated: bool = False


class AnalyticsStore(ABC):
    #: sqlglot dialect name used to parse and check agent SQL: postgres, tsql, oracle, snowflake, bigquery, databricks...
    dialect: str = "postgres"
    #: shown to the LLM ("write SQL for ...") and in error messages
    dialect_label: str = "SQL"
    #: the one schema agent SQL may name explicitly (unqualified table names are always allowed)
    schema: str = ""
    #: dialect-specific functions the SQL guard rejects in agent SQL, on top of its generic deny list
    forbidden_functions: frozenset[str] = frozenset()
    forbidden_function_prefixes: tuple[str, ...] = ()

    @abstractmethod
    async def catalog(self) -> list[TableInfo]:
        """The tables agents may query (adapters exclude system and non-analytics tables)."""

    @abstractmethod
    async def query(self, scope: UserScope, sql: str, params: dict[str, Any] | None = None, *,
                    limit: int | None = None) -> QueryResult:
        """Run one read-only statement for `scope`. See the module docstring for the contract."""

    async def data_version(self) -> str:
        """A value that changes whenever the data changes ('' if the platform can't tell; caches then rely on TTL)."""
        return ""

    @abstractmethod
    async def ping(self) -> bool: ...

    async def aclose(self) -> None:
        return None

"""Adapters: the technology behind each port. One module per technology; each class implements one port.

BUILTIN maps the names used in config/infrastructure.yaml to "module:Class". Modules are imported only when their
adapter is selected, so a deployment needs only the SDKs of the adapters it uses.

Adding an adapter (e.g. SQL Server for the analytics store):
  1. Write a class that subclasses the port (retail_insights_copilot.ports.analytics.AnalyticsStore) and keeps its
     documented contract. Constructor keyword arguments = the `options:` in the yaml; no I/O in the constructor.
  2. Either add it here and in this package (built-in), or ship it in its own package and reference it from the yaml
     as `adapter: your_package.module:Class` - no change to this repository at all.
  3. Run the port's contract tests against it (tests/contracts/) and `make infra-check`.
"""

_PKG = "retail_insights_copilot.adapters"

BUILTIN: dict[str, dict[str, str]] = {
    "llm": {
        "openai_compatible": f"{_PKG}.openai_compatible:OpenAICompatibleLLM",
    },
    "embeddings": {
        "openai_compatible": f"{_PKG}.openai_compatible:OpenAICompatibleEmbeddings",
    },
    "speech": {
        "openai_compatible": f"{_PKG}.openai_compatible:OpenAICompatibleSpeech",
    },
    "analytics_store": {
        "postgres": f"{_PKG}.postgres:PostgresAnalyticsStore",
    },
    "knowledge_base": {
        "pgvector": f"{_PKG}.postgres:PgVectorKnowledgeBase",
    },
    "object_store": {
        "s3": f"{_PKG}.s3:S3ObjectStore",
        "filesystem": f"{_PKG}.local_files:FileSystemObjectStore",
    },
    "cache": {
        "redis": f"{_PKG}.redis_cache:RedisCache",
        "memory": f"{_PKG}.memory_cache:MemoryCache",
    },
    "tracing": {
        "mlflow": f"{_PKG}.mlflow_tracing:MlflowTracer",
        "none": f"{_PKG}.noop:NoopTracer",
    },
    "prompt_store": {
        "mlflow": f"{_PKG}.mlflow_prompts:MlflowPromptStore",
        "bundled": f"{_PKG}.noop:BundledPromptStore",
    },
    "identity": {
        "local_accounts": f"{_PKG}.local_accounts:LocalAccountsIdentity",
    },
}

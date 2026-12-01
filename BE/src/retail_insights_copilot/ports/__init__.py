"""Ports: the interfaces the core depends on. Technology lives behind them, in adapters.

    driving side (inbound)            THE CORE                         driven side (outbound)
    ┌───────────────────────┐    ┌──────────────────────────┐    ┌──────────────────────────────────┐
    │ FastAPI routers (api/)│───►│ chat/, copilot/, agents/ │───►│ ports/*          (this package)  │
    │ MCP servers           │    │ verified/, uploads/,     │    │   ▲ implemented by               │
    │ A2A agent endpoints   │    │ prompts/, security/      │    │ adapters/*  (Postgres, Redis,    │
    └───────────────────────┘    └──────────────────────────┘    │  S3, OpenAI-compatible, MLflow…) │
                                                                 └──────────────────────────────────┘
                     wired by infrastructure.py from config/infrastructure.yaml

| Port (yaml key)   | Interface                         | What the core needs from it                           |
|-------------------|-----------------------------------|-------------------------------------------------------|
| llm               | llm.LLMProvider                   | chat models for the agents, one-shot completions      |
| embeddings        | embeddings.EmbeddingProvider      | text -> vectors                                       |
| speech            | speech.SpeechProvider             | speech -> text, text -> speech                        |
| analytics_store   | analytics.AnalyticsStore          | catalog + read-only SQL over the client's data, scoped|
| knowledge_base    | knowledge.KnowledgeBase           | the organisation's procedure documents (search, read) |
| object_store      | object_store.ObjectStore          | user files and derived tables                         |
| cache             | cache.Cache                       | hot conversation window, session context, locks       |
| tracing           | tracing.Tracer                    | one trace per chat turn across services               |
| prompt_store      | prompts.PromptStore               | versioned prompt templates                            |
| identity          | identity.IdentityProvider         | who is calling                                        |

Rules for ports:
  * Named for what the core needs, in the core's language - not after a product.
  * Only standard-library / vendor-neutral types cross them (dicts, dataclasses, LangChain's BaseChatModel for the
    agent runtime). No driver objects, no vendor exceptions: adapters translate errors into the port's own.
  * The docstrings are the contract. Behaviour an adapter must keep (e.g. "query() enforces the caller's data
    scope", "add() is atomic") is written there and checked by tests/contracts.
"""

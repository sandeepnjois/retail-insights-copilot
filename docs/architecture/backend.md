# Backend map

Every backend package and module with the first paragraph of its docstring. This page is generated from the
source on each docs build, so it lists new modules as soon as they exist; a module with an empty "What it is"
needs a module docstring (see {doc}`../contributing/documentation`). Each name links to its full
{doc}`API reference <../reference/api/index>`.

Where to start reading, by task:

| Task | Start in |
|---|---|
| Follow a chat turn | `chat/service.py`, then `copilot/orchestrator.py` |
| Understand an agent | `agents/specialist.py`, then the agent's module |
| Understand a tool | the MCP server module in `mcp_servers/`, then `mcp_servers/common.py` |
| Change who can see what | `security/scope.py`, `security/sql_guard.py`, `BE/db/tenant/003_rls.sql` |
| Change how prompts are built | `prompts/registry.py`, `prompts/session.py`, `prompts/usecase.py` |
| Add an HTTP route | `api/main.py` and the feature's `router.py` |
| Generated files | `outputs/model.py`, `outputs/validate.py`, `outputs/render_*.py` |

```{package-map} BE/src
```

## Reference model host

A pack's `model_host/` (the reference pack's is `usecases/retail/model_host`) is a separate package: a stand-in for predictive models that are normally hosted elsewhere
and registered by URL. It never imports the app (a test enforces it). See {doc}`/model-contract`.

```{package-map} usecases/retail/model_host
```

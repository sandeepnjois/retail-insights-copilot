# Configuration

Configuration lives in four places. Knowing which one to touch saves most of the "why didn't my change do
anything" moments.

| What | Where | Reaches the running app |
|---|---|---|
| Infrastructure, secrets, ports, model ids, limits | `.env` (from `.env.example`) | on restart of the services that read it |
| Domain vocabulary and branding: what the assistant is called, what the data scope is, agent cards, routing guidance | the use-case pack's `usecase.yaml` (`usecases/<name>/`, chosen by `USECASE`) | at the user's next sign-in, or after flushing session contexts on the admin screen |
| Personas, users, entitlements, KPIs, models, driver trees | seed files in the pack (`security/`, `seed/`, `kpis/`, `driver_trees/`), loaded into Postgres | after `make db-app` (admin edits on the governance screen win over seeds) |
| Prompt wording | MLflow Prompt Registry (`copilot.<name>@production`), defaults in `BE/src/.../prompts/templates/` | when the `production` alias moves (cached for `PROMPT_CACHE_SECONDS`) |

## `.env`

Read once per process by `config.py` into a frozen `Settings` object:

```python
from insights_copilot.config import settings

ttl_hours = settings().answer_cache_ttl_hours
```

Rules:

- Read settings through `settings()`, never `os.getenv` in feature code.
- Every new variable goes into `.env.example` too, with a comment line above it: that comment becomes its entry
  in {doc}`../reference/environment`.
- `.env` is git-ignored. `.env.example` holds placeholders only, never a real secret.

## The use-case profile

The code, the prompts and the UI are generic. Everything that names a particular organisation, industry or
role comes from the use-case profile and the seed data. For example: what one unit of data scope is called,
which terms mean "all of my scope", the agents' display names and skills, the brand used in generated files.

See {doc}`../architecture/prompts-and-use-cases` for how profile values become prompt variables, and the
header of `usecases/retail/usecase.yaml` for every key.

## Chat models

`LLM_MODEL_ID` is the default model. People can pick another one per message from the catalog in
`BE/config/chat_models.yaml`, which `BE/scripts/sync_chat_models.py` builds from the gateway (it checks that
each model supports tool calling). Within a turn, code reads the active model with `llm.active_model()`, never
`settings().llm_model`, so a person's choice applies to every agent the turn calls.

# Prompts and use cases

The platform is use-case agnostic: one codebase, one set of prompt templates, any organisation. Three pieces
make that work.

## 1. Generic prompt templates in a registry

Every agent's system prompt is a template with `{{variable}}` placeholders, versioned in the MLflow Prompt
Registry (`prompts/registry.py`):

```text
MLflow  prompts:/copilot.data_analyst@production   ← edited, versioned and promoted in the MLflow UI
    │  (cached per process for PROMPT_CACHE_SECONDS)
    ▼
Prompt.render(variables)     placeholders filled from the session context plus per-call values
```

- Names are `<PROMPT_NAMESPACE>.<prompt>`, resolved through the alias `PROMPT_ALIAS` (default `production`).
- The repo's `BE/src/.../prompts/templates/*.md` are the defaults that `make prompts` registers, and the
  fallback when MLflow is unreachable (the trace then records `source: bundled`).
- `make prompts` never overwrites an edit made in the MLflow UI.
- The prompt versions a turn used are saved on the message and linked to its trace, and they are part of the
  answer-cache key.

All templates and their variables: {doc}`../reference/prompts`. To change one: {doc}`../how-to/change-a-prompt`.

## 2. The use-case profile

The pack's `usecase.yaml` (`usecases/<name>/`, chosen by `USECASE`) holds everything domain specific the templates need: what
the assistant and the organisation are called, what one unit of data scope is, which phrases mean "all of my
scope", agent card names and skills, routing and answer guidance, the brand for generated files. It is read by
`prompts/usecase.py`.

## 3. The session context

At sign-in, `prompts/session.py` builds the prompt variables for one person and stores them in Redis:

```text
POST /api/session ─► use-case profile + persona (app.personas) + the user (name, data scope, KPIs, sources)
                  ─► SET session:{user_id}:{persona}:context   (JSON, sliding TTL)
each chat turn    ─► prompt_vars(ctx, agent) = shared vars + that agent's vars + per-call values (today, ...)
                  ─► the orchestrator renders its prompt and sends each agent its variables over A2A
```

A miss rebuilds it from Postgres, so an expired key never fails a turn. Saving settings or flushing session
contexts on the admin screen clears it.

## Rules for contributors

- **No domain words in code, templates, UI text or tests.** If a prompt needs a domain value, add a
  variable, and put its value in the profile or the persona seed.
- **Read tenant data through the profile's bindings and the user's scope**, not hard-coded table or column
  names.
- **Tests use neutral fixtures**, so they prove the code is generic.
- A template edit in the repo reaches the running app only after it is registered and promoted in MLflow.

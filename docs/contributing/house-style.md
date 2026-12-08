# House rules

Rules that apply to every change. Several are enforced by tests.

## Use-case agnostic

The platform must work for any organisation and industry without code changes.

- No organisation, industry or role-specific words, fields or examples in code, prompt templates, UI text or
  tests. Domain values come from the use-case pack (`usecases/<name>/usecase.yaml`) and its seed data.
- Read tenant tables and columns through the profile's bindings and the user's scope, not by name in code.
- Test fixtures are neutral, which proves the code is generic.

## No em dashes

Not in UI text, code, comments, prompts, docs, seed content, or anything the model generates for users. Use a
comma, colon, parentheses or a new sentence. `BE/tests/test_typography.py` scans the repo; generated text is
scrubbed by `typography.py`.

## Security

- Identity and data scope are decided by the API and the MCP servers, never by text an LLM writes.
- Tenant data is read only through `scoped_query` (read-only transaction, row-level security), or through the
  governed KPI and verified-query paths.
- `.env` is git-ignored; never commit a secret. `.env.example` holds placeholders only.

## Architecture

- **Presentation belongs to the app.** The model chooses what to show; the app's theme and layout decide how.
- **New infrastructure goes behind an interface**, so vendor SDKs stay at the edges.
- **Everything meaningful in a turn is traced**: wrap new work in a span.
- **Settings go through `config.settings()`**, never `os.getenv` in feature code.

## Docs

- README.md and ROADMAP.md stay product-focused and current when behaviour changes.
- New code is documented as described in {doc}`documentation`; `BE/tests/test_docs.py` enforces the basics.

## Frontend

- Run `npm run build` and `npm run lint` (oxlint) in `FE/` before finishing UI work.
- Components call the backend only through `api.ts`.
- A CSS class prefix belongs to one component.

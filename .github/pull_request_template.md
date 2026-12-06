## What and why

<!-- What this changes, and why. Link the roadmap theme or issue if there is one. -->

## How it was tested

<!-- Commands run, questions asked, eval conversations, screenshots for UI changes. -->

## Checklist

- [ ] `cd BE && uv run pytest` passes; for UI changes `cd FE && npm run build && npm run lint` too
- [ ] New modules have a docstring; new frontend files have a header comment
- [ ] New settings are in `.env.example` with a comment; new `make` targets have a `## help` comment
- [ ] Docs updated where behaviour or the way to extend the system changed (README, `docs/` pages), and `make docs-check` passes
- [ ] Prompt templates changed? Say whether they still need registering or promoting in MLflow
- [ ] No domain-specific words in code, prompts, UI text or tests; no em dashes

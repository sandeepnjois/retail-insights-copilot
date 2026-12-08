# Contributing

## Workflow

1. **Branch from `main`**: `feature/<short-name>` or `fix/<short-name>`.
2. **Make the change**, following {doc}`house-style`.
3. **Update the docs in the same branch** (see {doc}`documentation`): docstrings and header comments for new code,
   the README when user-visible behaviour changes, a how-to or architecture page when the way to extend the
   system changes.
4. **Check locally**:

   ```bash
   cd BE && uv run pytest
   cd FE && npm run build && npm run lint
   make docs-check
   ```

5. **Open a pull request.** The template asks what changed, how you tested it and whether docs and prompts
   need follow-up. CI builds the docs with warnings as errors.

## Commit messages

One line that says what the change does, in the imperative or as a noun phrase, then a blank line and the why
if it isn't obvious:

```text
Answer cache: skip questions that name a different period

Embeddings score "late August" and "late September" as near-identical, so the
distinguishing terms must now match exactly.
```

## Pull request checklist

- [ ] Tests pass (`cd BE && uv run pytest`), and the UI builds and lints if it changed.
- [ ] New modules have a docstring; new frontend files have a header comment.
- [ ] New settings are in `.env.example` with a comment; new `make` targets have a `## help` comment.
- [ ] README updated if user-visible behaviour changed; architecture or how-to page updated if the way to
      extend the system changed.
- [ ] Prompt template changes: noted whether they still need registering or promoting in MLflow.
- [ ] No domain-specific words in code, prompts, UI text or tests; no em dashes anywhere.
- [ ] `make docs-check` passes.

## Getting help

Start from the {doc}`architecture overview </architecture/index>`, then the {doc}`backend map
</architecture/backend>` to find the module, then its page in the {doc}`API reference </reference/api/index>`.
Every module starts with a docstring that explains why it exists and how data flows through it.

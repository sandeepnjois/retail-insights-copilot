@PROJECT.md

# Working in this repo

- The user runs the app themselves (`make up`). Don't start, stop or restart the app's services; use a
  separate test API on port 8019 for checks and stop it afterwards.
- Commit or push only when asked. Never print or commit secrets.
- Don't touch other projects or their containers on this machine.
- Before finishing FE work, run `npm run build` and `npm run lint` in `FE/`.
- When you change a prompt template, say whether it still needs registering/promoting in MLflow.
- Entire project has to be usecase agnostic, never build any feature specific to the current usecase.
- Never use an em dash anywhere: UI text, code, comments, prompts, docs, seed content. Use a comma, colon,
  parentheses or a new sentence. Generated text (answers, titles, reports) is scrubbed by
  `BE/src/retail_insights_copilot/typography.py`; `BE/tests/test_typography.py` fails on any em dash in the repo.
- Keep the developer docs current in the same change: docstrings for new modules and public code, header comments
  for new FE files, `.env.example` comments for new settings, and the `docs/` page that covers what you changed
  (see docs/contributing/documentation.md). `cd BE && uv run pytest tests/test_docs.py` and `make docs-check`.

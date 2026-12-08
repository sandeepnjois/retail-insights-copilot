# Reference

Everything on these pages is generated from the repo on each docs build: nothing here is edited by hand, so
nothing here goes stale.

| Page | Generated from |
|---|---|
| {doc}`Python API <api/index>` | the source in `BE/src` and each pack's `model_host/` (docstrings, signatures, type hints) |
| {doc}`http-api` | the FastAPI app's OpenAPI schema |
| {doc}`environment` | `.env.example` |
| {doc}`make` | the `## help` comments in the `Makefile` |
| {doc}`scripts` | the docstrings of `BE/scripts/*.py` |
| {doc}`database` | the SQL migration headers, plus the tbls schema site (`make docs-db`) |
| {doc}`prompts` | `BE/src/.../prompts/templates/*.md` and `PURPOSE` in `register_prompts.py` |
| {doc}`../architecture/backend` | package and module docstrings |
| {doc}`../architecture/frontend` | the header comment of each frontend file |

To improve any of them, improve the source: write the docstring, the help comment or the header comment.

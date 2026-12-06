# Contributing

The developer documentation is the guide for contributors: architecture, how-to recipes, reference and house
rules. Build it locally and open it in a browser:

```bash
make docs          # docs/_build/html/index.html
make docs-serve    # live preview at http://127.0.0.1:8000
```

Start with these pages (sources in `docs/`):

- [Quickstart](docs/getting-started/quickstart.md): run the stack locally.
- [Architecture overview](docs/architecture/index.md): how a chat turn flows through the services.
- [Contributing](docs/contributing/index.md): workflow, checks and the pull request checklist.
- [House rules](docs/contributing/house-style.md): rules every change follows.
- [Writing documentation](docs/contributing/documentation.md): what is generated, and what you write.

Before opening a pull request:

```bash
cd BE && uv run pytest
cd FE && npm run build && npm run lint
make docs-check
```

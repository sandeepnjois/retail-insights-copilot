# Writing documentation

These docs are built with [Sphinx](https://www.sphinx-doc.org/), the [Furo](https://pradyunsg.me/furo/)
theme, [MyST Markdown](https://myst-parser.readthedocs.io/) and
[sphinx-autoapi](https://sphinx-autoapi.readthedocs.io/). Most of the site is generated from the code, so the
best way to improve it is usually to improve a docstring.

## Build and preview

```bash
make docs          # build into docs/_build/html
make docs-serve    # live preview at http://127.0.0.1:8000, rebuilds on save
make docs-check    # what CI runs: a clean build that fails on any warning
make docs-db       # regenerate the database schema site (docs/db) from the live database
```

The first run installs the docs dependencies (the `docs` dependency group in `BE/pyproject.toml`).

## What updates itself, and what you write

| Part of the site | Source | When you need to act |
|---|---|---|
| Python API reference | docstrings, signatures, type hints in `BE/src`, each pack's `model_host/` | write a docstring for every new public module, class and function |
| Backend map | the first paragraph of each module and package docstring | a new module or package needs a docstring (a test enforces it) |
| Frontend map | the header comment of each `FE/src` file | a new file needs a header comment (a test enforces it) |
| HTTP API | FastAPI's OpenAPI schema | tag new routers; give each handler a docstring |
| Environment variables | `.env.example` | add every new setting with a comment line above it (a test enforces it) |
| Make commands | `## help` comments in the `Makefile` | give every new target a `## help` comment (a test enforces it) |
| Scripts | each script's module docstring | write usage into the docstring |
| Migrations | each migration's header comment | start new migrations with the standard header |
| Prompt templates | the templates and `PURPOSE` in `register_prompts.py` | add a purpose for a new template |
| Product guide, model contract, evaluation, data dictionary, roadmap | `README.md`, `docs/model-contract.md`, `eval/README.md`, `usecases/retail/data_dictionary.md`, `ROADMAP.md` | keep those files current; they are included as they are |
| Architecture, how-to, contributing pages | `docs/**/*.md` | update when the design or the way to extend it changes |

`BE/tests/test_docs.py` runs with the normal test suite and fails when a module has no docstring, a frontend
file has no header comment, a setting is missing from `.env.example`, or a `make` target has no help text. It
also keeps a ratchet on undocumented public functions and classes: the count may only go down.

## Docstrings

Docstrings here are written for the next person reading the code. Lead with *why* the thing exists and how
data flows through it; the signature already says *what* it takes.

**Module docstrings** are the most valuable: they appear at the top of every API page and in the backend map.
Explain the module's job, draw the flow if it helps, and name the non-obvious rules:

```python
"""Semantic answer cache: reuse a recent answer when the same question is asked again in the same scope.

    first question of a chat ──► lookup ── hit ──► copy the source answer (no LLM calls)
                                    └─ miss ──► normal turn ──► store

What makes a hit: same scope, same model / data / prompt versions, similar question with identical
distinguishing terms. Doubtful cases miss, which only costs a normal answer.
"""
```

Indented blocks (diagrams, command examples, route tables) are rendered exactly as written, so ASCII diagrams
work as they do in the source.

**Function and class docstrings**: one line for simple things. For anything with non-obvious arguments, return
values or errors, use Google style; Napoleon renders the sections:

```python
def fill_scope_input(schema: dict, inputs: dict, scope: UserScope) -> dict:
    """Validate a model run's inputs and fill in the data scope.

    Args:
        schema: The model's input JSON Schema, from its descriptor.
        inputs: What the agent asked for.
        scope: The caller's data scope; the scope input is filled from it, never trusted from the agent.

    Returns:
        The inputs to send to the endpoint.

    Raises:
        ScopeError: The inputs name scope items outside the caller's access.
    """
```

Formatting notes: `single backticks` render as code. Don't use em dashes (a test fails on them).

## Frontend header comments

Every `.ts` / `.tsx` file starts with a block comment: what the file is for, and anything non-obvious about how
it works. The first paragraph appears in the {doc}`frontend map </architecture/frontend>`.

```ts
/*
 * The Sources panel: every source an answer cites (data results, knowledge passages, uploaded files, model
 * estimates), grouped by kind, with a preview of each.
 */
```

## Hand-written pages

Pages are Markdown (MyST) in `docs/`. To add one, create the file and add it to a `toctree` (most sections
list their pages in `docs/index.md`). Useful syntax:

````md
{doc}`/architecture/chat-turn`                     link to a page
{py:func}`insights_copilot.config.settings` link to an API object
[source](../BE/src/insights_copilot/llm.py) a repo file: becomes a link to the file on GitHub

```{note}
An admonition. Also: tip, warning, important.
```

```mermaid
flowchart LR
  A --> B
```
````

Keep pages task-oriented and short. Explain the design and the rules; don't restate what the generated
reference already shows.

## How it works

- `docs/conf.py`: configuration. Its docstring explains the setup.
- `docs/_ext/repo_docs.py`: the local extension that generates the reference pages from the repo, rewrites
  repo links in included Markdown, renders indented docstring blocks literally, and limits docstring
  inheritance to this repo's classes.
- `docs/_templates/autoapi/`: the API reference index template.
- `.github/workflows/docs.yml`: builds the docs on every pull request (warnings fail the build) and can
  publish them to GitHub Pages from `main`.

# Retail Insights Copilot

A persona-aware analytics copilot. People ask questions in plain language and get grounded, cited answers
over their organisation's governed data, its procedures and their own files, with charts, tables, diagnoses,
forecasts and generated documents. The platform is generic: everything about a particular organisation or
industry comes from a use-case profile and seed data, never from the code.

This site is the **developer documentation**: how the system is built, how to run it, how to extend it and
the reference for every module, route, setting and command.

```{admonition} New here? Start with these three pages
:class: tip

1. {doc}`getting-started/quickstart`: run the whole stack locally in about ten minutes.
2. {doc}`architecture/index`: how one chat turn flows through the API, the orchestrator, the agents and the
   MCP servers.
3. {doc}`contributing/index`: the workflow, the house rules and how to keep these docs current.
```

## Where to find what

| I want to ... | Go to |
|---|---|
| Run the app on my machine | {doc}`getting-started/quickstart` |
| Understand how the pieces fit together | {doc}`architecture/index` |
| Find the module that does X | {doc}`architecture/backend`, {doc}`architecture/frontend` |
| Add a tool, an agent, a route, a prompt or a migration | {doc}`how-to/index` |
| Look up a function or class | {doc}`reference/api/index` |
| Look up an HTTP route | {doc}`reference/http-api` |
| Look up a setting, a `make` command or a script | {doc}`reference/index` |
| Read what each feature does, from a user's point of view | {doc}`features/product-guide` |
| Serve a predictive model to the copilot | {doc}`model-contract` |
| Measure answer quality | {doc}`features/evaluation` |
| Write or fix documentation | {doc}`contributing/documentation` |

```{toctree}
:hidden:
:caption: Getting started

getting-started/quickstart
getting-started/configuration
getting-started/daily-workflow
```

```{toctree}
:hidden:
:caption: Architecture

architecture/index
architecture/chat-turn
architecture/agents-and-tools
architecture/data-and-security
architecture/prompts-and-use-cases
architecture/observability
architecture/alerts
architecture/backend
architecture/frontend
```

```{toctree}
:hidden:
:caption: How-to guides

how-to/index
how-to/add-mcp-tool
how-to/add-agent
how-to/add-api-route
how-to/change-a-prompt
how-to/add-migration
how-to/write-tests
```

```{toctree}
:hidden:
:caption: Features

Product guide <features/product-guide>
Predictive model contract <model-contract>
Evaluation <features/evaluation>
Data dictionary <features/data-dictionary>
```

```{toctree}
:hidden:
:caption: Reference

reference/index
Python API <reference/api/index>
reference/http-api
reference/environment
reference/make
reference/scripts
reference/database
reference/prompts
```

```{toctree}
:hidden:
:caption: Project

contributing/index
contributing/documentation
contributing/house-style
Roadmap <project/roadmap>
```

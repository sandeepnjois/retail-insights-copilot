# Change a prompt

Prompts are served from the MLflow Prompt Registry, not read from the repo at runtime. A change has two
halves: the template in the repo (reviewed in a pull request) and the version the app serves (moved in
MLflow).

## Edit the template

Templates are in `BE/src/retail_insights_copilot/prompts/templates/<name>.md`. The full list, with each
template's purpose and variables, is in {doc}`/reference/prompts`.

- Keep it generic: anything domain specific is a `{{variable}}`, with its value in `data/usecase.yaml` or the
  persona seed (see {doc}`/architecture/prompts-and-use-cases`).
- A new variable must be provided by `prompts/session.py` (shared or per agent) or added per call by the code
  that renders the prompt. A placeholder nobody fills is rendered empty.

## Publish it

```bash
make prompts-update                     # add the repo template as a new version where it differs (alias unchanged)
cd BE && uv run python scripts/register_prompts.py --update --promote --only <name>   # ... and serve it
```

```{warning}
`--promote` without `--only` promotes *every* template that differs from MLflow, including ones someone
edited in the MLflow UI on purpose. Always pass `--only <name>`.
```

Running processes pick the new version up within `PROMPT_CACHE_SECONDS` (default 60). Set `PROMPT_ALIAS=latest`
locally to serve every saved version immediately.

## Check it

- `make chat Q="..."` and open the trace (`make mlflow`): the agent span records which prompt version it used.
- Run the relevant eval conversations: `make eval ARGS="--conversations CV03,CV13"`.

In a pull request that changes a template, say whether it still needs registering or promoting in MLflow.

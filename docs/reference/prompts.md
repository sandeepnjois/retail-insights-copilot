# Prompt templates

The generic prompt templates bundled with the app. At runtime each one is served from the MLflow Prompt
Registry as `<PROMPT_NAMESPACE>.<name>@<PROMPT_ALIAS>` (default `copilot.<name>@production`); the files below
are the defaults `make prompts` registers and the fallback when the registry is unreachable. See
{doc}`../architecture/prompts-and-use-cases` and {doc}`../how-to/change-a-prompt`.

The purpose column comes from `PURPOSE` in `BE/scripts/register_prompts.py`; the variables are the
`{{placeholders}}` found in each template.

```{prompt-templates}
```

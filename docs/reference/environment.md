# Environment variables

Every setting the backend, the loaders and docker compose read from `.env`. This page is generated from
[`.env.example`](../../.env.example) on every docs build, so it always matches the file. Copy that file to
`.env` (`make env` does it) and fill in the secrets.

How settings reach the code: `BE/src/.../config.py` reads them once into a frozen `Settings` dataclass
({py:func}`retail_insights_copilot.config.settings`). Read settings through it, never with `os.getenv` in feature
code, so every setting has one name, one default and one place to look.

```{tip}
Adding a setting: add it to `Settings` in `config.py` *and* to `.env.example` with a comment line above it.
The comment becomes its description here. Put it under the matching `# --- Section ---` header.
```

```{env-vars}
```

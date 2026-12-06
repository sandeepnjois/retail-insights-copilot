# Write tests

```bash
cd BE && uv run pytest              # everything; no services needed
cd BE && uv run pytest tests/test_diagnostics.py -k mix
```

The test suite runs **without** Postgres, Redis, MLflow or the LLM gateway. That is a design choice: logic is
kept separable from infrastructure so it can be tested on its own.

## Patterns used here

**Run SQL on DuckDB over the CSVs.** Governed SQL (KPIs, driver trees) is written to run on both Postgres and
DuckDB. Tests load `data/structured/*.csv` into an in-memory DuckDB and run the real SQL
(`tests/test_kpi_catalog.py`, `tests/test_diagnostics.py`).

**Inject the side effect.** The driver-tree engine takes a tree and a `run(sql)` callable instead of a
connection, so a test can pass DuckDB. Prefer this shape for new logic.

**Test the contract, not the vendor.** The predictive-model tests run the reference model host in process and
the copilot's contract client over a mocked HTTP transport (`tests/test_predictive.py`).

**Scan the repo for rules.** Some house rules are tests: `tests/test_typography.py` fails on an em dash anywhere
in the repo, and `tests/test_docs.py` checks that every module has a docstring.

## What to test

- Pure logic: parsing, validation (`vizspec`, `sql_guard`, outputs checks), calculations, renumbering.
- Contracts between services: the shape of what a tool returns, what a renderer accepts.
- Security rules: that out-of-scope input is refused.

Keep fixtures neutral (no domain words) so the tests also prove the code is generic.

## End-to-end quality: the eval set

Unit tests cannot tell you whether answers are right. The eval set can: 140 multi-turn conversations graded
against an answer key, logged to MLflow.

```bash
make eval-check                                   # the eval set itself is consistent (no services)
make eval ARGS="--conversations CV03,CV13"        # run some conversations against the running app
make eval-dashboard                               # compare runs
```

See {doc}`/features/evaluation`.

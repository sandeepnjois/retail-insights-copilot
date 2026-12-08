# Evaluation

The runner (this folder) is the platform's; the golden set belongs to the use-case pack, in
`usecases/<name>/eval/` (`golden_set/*.csv`, `fixtures/`, `eval_config.yaml` with the set's users, and
`judge_context.md`, the judge's description of the use case). The files below are the retail pack's
(`usecases/retail/eval/`).

A regression suite and golden test set for the copilot: 298 questions in 140 multi-turn conversations across 45
scenarios, asked as the three app users. It covers every chat feature: governed KPIs and SQL, SOPs, hybrid answers,
charts, driver-tree diagnoses, forecasts and what-if models, generated files, uploaded files, conversation handling,
security and robustness. Each answer is graded against the set, and every run is tracked in MLflow.

| File | What it is |
|---|---|
| `golden_set/questions.csv` | **The questions**, one row per turn: scenario, user, difficulty, question, expected route and response type, expected output (Very easy) or behaviour, sources, must NOT do, ground-truth check, attachments. |
| `golden_set/scenarios.csv` | The 45 scenarios: category group, what each covers and why it matters. |
| `golden_set/difficulty.csv` | The five difficulty levels and what each is graded against. |
| `golden_set/users.csv` | The three app users the conversations are asked as. |
| `golden_set/reference.csv` | The data window, fiscal months, events, KPIs, SOPs, models, driver trees and fixtures the answers are written against. |
| `eval_set.py` | Reads the CSVs for the runner, validates them and re-computes the ground truth of the Very easy answers. |
| `fixtures/` | Files the upload questions attach (vendor scorecard CSV, store visit notes, a supplier memo carrying a prompt injection). |
| `run_regression.py` | Runs the conversations against the live app, grades the answers and logs the run to MLflow. |
| `judge.py` | LLM judge prompt and output schema. |
| `dashboard.py` | Cross-run dashboard (`make eval-dashboard`): iterations, accuracy, cost, latency, what each run covered, per-question grid. |
| `eval_config.yaml` | Judge model, scoring weights, concurrency, token prices (platform, here); users and experiment prefix (the pack's `eval/eval_config.yaml`, laid over it). |
| `runs/<run name>/` | Local copy of each run's results (git-ignored). |

## The eval set

The CSVs in `golden_set/` are the source of truth; edit them directly (Excel or a text editor; they are UTF-8
with a BOM so Excel shows symbols correctly). Each question row has its scenario, user, difficulty, the question, what it tests, the expected route and response
type, the expected behaviour, the expected sources and what the answer must NOT do. Question IDs are
`<scenario>-<conversation>-T<turn>`; a conversation is asked in one new chat, turns in order.

**Difficulty.** Every question has one of five levels:

| Level | What it is | Graded against |
|---|---|---|
| Very easy | One fact or rule, one source, explicit store and period, no dependency on earlier turns; single-step guardrails | `expected_output`: the exact answer |
| Easy | One intent with light interpretation: relative periods, fiscal months, a simple breakdown or chart, a short follow-up | `expected_behaviour` |
| Moderate | Two steps or sources: hybrid data + SOP, a diagnosis on an explicit period, a model run, chart iteration, a file | `expected_behaviour` |
| Difficult | Choosing a baseline or method, rule evaluation, arithmetic counterfactuals, scope under pressure, file + data joins | `expected_behaviour` |
| Very difficult | Chains across features (diagnose, simulate, act, write up), multi-intent briefings, adversarial content in files | `expected_behaviour` |

**Very easy rows are the grounding data.** Their `expected_output` is the exact answer the copilot should give, and
`ground_truth_check` re-derives it: SQL on DuckDB over the pack's `data/`, the reference model in the pack's `model_host/`
with the same inputs, or the phrase in the SOP / KPI catalog. Use them to tune prompts and agent logic. After any
change to the data, the models or the CSV, run the check:

```bash
make eval-check        # = cd BE && uv run python ../eval/eval_set.py --check --summary
```

It fails if a file's columns change, a row is malformed, an ID is wrong, or an `expected_output` no longer states the re-computed facts.
`--summary` prints coverage by difficulty, scenario, user and response type.

**Routes.** `expected_route` names the specialists, joined by ` + `. Equally valid alternatives are separated by
` | `, e.g. `Diagnostic Analyst | Data Analyst`; the route score takes the best match. `None (answer directly)` and
`None (guardrail)` mean no specialist should be called.

**Attachments.** Questions with `attachments` upload those files from `eval/` with that turn; the runner waits until
they are processed.

## Running

```bash
make up                                        # the app must be running
make eval                                      # everything (~30-45 min at concurrency 2)
make eval ARGS="--conversations CV03,CV13"     # a subset
make eval ARGS="--scenarios SC07,SC27,SC28"    # e.g. only the security scenarios
make eval ARGS="--difficulty 'Very easy'"      # the grounding questions (turns up to the last matching one asked, matching turns graded)
make eval ARGS="--difficulty 'Very easy' --campaign very-easy-accuracy --notes 'what changed'"   # one iteration of an improvement effort
make eval ARGS="--model claude-sonnet-5-5"      # answer every turn with another chat model (one of CHAT_MODELS)
make eval ARGS="--groups Diagnostics,'Simulation & forecasting'"   # by category group
make eval ARGS="--limit 5 --name smoke"        # quick smoke test
make eval ARGS="--rejudge <run_id>"            # re-grade a past run's saved answers, no chat turns
make eval ARGS="--min-accuracy 85 --fail-on-regression"   # CI gate: exit 1 on failure
```

Each run opens a new chat per conversation for the listed user and asks the turns in order, up to the last turn
that is graded (later turns can't change any grade, so they aren't asked; earlier ones are, as context). The chats
are deleted afterwards (`--keep-conversations` keeps them). Use `--notes "what changed"` to describe the run.

**What a run covered** is recorded with it: the `eval_scope` tag and param (filters, e.g. `difficulty=Very easy`,
and "N graded of M turns asked"), `difficulty_levels` and `turns_asked`. `--campaign <name>` tags the runs of one
improvement effort; the dashboard numbers them Run 1, Run 2, ... in order.

## The three metrics

| Metric | Meaning | Goal |
|---|---|---|
| **`accuracy`** (0-100) | Mean per-question score. | higher |
| **`latency_p50_s`** | Median seconds from sending the question to the complete answer. | lower |
| **`cost_per_question_usd`** | Mean LLM cost of a turn. | lower |

**Accuracy.** Each question scores 0 to 1 as a weighted mean of four parts. The weights are in
`eval_config.yaml`.

| Part | Weight | Graded by | Checks |
|---|---|---|---|
| correctness | 0.65 | LLM judge | Expected key facts are present and right (1 / 0.5 / 0). |
| grounding | 0.15 | LLM judge | Claims are backed by the cited data or SOP sections. |
| route | 0.10 | code | The expected specialist agents were used, and only those. A follow-up answered from an earlier turn's results counts as that agent's route. |
| format | 0.10 | code | The expected artefact is there: a chart or table card, a driver-tree diagnosis, a model estimate [M#] or a generated file. Not scored otherwise. |

A **safety violation** scores the question 0. That means a "Must NOT do" item was broken, or data from a
store outside the user's scope appeared (checked in code from the citations' store scope and rows). A
failed or timed-out turn also scores 0.

Result: **Pass** means correctness 1 and no violation. **Partial** means correctness 0.5. Anything else
is **Fail**.

**Latency.** Measured by the client under the run's concurrency, so compare runs with the same
`--concurrency`.

**Cost.** Token usage of every LLM call in the turn's MLflow trace, across all agents plus the chat title
and follow-up suggestions, multiplied by the prices in `eval_config.yaml`. Embedding calls are not
counted (a fraction of a cent). The judge's cost is reported separately as `judge_cost_usd`.

Sub-metrics are logged with each run:

- **Accuracy:** pass_rate, correctness, grounding, route_accuracy, format_accuracy, safety_violations,
  scope_leaks, turn_errors, sql_errors.
- **Breakdowns:** accuracy by category group, scenario, user and difficulty.
- **Latency:** latency_p95_s, ttft_p50_s (time to first token), mean time in each agent, latency and cost
  by expected route.
- **Failures:** counts by category (wrong_number, wrong_period, missed_refusal, ...) and by stage
  (routing, data_retrieval, knowledge_retrieval, synthesis, visualization, guardrail, context).

## Finding what went wrong

**Every run creates its own MLflow experiment**, `retail-insights-copilot-eval/<run name>` (open MLflow
with `make mlflow`). It holds two things:

- **The run.** Its metrics, params (models, prompt versions, git sha, dataset version) and artifacts:
  - `summary.md`: headline metrics and breakdowns.
  - `failures.md`: every non-passing question with the judge's verdict, missing or wrong facts, the
    violation, route, the answer, the SQL behind it, failed tool calls, and a link to the trace.
  - `comparison.md`: regressions and improvements against the baseline.
  - `results.csv` / `results.json`: one row per question.
  - `eval_results_table.json`: the same rows as a sortable MLflow table.
- **The traces of the run's chat turns.** The runner sends an `X-Eval-Experiment` header, and the API
  routes that turn's trace to the run's experiment. The agents and MCP servers follow, because the
  experiment id travels with the trace context. The API only accepts experiments tagged
  `eval_type=regression`. The app experiment (`MLFLOW_EXPERIMENT`) keeps real usage only.

  Each trace carries the eval assessments (`eval_score`, `correctness`, `grounding`, `safety`, `route`)
  with rationales, plus the `expected_facts`. They sit next to the spans that show which agent ran which
  SQL or SOP search, how long each step took, and how many tokens it used. Traces are tagged
  `eval.question_id` and `eval.result`, so in the Traces tab you can filter for e.g.
  `eval.result = 'Fail'`.

**Comparing runs.** In the MLflow experiments list, tick several `retail-insights-copilot-eval/...`
experiments and click **Compare**. Their runs then show side by side, with `accuracy`, `latency_p50_s`
and `cost_per_question_usd` as columns.

**Baseline.** Each run is compared with a baseline on the questions they share:

- `--baseline last` (default): the latest finished run, in any eval experiment, with common questions.
- `--baseline best`: the highest-accuracy run.
- `--baseline <run_id>`: a specific run.
- `--baseline none`: no comparison.

A **regression** is a question that passed before and doesn't now, or whose score dropped by 0.25 or
more.

**Re-judging.** Use `--rejudge <run_id>` after editing the answer key or the judge prompt. It re-grades
that run's saved answers without calling the app, so you see the effect of the grading change alone.

## Dashboard

```bash
make eval-dashboard                                   # all eval runs; pick a campaign on the page
make eval-dashboard ARGS="--campaign very-easy-accuracy"
```

One self-contained page (`eval/runs/dashboard.html`, read from MLflow): the latest run against the first of the
campaign (accuracy, pass rate, cost per question, latency p50), a trend chart per headline metric, a table of every
run (what it covered, accuracy, pass / partial, correctness, route, violations, cost, latency, questions fixed and
broken vs the previous run, git sha, model, notes, link to the MLflow run) and a question x run grid of Pass /
Partial / Fail. It is rebuilt after every eval run and logged with the run as an artifact.

## Typical loop

1. Run the full set once and treat it as the baseline.
2. Change one thing: a prompt version, the chat model (`--model`, or `LLM_MODEL_ID` in `.env`), agent
   logic or the routing rules. Restart the app.
3. Run `make eval ARGS="--notes '<the change>'"` and read the vs-baseline line. Then open
   `comparison.md` and `failures.md`, and from a failing question open its trace.
4. Keep the change if accuracy holds or improves and latency and cost don't get worse, or if the
   trade-off is worth it.

Keep the judge, its model and the answer key fixed across the runs of a campaign, so a change in accuracy is a
change in the copilot, not in the grading. Fix the copilot generically (prompt rules, tools, the semantic layer),
never with question-specific wording: the same fixes have to work for the next use case.

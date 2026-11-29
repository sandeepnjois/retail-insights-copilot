# Evaluation

A regression suite for the copilot: 146 questions in 38 multi-turn conversations, asked as the three app
users. Each answer is graded against an answer key, and every run is tracked in MLflow.

| File | What it is |
|---|---|
| `build_eval_questions.py` | The question set: scenarios, conversations and turns. Writes the xlsx and CSVs. |
| `expected_answers.py` | Answer key per Question ID: expected key facts, expected sources, must NOT do. |
| `run_regression.py` | Runs the conversations against the live app, grades the answers and logs the run to MLflow. |
| `judge.py` | LLM judge prompt and output schema. |
| `eval_config.yaml` | Users, judge model, scoring weights, concurrency, token prices. |
| `runs/<run name>/` | Local copy of each run's results (git-ignored). |

## Running

```bash
make up                                        # the app must be running
make eval                                      # everything (~30-45 min at concurrency 2)
make eval ARGS="--conversations CV03,CV13"     # a subset
make eval ARGS="--scenarios SC07,SC27,SC28"    # e.g. only the security scenarios
make eval ARGS="--limit 5 --name smoke"        # quick smoke test
make eval ARGS="--rejudge <run_id>"            # re-grade a past run's saved answers, no chat turns
make eval ARGS="--min-accuracy 85 --fail-on-regression"   # CI gate: exit 1 on failure
```

Each run opens a new chat per conversation for the listed user and asks the turns in order. The chats are
deleted afterwards (`--keep-conversations` keeps them). Use `--notes "what changed"` to describe the run.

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
| format | 0.10 | code | A chart or data card is present when one is expected. Not scored otherwise. |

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
- **Breakdowns:** accuracy by category group, scenario and user.
- **Latency:** latency_p95_s, ttft_p50_s (time to first token), mean time in each agent, latency and cost
  by expected route.
- **Failures:** counts by category (wrong_number, wrong_period, missed_refusal, ...) and by stage
  (routing, data_retrieval, sop_retrieval, synthesis, visualization, guardrail, context).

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

## Typical loop

1. Run the full set once and treat it as the baseline.
2. Change one thing: a prompt version, the model in `.env` (e.g. `gpt-4.1` vs `gpt-4.1-mini`), agent
   logic or the routing rules. Restart the app.
3. Run `make eval ARGS="--notes '<the change>'"` and read the vs-baseline line. Then open
   `comparison.md` and `failures.md`, and from a failing question open its trace.
4. Keep the change if accuracy holds or improves and latency and cost don't get worse, or if the
   trade-off is worth it.

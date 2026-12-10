"""Register the generic prompt templates (src/.../prompts/templates/*.md) in the MLflow Prompt Registry.

  uv run python scripts/register_prompts.py              # register missing prompts; report the rest
  uv run python scripts/register_prompts.py --update     # also add the repo template as a NEW version where it differs
  uv run python scripts/register_prompts.py --update --promote   # ... and move the serving alias to it
  uv run python scripts/register_prompts.py --check      # report only, change nothing
  uv run python scripts/register_prompts.py --update --promote --only diagnostic_analyst   # just these prompts

Safe to re-run. Edits made in the MLflow UI are never overwritten: a prompt that already exists only gets a
new version with --update, and the alias the app serves (PROMPT_ALIAS, default `production`) only moves with
--promote. A newly registered prompt gets the alias straight away. --promote also serves a version that was
registered earlier without it (latest matches the repo, the alias is behind).
"""

from __future__ import annotations

import argparse
import os
import sys
import urllib.request

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

from insights_copilot import observability as obs  # noqa: E402
from insights_copilot.config import settings  # noqa: E402
from insights_copilot.prompts.registry import bundled_names, bundled_template, client, variables_of  # noqa: E402

PURPOSE = {
    "orchestrator": "Copilot orchestrator: persona framing, routing to specialist agents, citation and answer rules",
    "orchestrator_files": "Orchestrator: section added when the user attached files to the chat",
    "orchestrator_wrap_up": "Orchestrator: final-answer instruction when the agent loop hits its step limit",
    "orchestrator_prior_data": "Orchestrator: sources from earlier answers in the chat, to answer follow-ups without new agent calls",
    "data_analyst": "Data Analyst agent: governed KPIs and read-only SQL over the organisation's database",
    "knowledge_advisor": "Knowledge advisor agent: answers from the organisation's knowledge documents with citations",
    "document_analyst": "Document Analyst agent: answers from files uploaded to the chat (text search + SQL)",
    "viz_designer": "Visualization Designer agent: writes validated Vega-Lite chart specs",
    "follow_ups": "Ask-next suggestions after each answer (JSON output)",
    "chat_title": "Short title for a new chat",
    "scenario_analyst": "Scenario Analyst agent: forecasts and what-if scenarios with the registered predictive models",
    "orchestrator_models": "Orchestrator: section added when the user's persona has predictive models (forecasts, what-ifs)",
    "diagnostic_analyst": "Diagnostic Analyst agent: why-questions answered by walking the KPI driver trees",
    "orchestrator_diagnostics": "Orchestrator: section added when the user's persona has KPI driver trees (why-questions)",
    "verified_query_draft": "Admin review: draft a verified query (name, questions, parameterised SQL) from agent SQL (JSON output)",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="add the repo template as a new version where it differs")
    ap.add_argument("--promote", action="store_true", help="with --update: move the serving alias to the new version")
    ap.add_argument("--check", action="store_true", help="report only")
    ap.add_argument("--only", nargs="+", metavar="NAME", help="limit to these prompts (template names, no namespace)")
    args = ap.parse_args()

    s = settings()
    uri, ns, alias = s.mlflow_tracking_uri, s.prompt_namespace, s.prompt_alias
    if not uri:
        print("MLFLOW_TRACKING_URI is empty: prompts are served from the bundled templates.")
        return 0
    try:
        urllib.request.urlopen(f"{uri.rstrip('/')}/health", timeout=3)
    except Exception as e:  # noqa: BLE001
        print(f"MLflow is not reachable at {uri} ({e}). Start it with `make infra`, then re-run `make prompts`.")
        return 1
    c = client(uri)
    print(f"Prompt registry {uri}  namespace={ns}  serving alias=@{alias}\n")
    names = bundled_names()
    if args.only:
        unknown = sorted(set(args.only) - set(names))
        if unknown:
            print(f"Unknown prompt(s): {', '.join(unknown)}. Templates: {', '.join(names)}")
            return 2
        names = [n for n in names if n in args.only]
    for name in names:
        full = f"{ns}.{name}" if ns else name
        template = bundled_template(name)
        latest = c.load_prompt(f"prompts:/{full}@latest", allow_missing=True)
        try:
            served = c.load_prompt(f"prompts:/{full}@{alias}", allow_missing=True)
        except Exception:  # noqa: BLE001 - alias not set
            served = None
        if latest is None:
            if args.check:
                print(f"  {full:<34} MISSING (the app serves the bundled template)")
                continue
            pv = c.register_prompt(name=full, template=template, commit_message="Generic template from the repo",
                                   tags={"app": "copilot", "purpose": PURPOSE.get(name, name),
                                         "variables": ", ".join(variables_of(template))})
            c.set_prompt_alias(full, alias, pv.version)
            print(f"  {full:<34} registered v{pv.version}, @{alias} -> v{pv.version}")
            continue
        same = latest.template.strip() == template.strip()
        state = f"latest v{latest.version}, @{alias} -> " + (f"v{served.version}" if served else "(not set)")
        if same:
            # registered earlier without --promote: promoting now moves the alias to the matching version
            behind = served is not None and str(served.version) != str(latest.version) and args.promote
            if (served is None or behind) and not args.check:
                c.set_prompt_alias(full, alias, latest.version)
                state += f", set @{alias} -> v{latest.version}"
            print(f"  {full:<34} {state}; matches the repo")
            continue
        if not args.update or args.check:
            print(f"  {full:<34} {state}; differs from the repo (kept; --update adds the repo text as a new version)")
            continue
        pv = c.register_prompt(name=full, template=template, commit_message="Updated generic template from the repo",
                               tags={"app": "copilot", "purpose": PURPOSE.get(name, name),
                                     "variables": ", ".join(variables_of(template))})
        msg = f"added v{pv.version}"
        if args.promote or served is None:
            c.set_prompt_alias(full, alias, pv.version)
            msg += f", @{alias} -> v{pv.version}"
        else:
            msg += f" (@{alias} stays on v{served.version}; --promote to serve it)"
        print(f"  {full:<34} {msg}")
    if url := obs.prompt_url():
        print(f"\nEdit and version them in the MLflow UI: {url}")
    print(f"Publish an edit by moving the @{alias} alias to the new version (or run with PROMPT_ALIAS=latest).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Start every backend service with one command (Ctrl-C stops them all).

    MCP  tenant-data    :8101   governed SQL + KPIs over tenant data (RLS)
    MCP  knowledge      :8102   pgvector + full-text search over the knowledge documents
    MCP  user-docs      :8103   files the user attached to a chat: search, read, SQL over spreadsheets
    A2A  data_analyst   :9101   LangGraph agent using tenant-data
    A2A  knowledge      :9102   LangGraph agent using knowledge
    A2A  viz_designer   :9103   LangGraph agent that writes + validates Vega-Lite chart specs
    A2A  doc_analyst    :9104   LangGraph agent using user-docs (ad-hoc analysis of uploaded files)
    MCP  outputs        :8104   documents, decks, spreadsheets, infographics, images
    MCP  models         :8105   registered predictive models (forecasts, what-ifs) for the caller's persona
    A2A  report_builder :9105   LangGraph agent using outputs
    A2A  scenario       :9106   LangGraph agent using models
    MCP  diagnostics    :8106   KPI driver trees: governed diagnosis walks for why-questions
    A2A  diagnostic     :9107   LangGraph agent using diagnostics
    JOB  alerts         :8107   alert scheduler: checks due alert rules, sends notifications (port: /health only)
    HTTP model-host     :8201   the use-case pack's reference model host, if it has one (usecases/<name>/model_host;
                                stands in for externally hosted models; MODEL_HOST_PORT=0 skips it)
    API  chat           :8010   FastAPI: sessions, history, SSE turns (Copilot orchestrator)

  uv run python scripts/run_backend.py
Prereqs: docker compose up -d --wait (Postgres, Redis, MLflow, object store), tenant + app data loaded.
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import sys

from insights_copilot.config import BE_ROOT, settings

s = settings()
SERVICES = [  # (name, module, port, colour, working directory)
    ("mcp-tenant", "insights_copilot.mcp_servers.tenant_data", s.mcp_tenant_port, "36"),
    ("mcp-kb", "insights_copilot.mcp_servers.knowledge", s.mcp_knowledge_port, "35"),
    ("mcp-docs", "insights_copilot.mcp_servers.user_docs", s.mcp_docs_port, "96"),
    ("mcp-outputs", "insights_copilot.mcp_servers.outputs", s.mcp_outputs_port, "91"),
    ("mcp-models", "insights_copilot.mcp_servers.models", s.mcp_models_port, "94"),
    ("mcp-diag", "insights_copilot.mcp_servers.diagnostics", s.mcp_diagnostics_port, "96"),
    ("a2a-data", "insights_copilot.agents.data_analyst", s.a2a_data_port, "33"),
    ("a2a-kb", "insights_copilot.agents.knowledge_advisor", s.a2a_knowledge_port, "32"),
    ("a2a-viz", "insights_copilot.agents.viz_designer", s.a2a_viz_port, "95"),
    ("a2a-doc", "insights_copilot.agents.document_analyst", s.a2a_doc_port, "93"),
    ("a2a-report", "insights_copilot.agents.report_builder", s.a2a_report_port, "92"),
    ("a2a-scen", "insights_copilot.agents.scenario_analyst", s.a2a_scenario_port, "35"),
    ("a2a-diag", "insights_copilot.agents.diagnostic_analyst", s.a2a_diagnostic_port, "33"),
    ("alerts", "insights_copilot.alerts.worker", s.alerts_port, "31"),
    ("api", "insights_copilot.api.main", s.api_port, "34"),
]
SERVICES = [(*svc, BE_ROOT) for svc in SERVICES]
# Not part of the copilot: models are normally hosted elsewhere and registered by URL. A use-case pack may ship a
# reference host (a `model_host` package in the pack), run from the pack folder.
if s.model_host_port and (s.usecase_dir / "model_host" / "server.py").exists():
    SERVICES.insert(0, ("model-host", "model_host.server", s.model_host_port, "90", s.usecase_dir))


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


async def pump(name: str, colour: str, stream: asyncio.StreamReader) -> None:
    while line := await stream.readline():
        sys.stdout.write(f"\033[{colour}m{name:>10}\033[0m | {line.decode(errors='replace')}")
        sys.stdout.flush()


async def main() -> int:
    busy = [f"{n}:{p}" for n, _, p, _, _ in SERVICES if port_open(p)]
    if busy:
        print(f"Ports already in use: {', '.join(busy)}. Stop the other process first.")
        return 1
    procs = []
    for name, module, port, colour, cwd in SERVICES:
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", module, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, cwd=cwd,
                                                 env={**os.environ, "PYTHONUNBUFFERED": "1"})
        procs.append(p)
        asyncio.create_task(pump(name, colour, p.stdout))
        for _ in range(100):
            if port_open(port) or p.returncode is not None:
                break
            await asyncio.sleep(0.1)
        print(f"\033[{colour}m{name:>10}\033[0m | {'up' if port_open(port) else 'FAILED'} on :{port}")
    print(f"\nAPI ready at http://127.0.0.1:{s.api_port}/api/health  (UI: cd FE && npm run dev)\n")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    waiters = [asyncio.create_task(p.wait()) for p in procs]
    await asyncio.wait([asyncio.create_task(stop.wait()), *waiters], return_when=asyncio.FIRST_COMPLETED)
    for p in procs:
        if p.returncode is None:
            p.terminate()
    await asyncio.gather(*[p.wait() for p in procs], return_exceptions=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

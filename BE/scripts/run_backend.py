"""Start every backend service with one command (Ctrl-C stops them all).

    MCP  tenant-data    :8101   governed SQL + KPIs over tenant data (RLS)
    MCP  sop-knowledge  :8102   pgvector + full-text search over SOPs
    MCP  user-docs      :8103   files the user attached to a chat: search, read, SQL over spreadsheets
    A2A  data_analyst   :9101   LangGraph agent using tenant-data
    A2A  sop_advisor    :9102   LangGraph agent using sop-knowledge
    A2A  viz_designer   :9103   LangGraph agent that writes + validates Vega-Lite chart specs
    A2A  doc_analyst    :9104   LangGraph agent using user-docs (ad-hoc analysis of uploaded files)
    MCP  outputs        :8104   documents, decks, spreadsheets, infographics, images
    MCP  models         :8105   registered predictive models (forecasts, what-ifs) for the caller's persona
    A2A  report_builder :9105   LangGraph agent using outputs
    A2A  scenario       :9106   LangGraph agent using models
    MCP  diagnostics    :8106   KPI driver trees: governed diagnosis walks for why-questions
    A2A  diagnostic     :9107   LangGraph agent using diagnostics
    HTTP model-host     :8201   reference model host (stands in for externally hosted models; MODEL_HOST_PORT=0 skips it)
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

from retail_insights_copilot.config import BE_ROOT, settings

s = settings()
SERVICES = [  # (name, module, port, colour)
    ("mcp-tenant", "retail_insights_copilot.mcp_servers.tenant_data", s.mcp_tenant_port, "36"),
    ("mcp-sop", "retail_insights_copilot.mcp_servers.sop_knowledge", s.mcp_sop_port, "35"),
    ("mcp-docs", "retail_insights_copilot.mcp_servers.user_docs", s.mcp_docs_port, "96"),
    ("mcp-outputs", "retail_insights_copilot.mcp_servers.outputs", s.mcp_outputs_port, "91"),
    ("mcp-models", "retail_insights_copilot.mcp_servers.models", s.mcp_models_port, "94"),
    ("mcp-diag", "retail_insights_copilot.mcp_servers.diagnostics", s.mcp_diagnostics_port, "96"),
    ("a2a-data", "retail_insights_copilot.agents.data_analyst", s.a2a_data_port, "33"),
    ("a2a-sop", "retail_insights_copilot.agents.sop_advisor", s.a2a_sop_port, "32"),
    ("a2a-viz", "retail_insights_copilot.agents.viz_designer", s.a2a_viz_port, "95"),
    ("a2a-doc", "retail_insights_copilot.agents.document_analyst", s.a2a_doc_port, "93"),
    ("a2a-report", "retail_insights_copilot.agents.report_builder", s.a2a_report_port, "92"),
    ("a2a-scen", "retail_insights_copilot.agents.scenario_analyst", s.a2a_scenario_port, "35"),
    ("a2a-diag", "retail_insights_copilot.agents.diagnostic_analyst", s.a2a_diagnostic_port, "33"),
    ("api", "retail_insights_copilot.api.main", s.api_port, "34"),
]
if s.model_host_port:   # not part of the copilot: models are normally hosted elsewhere and registered by URL
    SERVICES.insert(0, ("model-host", "model_host.server", s.model_host_port, "90"))


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


async def pump(name: str, colour: str, stream: asyncio.StreamReader) -> None:
    while line := await stream.readline():
        sys.stdout.write(f"\033[{colour}m{name:>10}\033[0m | {line.decode(errors='replace')}")
        sys.stdout.flush()


async def main() -> int:
    busy = [f"{n}:{p}" for n, _, p, _ in SERVICES if port_open(p)]
    if busy:
        print(f"Ports already in use: {', '.join(busy)}. Stop the other process first.")
        return 1
    procs = []
    for name, module, port, colour in SERVICES:
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", module, stdout=asyncio.subprocess.PIPE,
                                                 stderr=asyncio.subprocess.STDOUT, cwd=BE_ROOT,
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

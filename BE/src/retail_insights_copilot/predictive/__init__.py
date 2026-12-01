"""Predictive models (forecasts and what-if scenarios) hosted outside the copilot.

    admin screen ─► /api/admin/models (router.py) ─► app.models registry (repository.py)
                                                       │  endpoint, protocol, input schema, personas, enabled
    Scenario Analyst ─► models MCP server ─► registry ─┘
                                          ─► contract.prepare_inputs (schema + the user's data scope)
                                          ─► clients.client_for(model).predict  (HTTP, per protocol)
                                          ─► table + summary + assumptions -> an [M#] source in the answer

The copilot never loads model artefacts: a model is an HTTP endpoint that speaks a registered protocol.
"""

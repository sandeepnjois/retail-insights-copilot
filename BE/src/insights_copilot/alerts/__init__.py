"""Alerts (roadmap theme 4): rules people set in their own words, checked on a schedule under their own access.

A request in chat (the orchestrator's set_alert / edit_alert / change_alert tools) or the form under the bell compiles
into a governed rule on a governed KPI (rules.py). The alert scheduler (worker.py, its own process) checks due rules
through the tenant-data `run_kpi` tool as the owner (sources.py), evaluates them (engine.py), records an event with the
driver tree's explanation, and delivers it in the app and through the Notifier port (notify.py: email, chat webhooks).
service.py ties these together; router.py is the HTTP API; repository.py is the app.alert_* tables.
"""

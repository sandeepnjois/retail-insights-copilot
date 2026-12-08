# Alerts

Alerts let people say what they want to watch ("tell me when <KPI> at <unit> goes above 3", "weekly, if any of my
units is RED on <KPI>") and be told when it happens, with the reason. They are the copilot's first proactive feature
(roadmap theme 4), and they follow the same rules as a chat turn: governed KPIs only, the owner's own access, and
deterministic numbers.

```mermaid
flowchart LR
    CHAT["Chat turn<br/>set_alert / edit_alert / change_alert"]
    FORM["Alerts panel<br/>(form under the bell)"]
    SVC["AlertService<br/>alerts/service.py"]
    DB[("app.alert_rules<br/>alert_events<br/>alert_deliveries<br/>alert_audit")]
    SCHED["Alert scheduler :8107<br/>alerts/worker.py"]
    TD["tenant_data<br/>run_kpi (scope_ids)"]
    DG["diagnostics<br/>diagnose"]
    NOTIF["Notifier port<br/>email, chat webhooks"]
    BELL["Bell + notifications<br/>(in the app)"]

    CHAT & FORM --> SVC --> DB
    SCHED -- "due rules (SKIP LOCKED)" --> SVC
    SVC -- "as the owner" --> TD & DG
    SVC --> NOTIF
    DB --> BELL
```

## From words to a rule

The orchestrator has three tools of its own (no agent): `set_alert`, `edit_alert` and `change_alert`. Their arguments
are `AlertSpec` / `AlertEdit` (`alerts/rules.py`), the same model the form uses. `compile_rule` turns a request into
a governed rule:

- **KPI**: a governed KPI from `app.kpi_definitions` that the person has (never free-form SQL).
- **Scope**: `scope_ids`, units within the owner's data access; empty means all of them. Access is resolved again on
  every check, so a rule never sees more than its owner can today.
- **Condition**: `above` / `below` a value in the KPI's unit, a `status` (RED, AMBER), or `rises` / `falls` against
  the previous window (percent or absolute).
- **Window**: the latest N complete periods of the pack's time grain (`binding.period`).
- **Cadence and channels**: daily, weekly or monthly, at `ALERTS_RUN_HOUR` in the owner's time zone; in the app,
  email and a chat webhook.

The model sees the person's KPIs and current alerts through the `orchestrator_alerts` prompt (`{{alert_kpis}}`,
`{{alert_list}}`). Channel edits are additive (`add_channels` / `remove_channels`), and a channel that isn't set up is
dropped with a note, so an edit never loses a channel by accident. A turn that sets an alert is never answer-cached.

## Checking

The scheduler is its own process (`alerts/worker.py`, started by `run_backend.py`; its port serves only `/health`). It
runs behind a `Scheduler` port (`IntervalScheduler` by default) and claims due rules and deliveries with
`FOR UPDATE SKIP LOCKED`, so several instances can run side by side. Each tick writes a Redis heartbeat
(`alerts:scheduler`) that the admin screen shows.

A check calls the tenant-data `run_kpi` tool as the owner (`KpiSource` in `alerts/sources.py`), with `scope_ids` to
narrow the result to the rule's units, then `engine.evaluate` decides which units meet the rule. `engine.py` is pure
functions over `run_kpi` results, so it is tested without services.

An event is recorded once per rule version, period window and set of breaching units: the same breach never fires
twice, and editing what a rule watches starts a new version. Each event carries the KPI's driver-tree walk over the
window (the diagnostics `diagnose` tool, deterministic, no LLM) as its "why". "Why did this happen?" opens a chat with
a why-question, linked back to the event.

## Delivery

Deliveries go through the `Notifier` port (`alerts/notify.py`): `EmailNotifier` (any SMTP server, `SMTP_*`) and
`WebhookNotifier` (https hosts on the `ALERT_WEBHOOK_HOSTS` allow list; Teams gets an Adaptive Card, others a text
message). Quiet hours, the webhook URL (returned masked) and email on/off are on the ACCOUNT row of
`app.user_preferences`, so they follow the person into every workspace. Failed deliveries are retried and logged.
A new channel (mobile push, a Teams or Slack app) is a new `Notifier`.

## Admin

The admin Alerts tab (`/api/admin/alerts*`) lists every alert with its owner, results, deliveries and change log. An
admin can pause, resume, delete, check an alert as its owner, and run the due checks now.

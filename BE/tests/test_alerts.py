"""Alerts: compiling a request into a governed rule, the check window and schedule, evaluating KPI results, the
notification text and delivery safety. Runs without services.

The fixtures are deliberately not from the reference pack (clinics in regions, counted in months; see
fixtures/clinics): alerts must work for any use case."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from insights_copilot.alerts.engine import (
    OVERALL,
    Breach,
    breach_key,
    change_of,
    evaluate,
    severity,
    summary,
)
from insights_copilot.alerts.notify import (
    Notification,
    email_html,
    is_teams,
    slack_payload,
    target_label,
    teams_payload,
    webhook_allowed,
)
from insights_copilot.alerts.router import explain_question
from insights_copilot.alerts.rules import (
    AlertEdit,
    AlertSpec,
    RuleError,
    Terms,
    compile_rule,
    describe,
    fmt_value,
    latest_period,
    next_run,
    period_key,
    period_text,
    quiet_until,
    windows,
)
from insights_copilot.prompts.registry import bundled_template, variables_of
from insights_copilot.usecase import load

PACK = load(Path(__file__).parent / "fixtures" / "clinics")
P = PACK.period                                    # months 1-6 loaded, 30-day periods from 2025-01-01
T = Terms(unit="clinic", units="clinics", group="region", period="month", periods="months", currency="€")
KPI = {"kpi_id": "k1", "kpi_code": "CL_02", "kpi_name": "Wait time", "unit": "count", "direction": "lower_is_better"}
PCT = {"kpi_id": "k2", "kpi_code": "CL_01", "kpi_name": "Visits vs target", "unit": "percent",
       "direction": "higher_is_better"}
MINE = ["C1", "C2", "C3"]
NAMES = {"C1": "Northside", "C2": "Riverbank", "C3": "Hilltop"}


def rule_of(**kw) -> dict:
    spec = AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "above", "threshold": 30, **kw})
    return {**compile_rule(spec, KPI, MINE, T, None, NAMES), "rule_id": "r1", "user_id": "u1", "version": 1}


# -- compiling ----------------------------------------------------------------------------------------------------
def test_compile_a_threshold_rule():
    r = rule_of(scope_ids=["c2"], name="")
    assert r["condition"] == "above" and r["threshold"] == 30.0 and r["statuses"] == []
    assert r["channels"] == ["in_app"] and r["cadence"] == "weekly" and r["window_periods"] == 1
    assert r["scope_ids"] == ["C2"] and r["name"] == "Wait time above 30 at C2 Riverbank"


def test_kpi_code_and_statuses_are_normalised():
    spec = AlertSpec.model_validate({"kpi_code": " cl_01 ", "condition": "status", "statuses": ["red", "amber"]})
    r = compile_rule(spec, PCT, MINE, T)
    assert spec.kpi_code == "CL_01" and r["statuses"] == ["RED", "AMBER"] and r["threshold"] is None


@pytest.mark.parametrize("kw, msg", [
    ({"condition": "above", "threshold": None}, "needs a threshold"),
    ({"condition": "falls", "threshold": -5}, "more than 0"),
    ({"condition": "status", "threshold": None, "statuses": []}, "needs the statuses"),
    ({"scope_ids": ["C9"]}, "not among your clinics"),
])
def test_compile_refuses_incomplete_or_outside_rules(kw, msg):
    with pytest.raises(RuleError, match=msg):
        rule_of(**kw)


def test_unknown_kpi_and_no_access_are_refused():
    spec = AlertSpec.model_validate({"kpi_code": "XX_99", "condition": "above", "threshold": 1})
    with pytest.raises(RuleError, match="no KPI 'XX_99'"):
        compile_rule(spec, None, MINE, T)
    with pytest.raises(RuleError, match="no clinics in your data access"):
        compile_rule(AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "above", "threshold": 1}), KPI, [], T)


def test_all_units_named_means_the_whole_scope_and_in_app_is_always_on():
    r = rule_of(scope_ids=["C3", "C1", "C2"], channels=["email"])
    assert r["scope_ids"] == []                       # follows the owner's access as it changes
    assert r["channels"] == ["in_app", "email"]
    assert rule_of(channels=[])["channels"] == ["in_app"]
    assert compile_rule(AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "above", "threshold": 1}),
                        KPI, MINE, T, ["in_app", "chat"])["channels"] == ["in_app", "chat"]   # the person's defaults


def test_one_unit_is_never_a_rollup():
    assert rule_of(scope_ids=["C1"], combine="overall")["combine"] == "each"
    assert rule_of(scope_ids=["C1", "C2"], combine="overall")["combine"] == "overall"


def test_spec_validation():
    with pytest.raises(ValidationError):
        AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "sideways", "threshold": 1})
    with pytest.raises(ValidationError):
        AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "above", "threshold": 1, "window_periods": 0})
    with pytest.raises(ValidationError):
        AlertSpec.model_validate({"kpi_code": "CL_02", "condition": "above", "threshold": 1, "channels": ["sms"]})


# -- words --------------------------------------------------------------------------------------------------------
def test_describe_uses_the_packs_words():
    r = rule_of(scope_ids=[], cadence="monthly", channels=["email"], window_periods=3)
    text = describe(r, KPI, T, NAMES)
    assert text == ("When Wait time is above 30 at any of your clinics in the latest 3 months; checked every month, "
                    "delivered in the app, by email.")
    s = describe(rule_of(condition="falls", threshold=10, scope_ids=["C1", "C2"], combine="overall"), KPI, T, NAMES)
    assert "falls by 10% or more vs the previous month across C1 Northside, C2 Riverbank combined" in s
    a = describe(rule_of(condition="rises", threshold=2, change_basis="absolute", kpi_code="CL_01"), PCT, T)
    assert "rises by 2 pts or more" in a


def test_values_by_kpi_unit():
    assert fmt_value("percent", 3.456, T) == "3.5%"
    assert fmt_value("usd", -1234.5, T) == "-€1,234.50"
    assert fmt_value("count", 12345.4, T) == "12,345"
    assert fmt_value("ratio", 1.23456, T) == "1.23"
    assert fmt_value("bps", 12, T) == "12 bps" and fmt_value("percent", None, T) == "n/a"


# -- the window and the schedule ----------------------------------------------------------------------------------
def test_latest_period_is_complete_and_within_the_data():
    assert latest_period(P, date(2025, 3, 5)) == 2          # month 2 ended on 2025-03-01; month 3 is still running
    assert latest_period(P, date(2030, 1, 1)) == 6          # past the data: the last loaded month
    assert latest_period(P, date(2024, 1, 1)) == 1


def test_windows_and_keys():
    assert windows(P, 1, 6) == ((6, 6), (5, 5))
    assert windows(P, 3, 6) == ((4, 6), (1, 3))
    assert windows(P, 4, 6) == ((3, 6), None)               # nothing before month 1 to compare with
    assert period_key(6, 6) == "6" and period_key(4, 6) == "4-6"
    assert period_text(6, 6, T) == "month 6" and period_text(4, 6, T) == "months 4-6"


def test_next_run_in_the_owners_timezone():
    now = datetime(2026, 3, 4, 20, 0, tzinfo=UTC)          # a Wednesday; 12:00 in Los Angeles
    la = "America/Los_Angeles"
    assert next_run("daily", la, now, 7) == datetime(2026, 3, 5, 15, 0, tzinfo=UTC)
    assert next_run("weekly", la, now, 7, 0) == datetime(2026, 3, 9, 14, 0, tzinfo=UTC)   # Monday 07:00 PDT
    assert next_run("monthly", "Europe/Berlin", now, 7) == datetime(2026, 4, 1, 5, 0, tzinfo=UTC)
    early = datetime(2026, 3, 4, 5, 0, tzinfo=UTC)          # 06:00 in Berlin: today's 07:00 is still ahead
    assert next_run("daily", "Europe/Berlin", early, 7) == datetime(2026, 3, 4, 6, 0, tzinfo=UTC)
    assert next_run("daily", "Not/AZone", now, 7) == datetime(2026, 3, 5, 7, 0, tzinfo=UTC)   # unknown: UTC


def test_quiet_hours_hold_until_they_end():
    tz = "Europe/London"
    night = datetime(2026, 1, 10, 23, 30, tzinfo=UTC)
    assert quiet_until(night, tz, 22, 7) == datetime(2026, 1, 11, 7, 0, tzinfo=UTC)       # wraps midnight
    assert quiet_until(datetime(2026, 1, 11, 3, 0, tzinfo=UTC), tz, 22, 7) == datetime(2026, 1, 11, 7, 0, tzinfo=UTC)
    assert quiet_until(datetime(2026, 1, 11, 12, 0, tzinfo=UTC), tz, 22, 7) is None
    assert quiet_until(datetime(2026, 1, 11, 13, 0, tzinfo=UTC), tz, 12, 14) == datetime(2026, 1, 11, 14, 0, tzinfo=UTC)
    assert quiet_until(night, tz, None, 7) is None and quiet_until(night, tz, 5, 5) is None


# -- evaluating ---------------------------------------------------------------------------------------------------
def kpi_result(values: dict[str, float | None], statuses: dict[str, str] | None = None, rollup=None) -> dict:
    return {"by_scope": [{"clinic_id": k, "value": v, "status": (statuses or {}).get(k)} for k, v in values.items()],
            "rollup": rollup or {}}


def test_each_unit_on_its_own():
    r = rule_of()
    chk = evaluate(r, kpi_result({"C1": 25, "C2": 41.5, "C3": 30}), None, MINE, NAMES, "clinic_id")
    assert [b.scope_id for b in chk.breaches] == ["C2"]          # 30 is not above 30
    assert len(chk.values) == 3 and not chk.no_data
    narrow = evaluate(r, kpi_result({"C1": 99, "C2": 41.5}), None, ["C1"], NAMES, "clinic_id")
    assert [b.scope_id for b in narrow.breaches] == ["C1"]       # only the rule's units
    assert evaluate(r, kpi_result({}), None, MINE, NAMES, "clinic_id").no_data


def test_status_rules_read_the_governed_status():
    r = rule_of(condition="status", statuses=["RED"], threshold=None)
    chk = evaluate(r, kpi_result({"C1": 1, "C2": 2}, {"C1": "RED", "C2": "AMBER"}), None, MINE, NAMES, "clinic_id")
    assert [b.scope_id for b in chk.breaches] == ["C1"]


def test_rollup_when_combined():
    r = rule_of(condition="below", threshold=90, kpi_code="CL_01", scope_ids=["C1", "C2"], combine="overall")
    chk = evaluate(r, kpi_result({"C1": 80, "C2": 120}, rollup={"value": 89.5, "status": "AMBER"}), None,
                   ["C1", "C2"], NAMES, "clinic_id")
    assert [(b.scope_id, b.value) for b in chk.breaches] == [(OVERALL, 89.5)]
    assert breach_key(chk.breaches) == "*"


def test_rises_and_falls_compare_with_the_previous_window():
    assert change_of(90, 100, "percent") == pytest.approx(-10) and change_of(90, 100, "absolute") == -10
    assert change_of(5, 0, "percent") is None and change_of(None, 1, "percent") is None
    falls = rule_of(condition="falls", threshold=10)
    chk = evaluate(falls, kpi_result({"C1": 90, "C2": 95, "C3": 50}), kpi_result({"C1": 100, "C2": 100}),
                   MINE, NAMES, "clinic_id")
    assert [b.scope_id for b in chk.breaches] == ["C1"]          # C3 has no earlier value
    rises = rule_of(condition="rises", threshold=2, change_basis="absolute")
    chk = evaluate(rises, kpi_result({"C1": 32.5, "C2": 31}), kpi_result({"C1": 30, "C2": 30}), MINE, NAMES, "clinic_id")
    assert [(b.scope_id, b.change) for b in chk.breaches] == [("C1", 2.5)]


def test_messages_and_severity():
    r = rule_of(name="Long waits")
    chk = evaluate(r, kpi_result({"C1": 45, "C2": 31}), None, MINE, NAMES, "clinic_id")
    title, msg, lines = summary(r, KPI, chk, 6, 6, T, NAMES)
    assert title == "Long waits"
    assert msg == "Wait time met your alert at 2 clinics in month 6 (above 30 at any of your clinics)."
    assert lines == ["C1 Northside: 45", "C2 Riverbank: 31"]
    one = evaluate(r, kpi_result({"C2": 41}), None, MINE, NAMES, "clinic_id")
    assert summary(r, KPI, one, 6, 6, T, NAMES)[1] == "Wait time was 41 at C2 Riverbank in month 6, above 30."
    assert max(chk.breaches, key=lambda b: severity(r, b, "")).scope_id == "C1"
    st = rule_of(condition="status", statuses=["RED"], threshold=None)
    assert severity(st, Breach("C1", "", 1, "RED"), "") > severity(st, Breach("C2", "", 1, "AMBER"), "")


def test_the_why_question_names_the_kpi_unit_and_window():
    ev = {"detail": {"kpi": KPI, "condition": "above", "period": {"text": "month 6"}},
          "breaches": [{"scope_id": "C2", "name": "Riverbank", "value": 41.0}], "diagnosis": None}
    assert explain_question(ev, T) == "Why was Wait time 41 at C2 Riverbank in month 6?"
    ev["detail"]["condition"] = "falls"
    ev["breaches"] = [{"scope_id": "*", "name": "overall", "value": 90.0, "previous": 100.0}]
    assert explain_question(ev, T) == "Why did Wait time fall across my clinics in month 6, from 100 to 90?"


# -- delivering ---------------------------------------------------------------------------------------------------
HOSTS = ["hooks.slack.com", "*.webhook.office.com", "chat.googleapis.com"]


@pytest.mark.parametrize("url, ok", [
    ("https://hooks.slack.com/services/T0/B0/xyz", True),
    ("https://contoso.webhook.office.com/webhookb2/abc", True),
    ("https://chat.googleapis.com/v1/spaces/x/messages?key=k", True),
    ("http://hooks.slack.com/services/T0/B0/xyz", False),             # https only
    ("https://hooks.slack.com:8443/services/x", False),               # no custom ports
    ("https://user:pw@hooks.slack.com/services/x", False),            # no credentials
    ("https://hooks.slack.com.evil.example/services/x", False),
    ("https://127.0.0.1/hook", False),                                 # no internal hosts
    ("https://webhook.office.com.attacker.io/x", False),
    ("not a url", False),
])
def test_only_allowed_https_webhooks_are_called(url, ok):
    assert webhook_allowed(url, HOSTS) is ok


def test_channel_payloads():
    n = Notification(title="Long waits", message="Wait time was 41 at C2 in month 6, above 30.",
                     lines=["C1: 45", "C2: 41"], why="Staffing fell by 20% <b>", link="https://app.example/#/alerts/e1",
                     rule="When ...", app_name="Care Insights")
    s = slack_payload(n)["text"]
    assert s.startswith("*Long waits*") and "• C2: 41" in s and "<https://app.example/#/alerts/e1|" in s
    card = teams_payload(n)["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard" and card["actions"][0]["url"] == n.link
    html = email_html(n)
    assert "&lt;b&gt;" in html and "<b>" not in html.replace("<b>", "", 0).split("Why:")[1][:40]
    assert "Open in Care Insights: https://app.example/#/alerts/e1" in n.text()
    assert is_teams("https://x.webhook.office.com/a") and not is_teams("https://hooks.slack.com/a")
    assert target_label("chat", "https://hooks.slack.com/services/secret") == "hooks.slack.com"
    assert target_label("email", "a@b.example") == "a@b.example"


def test_the_alerts_prompt_is_generic_and_complete():
    tpl = bundled_template("orchestrator_alerts")
    assert {"alert_kpis", "alert_list", "scope_unit", "period_name"} <= set(variables_of(tpl))


def test_an_edit_changes_only_what_it_names():
    e = AlertEdit.model_validate({"alert_id": "ab12cd34", "cadence": "daily", "add_channels": ["chat"]})
    assert e.patch(["in_app", "email"]) == {"cadence": "daily", "channels": ["in_app", "email", "chat"]}
    e = AlertEdit.model_validate({"alert_id": "ab12cd34", "remove_channels": ["email"], "statuses": ["amber"]})
    assert e.patch(["in_app", "email"]) == {"statuses": ["AMBER"], "channels": ["in_app"]}
    assert AlertEdit.model_validate({"alert_id": "ab12cd34"}).patch(["in_app"]) == {}

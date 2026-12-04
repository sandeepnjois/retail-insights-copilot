"""What a specialist agent receives when the orchestrator delegates: the request plus the user's own words."""

from retail_insights_copilot.copilot.orchestrator import with_user_message


def test_user_message_travels_with_the_request():
    sent = with_user_message("Count the distinct items in category X for the user's scope.",
                             "How many items do we carry in category X?")
    assert sent.startswith("Count the distinct items")
    assert '"How many items do we carry in category X?"' in sent


def test_no_duplicate_when_the_request_already_quotes_the_message():
    req = "Answer: what is the target for KPI A? (scope: unit 1)"
    assert with_user_message(req, "what is the target for KPI A?") == req


def test_empty_message_leaves_the_request_unchanged():
    assert with_user_message("Weekly totals for period P.", "") == "Weekly totals for period P."


def test_kpis_named_from_catalog_names_only():
    from retail_insights_copilot.kpis import kpis_named
    cat = [{"code": "K_01", "name": "Widget Yield (vs Plan)"}, {"code": "K_02", "name": "Mean Time to Repair (MTTR)"},
           {"code": "K_03", "name": "Widget Yield Loss % of Output"}]
    assert [k["code"] for k in kpis_named("What was the widget yield in week 3?", cat)] == ["K_01"]
    assert [k["code"] for k in kpis_named("is our MTTR on target", cat)] == ["K_02"]
    assert [k["code"] for k in kpis_named("widget yield loss % of output last month", cat)][0] == "K_03"
    assert kpis_named("how many widgets do we stock?", cat) == []


def test_column_units_from_suffix_convention():
    from retail_insights_copilot.mcp_servers.common import column_units
    u = column_units(["value", "variance_bps", "share_pct", "cost_usd", "unit_id"])
    assert set(u) == {"variance_bps", "share_pct", "cost_usd"} and "basis points" in u["variance_bps"]

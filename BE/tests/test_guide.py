"""The role guide (api/guide.py): its configuration in the use-case profile stays consistent with the code."""

from __future__ import annotations

from retail_insights_copilot.api.guide import CAPABILITIES, _examples, _usecase_entry
from retail_insights_copilot.prompts.usecase import usecase


def test_guide_examples_name_known_capabilities():
    personas = (usecase().raw.get("guide") or {}).get("personas") or {}
    for persona, cfg in personas.items():
        unknown = set((cfg.get("examples") or {})) - set(CAPABILITIES)
        assert not unknown, f"{persona}: examples for unknown capabilities {sorted(unknown)} (agent keys: {CAPABILITIES})"
        for key, questions in (cfg.get("examples") or {}).items():
            assert isinstance(questions, list) and all(isinstance(q, str) and q.strip() for q in questions), (persona, key)


def test_examples_fall_back_to_the_agent_card():
    card = {"skills": [{"examples": ["From the card?"]}]}
    assert _examples("a-persona-with-no-guide", "data_analyst", card) == ["From the card?"]


def test_usecase_entry_has_what_the_picker_shows():
    e = _usecase_entry("Org from the database")
    assert e["key"] and e["label"] and e["name"] and e["active"] is True


def _profile(raw: dict):
    from pathlib import Path

    from retail_insights_copilot.prompts.usecase import UseCase
    return UseCase(raw=raw, path=Path("clinic-operations.yaml"))


def test_about_page_comes_from_the_profile_only():
    from retail_insights_copilot.api.guide import about_content

    uc = _profile({
        "usecase": {"key": "clinic-ops", "label": "Clinic operations"},
        "context": {"assistant_name": "Clinic Copilot", "domain_description": "clinic operations",
                    "knowledge_name": "care protocols"},
        "home": {"headline": "Ask about your clinics", "summary": "A copilot\n  for clinic leads.",
                 "benefits": [{"title": "Faster answers", "text": "No report queue."}, {"text": "untitled, skipped"}]},
        "agents": {"data_analyst": {"card": {"name": "Data Analyst", "description": "Answers\n questions.",
                                             "skills": [{"examples": ["How many visits last week?"]}]}},
                   "not_a_capability": {"card": {"name": "Hidden"}}},
    })
    a = about_content(uc, "Northside Health", [{"name": "Clinic Lead", "description": "Runs  one clinic."}])
    assert a["usecase"]["name"] == "Clinic Copilot" and a["usecase"]["organization"] == "Northside Health"
    assert a["headline"] == "Ask about your clinics" and a["summary"] == "A copilot for clinic leads."
    assert a["benefits"] == [{"title": "Faster answers", "text": "No report queue."}]
    assert a["capabilities"] == [{"key": "data_analyst", "name": "Data Analyst", "description": "Answers questions.",
                                  "example": "How many visits last week?"}]
    assert a["roles"] == [{"name": "Clinic Lead", "description": "Runs one clinic."}]
    assert a["knowledge_name"] == "care protocols"


def test_about_page_without_a_home_section_still_works():
    from retail_insights_copilot.api.guide import about_content

    a = about_content(_profile({"context": {"assistant_name": "X"}}), None, [])
    assert a["headline"] == "" and a["benefits"] == [] and a["capabilities"] == [] and a["roles"] == []


def test_shipped_profile_home_section_is_well_formed():
    home = usecase().raw.get("home") or {}
    for b in home.get("benefits") or []:
        assert isinstance(b, dict) and str(b.get("title") or "").strip(), b


def test_about_capability_line_prefers_the_home_blurb():
    from retail_insights_copilot.api.guide import about_content

    card = {"name": "Data Analyst", "description": "First sentence here. Internal detail for the orchestrator."}
    plain = about_content(_profile({"agents": {"data_analyst": {"card": card}}}), None, [])
    assert plain["capabilities"][0]["description"] == "First sentence here."
    own = about_content(_profile({"agents": {"data_analyst": {"card": card}},
                                  "home": {"capabilities": {"data_analyst": "Visit counts by week."}}}), None, [])
    assert own["capabilities"][0]["description"] == "Visit counts by week."

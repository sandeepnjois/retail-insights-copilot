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

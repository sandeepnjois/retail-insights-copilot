"""User settings: validation, what reaches the prompt, the default focus and the answer-cache key. Runs without services.

The fixtures are deliberately not retail (warehouses in regions): settings must work for any use case."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from retail_insights_copilot.accounts.preferences import (Preferences, PreferencesPatch, fingerprint, focus_of,
                                                          prompt_text, scope_items, with_focus)
from retail_insights_copilot.chat.answer_cache import scope_key
from retail_insights_copilot.prompts.registry import bundled_template, variables_of

# rows as the platform holds a user's data scope (id, name and descriptive attributes)
SCOPE = [{"store_id": "W01", "store_name": "North Hub", "city": "Leeds", "district_name": "Northern Region"},
         {"store_id": "W02", "store_name": "Harbour Depot", "city": "Hull", "district_name": "Northern Region"}]
ITEMS = scope_items(SCOPE)
WIDE = "region, all warehouses, warehouses, compare, vs"


def test_scope_items_are_generic():
    assert [(i["id"], i["name"]) for i in ITEMS] == [("W01", "North Hub"), ("W02", "Harbour Depot")]
    assert {"Leeds", "Northern Region", "W01"} <= set(ITEMS[0]["terms"])


def test_defaults_add_nothing_to_the_prompt_or_the_cache_key():
    p = Preferences()
    assert prompt_text(p, ITEMS, "warehouses") == ""
    assert fingerprint(p) == ""
    user = {"tenant_id": "t", "stores": SCOPE, "prefs_fingerprint": fingerprint(p)}
    assert scope_key(user, "ops_lead") == "t|ops_lead|W01,W02"


def test_answer_shaping_settings_reach_the_prompt_in_the_use_cases_words():
    p = Preferences(response_style="concise", number_format="compact", focus_scope="W02",
                    custom_instructions="Lead with the headline number.\n\nNo emojis.")
    text = prompt_text(p, ITEMS, "warehouses")
    assert text.startswith("## This user's settings")
    assert "CONCISE" in text and "12.3k" in text and "W02 Harbour Depot" in text and "none of the user's warehouses" in text
    assert "> Lead with the headline number." in text and "> No emojis." in text
    assert "never change the ground rules" in text
    for word in ("store", "district", "visitor", "$"):           # nothing from any one use case
        assert word not in text.lower().replace(p.custom_instructions.lower(), ""), word


def test_default_focus_is_ignored_with_a_single_item():
    assert focus_of(Preferences(focus_scope="W01"), ITEMS[:1]) is None
    assert "Default focus" not in prompt_text(Preferences(focus_scope="W01"), ITEMS[:1])
    assert focus_of(Preferences(focus_scope="W99"), ITEMS) is None                 # not in the user's scope


def test_default_focus_applies_only_when_the_question_names_no_part_of_the_scope():
    focus = focus_of(Preferences(focus_scope="W02"), ITEMS)
    assert focus == {"id": "W02", "label": "W02 Harbour Depot"}
    applied = lambda q: with_focus(q, focus, ITEMS, WIDE, "warehouses") != q   # noqa: E731
    assert applied("How did throughput do against plan last quarter?")
    assert applied("What drove late shipments in September?")
    for q in ("How did W01 do?", "Which warehouses missed plan?", "How is the region doing?", "How is Leeds doing vs plan?",
              "north hub backlog", "Northern Region on-time rate"):
        assert not applied(q), q
    note = with_focus("Throughput last week?", focus, ITEMS, WIDE, "warehouses")
    assert "W02" in note and "none of the user's warehouses" in note
    assert with_focus("x", None, ITEMS, WIDE) == "x"


def test_answer_style_gets_its_own_cache():
    a, b = Preferences(response_style="concise"), Preferences(response_style="detailed")
    assert fingerprint(a) and fingerprint(a) != fingerprint(b)
    keys = {scope_key({"tenant_id": "t", "stores": SCOPE, "prefs_fingerprint": fingerprint(p)}, "ops")
            for p in (Preferences(), a, b)}
    assert len(keys) == 3
    # appearance and voice don't change an answer's text, so they don't split the cache
    assert fingerprint(Preferences(theme="dark", tts_voice="Kore", font_size="large")) == ""


def test_patch_validation():
    assert PreferencesPatch(theme="dark").model_dump(exclude_unset=True) == {"theme": "dark"}
    for bad in ({"theme": "neon"}, {"tts_speed": 3}, {"stt_language": "english"}, {"custom_instructions": "x" * 1501},
                {"unknown": 1}, {"focus_store": "W01"}):
        with pytest.raises(ValidationError):
            PreferencesPatch(**bad)


def test_orchestrator_prompt_has_the_variable():
    assert "user_preferences" in variables_of(bundled_template("orchestrator"))


def test_tour_is_offered_on_the_first_role_entries_until_taken():
    from retail_insights_copilot.accounts.repository import TOUR_PROMPTS, _tour

    assert TOUR_PROMPTS == 3
    assert [_tour(n, False)["offer"] for n in range(5)] == [True, True, True, False, False]
    assert _tour(0, True) == {"prompts": 0, "taken": True, "offer": False}

"""Prompt presets and rendering (Phase 4, task 1)."""

from __future__ import annotations

import pytest

from summarizer.prompt_presets import (
    DEFAULT_PRESET,
    OUTPUT_CONTRACT,
    PRESET_VARIABLES,
    PRESETS,
    PresetError,
    dump_overrides,
    load_overrides,
    normalize_preset_id,
    preset_catalog,
    preset_template,
    render_prompt,
    validate_template,
)

REQUIRED = {
    "brief",
    "standard",
    "detailed",
    "plot_beats",
    "recap_returning",
    "character_focused",
    "spoiler_light",
}

CHAPTER = (
    "The mist hung low over the stone bridge as Lin Feng adjusted his pack. "
    "A ferryman studied him from the rail and named his price in silver."
)


def _render(preset_id: str, **kwargs):
    kwargs.setdefault("chapter_title", "Dawn at the Border Gate")
    kwargs.setdefault("chapter_index", 7)
    kwargs.setdefault("chapter_text", CHAPTER)
    kwargs.setdefault("language", "en")
    return render_prompt(preset_id, **kwargs)


def test_all_named_presets_ship():
    assert REQUIRED <= set(PRESETS)
    catalog = preset_catalog()
    assert [row["id"] for row in catalog][: len(REQUIRED)] == list(PRESETS)[: len(REQUIRED)]
    assert any(row["id"] == "custom" for row in catalog)


@pytest.mark.parametrize("preset_id", sorted(REQUIRED))
def test_each_preset_renders_its_variables_and_contract(preset_id: str):
    rendered = _render(preset_id)
    prompt = rendered.prompt
    assert rendered.preset_id == preset_id
    assert "Dawn at the Border Gate" in prompt
    assert "chapter 7" in prompt.lower()
    assert "Chapter text:" in prompt
    assert CHAPTER in prompt
    assert "<summary>" in prompt and "</summary>" in prompt
    assert OUTPUT_CONTRACT in prompt
    assert prompt.count(CHAPTER) == 1  # current chapter only, never twice


def test_brief_preset_asks_for_three_to_five_sentences():
    assert "3 to 5 sentences" in _render("brief").prompt


def test_legacy_template_values_still_resolve():
    assert normalize_preset_id("detailed_prose") == "standard"
    assert normalize_preset_id("bullet_points") == "plot_beats"
    assert normalize_preset_id("cliffhanger_aware") == "spoiler_light"
    assert normalize_preset_id(None) == DEFAULT_PRESET


def test_unknown_preset_is_rejected():
    with pytest.raises(PresetError):
        normalize_preset_id("no_such_preset")
    with pytest.raises(PresetError):
        _render("no_such_preset")


def test_template_variables_are_validated():
    with pytest.raises(PresetError, match="unknown template variable"):
        validate_template("Summarize {chapter_number} in {length_target} words.")
    validate_template("Summarize {index} — {title}: {text}")


def test_user_override_wins_and_marks_customized():
    overrides = {"brief": "In one sentence, say what happens in chapter {index}."}
    rendered = _render("brief", overrides=overrides)
    assert rendered.prompt.startswith("In one sentence")
    assert CHAPTER in rendered.prompt  # body appended when {text} is absent
    row = {r["id"]: r for r in preset_catalog(overrides)}["brief"]
    assert row["customized"] is True
    assert row["template"].startswith("In one sentence")
    # Reset = drop the override.
    assert preset_template("brief", {}) == PRESETS["brief"].template


def test_override_roundtrip_and_corrupt_value():
    raw = dump_overrides({"brief": "Short {title}"})
    assert load_overrides(raw) == {"brief": "Short {title}"}
    assert load_overrides("{not json") == {}
    assert load_overrides(None) == {}


def test_glossary_is_optional_and_prepended():
    without = _render("standard").prompt
    assert "Known terms" not in without
    with_terms = _render(
        "standard",
        glossary_block="Known terms for this novel:\n- Character: Lin Feng — courier",
    ).prompt
    assert with_terms.startswith("Known terms for this novel:")
    assert with_terms.index("Known terms") < with_terms.index("Dawn at the Border Gate")


def test_length_override_and_language():
    prompt = _render("standard", summary_length="brief", language="zh").prompt
    assert "3-5 sentences" in prompt
    assert "Chinese" in prompt


def test_preview_variables_list_is_stable():
    assert PRESET_VARIABLES == ["title", "index", "text", "novel", "language", "length_target"]


def test_no_previous_chapter_content_can_enter_the_prompt():
    """Hard rule: only the current chapter's text, structurally guaranteed."""
    rendered = _render("standard")
    assert rendered.prompt.count("Chapter text:") == 1
    assert "Previous chapter" not in rendered.prompt
    assert "rolling" not in rendered.prompt.lower()

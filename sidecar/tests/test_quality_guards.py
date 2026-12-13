"""Cost-free quality guards and corrective retry prompts (Phase 4, task 6)."""

from __future__ import annotations

import pytest

from summarizer.output_parser import parse_summary
from summarizer.quality import (
    CONTINUE_STUB,
    INSTRUCTION_SUMMARY,
    LANGUAGE_MISMATCH,
    SUMMARY_TOO_SHORT,
    WRONG_CHAPTER,
    assess_summary,
    build_corrective_prompt,
)

CHAPTER = (
    "The mist hung low over the stone bridge as Lin Feng adjusted his pack and "
    "checked the iron seal at his belt. Every merchant wagon along the road "
    "carried lanterns. The gatekeeper lifted the bar and the caravan rolled "
    "forward into the valley toward the archive tower."
) * 4

GOOD = (
    "Lin Feng crosses the border gate at dawn with the caravan, carrying an "
    "iron seal that marks him as a courier. The gatekeeper lets the wagons "
    "through and the party heads into the valley toward the archive tower "
    "where the missing ledger was last seen."
)


def assess(text: str, **kwargs):
    options = {
        "chapter_text": CHAPTER,
        "chapter_title": "Dawn at the Border Gate",
        "chapter_index": 3,
        "language": "en",
    }
    options.update(kwargs)
    return assess_summary(parse_summary(f"<summary>{text}</summary>"), **options)


def test_good_summary_passes():
    result = assess(GOOD)
    assert result.ok and result.first_issue is None


def test_refusal_is_rejected():
    result = assess("As an AI language model, I cannot summarize copyrighted text.")
    assert not result.ok
    assert result.first_issue is not None
    assert result.first_issue.chapter_code == "VALIDATION_ERROR_MARKER"


def test_echo_is_rejected():
    result = assess(CHAPTER[:600])
    assert not result.ok
    assert result.first_issue.chapter_code == "VALIDATION_ERROR_MARKER"


def test_wrong_chapter_is_rejected():
    result = assess("Chapter 12: " + GOOD)
    assert not result.ok
    assert result.first_issue.code == WRONG_CHAPTER
    assert "chapter 12" in result.first_issue.message.lower()


def test_instruction_summary_is_rejected():
    text = (
        "The output format asks for a summary tag. These instructions say to "
        "summarize the following chapter and keep the output format exact."
    )
    result = assess(text)
    assert not result.ok
    assert result.first_issue.code == INSTRUCTION_SUMMARY


def test_continue_stub_is_rejected():
    result = assess("Continue")
    assert not result.ok
    assert result.first_issue.code in (CONTINUE_STUB, "summary_too_short")
    assert result.first_issue.chapter_code in ("VALIDATION_LENGTH", "VALIDATION_ERROR_MARKER")


def test_language_mismatch_is_rejected():
    chinese = (
        "林峰在黎明时分穿过边关，带着车队沿着山谷前进，寻找那座收藏着失踪账本的"
        "档案塔。守门人抬起木栏，商队继续前行。山谷里的雾还没有散去，车队在冷风中"
        "缓缓移动，每个人都在想着那座塔里可能藏着什么。"
    ) * 2
    result = assess(chinese, language="en")
    assert not result.ok
    assert result.first_issue.code == LANGUAGE_MISMATCH


def test_too_short_for_a_long_chapter_is_rejected():
    result = assess("Lin Feng crosses the border.")
    assert not result.ok
    assert result.first_issue.code == SUMMARY_TOO_SHORT


def test_length_ratio_can_be_disabled_for_custom_templates():
    result = assess(
        "Lin Feng crosses the border.",
        enforce_length=False,
    )
    # Non-empty and marker-free, so the custom style is allowed through.
    assert result.ok


def test_corrective_prompt_restates_only_the_problem():
    issue = assess("Chapter 12 — " + GOOD).first_issue
    assert issue is not None
    prompt = build_corrective_prompt(issue, chapter_index=3)
    assert "rejected" in prompt
    assert "chapter 3" in prompt
    assert "<summary>" in prompt
    assert CHAPTER not in prompt  # the chapter is already above in the chat


@pytest.mark.parametrize("text", ["", "   "])
def test_empty_summary_maps_to_extract_empty(text):
    result = assess(text)
    assert not result.ok
    assert result.first_issue.chapter_code == "EXTRACT_EMPTY"

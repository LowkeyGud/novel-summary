"""Tolerant output-contract parser — table-driven (Phase 4 acceptance)."""

from __future__ import annotations

import pytest

from summarizer.output_parser import (
    extract_summary_html,
    parse_batch_summary,
    parse_summary,
)

SUMMARY = (
    "Lin Feng crosses the border at dawn and bribes the ferryman with a brass "
    "token. At the archive he finds three torn register pages and a wax imprint."
)


@pytest.mark.parametrize(
    "label,raw,expected_summary,had_delimiters,warning",
    [
        (
            "happy_path",
            f"<summary>{SUMMARY}</summary>\n<cliffhanger>The ledger is missing.</cliffhanger>",
            SUMMARY,
            True,
            None,
        ),
        (
            "all_sections",
            (
                f"<summary>{SUMMARY}</summary>\n"
                "<key_events>\n- Crosses the border\n- Finds the imprint\n</key_events>\n"
                "<characters>\n- Lin Feng — courier\n</characters>\n"
                "<cliffhanger>The governor's crest.</cliffhanger>"
            ),
            SUMMARY,
            True,
            None,
        ),
        (
            "chatty_preamble_before_tags",
            f"Here is the summary of the chapter you asked for:\n\n<summary>{SUMMARY}</summary>",
            SUMMARY,
            True,
            None,
        ),
        (
            "missing_closing_summary_tag",
            f"<summary>{SUMMARY}\n<key_events>\n- Crosses the border\n</key_events>",
            SUMMARY,
            True,
            None,
        ),
        (
            "no_delimiters_at_all",
            f"Here is the summary:\n{SUMMARY}",
            SUMMARY,
            False,
            "no_delimiters",
        ),
        (
            "markdown_fence_wrapped",
            f"```xml\n<summary>{SUMMARY}</summary>\n```",
            SUMMARY,
            True,
            None,
        ),
        (
            "stray_closing_tag_inside",
            f"<summary>{SUMMARY}</summary></summary>",
            SUMMARY,
            True,
            None,
        ),
        (
            "empty_reply",
            "   \n\n",
            "",
            False,
            "empty_response",
        ),
        (
            "closing_tag_only",
            "</summary>",
            "",
            False,
            "no_delimiters",
        ),
    ],
)
def test_parse_summary_table(label, raw, expected_summary, had_delimiters, warning):
    parsed = parse_summary(raw)
    assert parsed.summary_text == expected_summary, label
    assert parsed.had_delimiters is had_delimiters, label
    if warning is not None:
        assert warning in parsed.warnings, label


def test_sections_are_extracted_and_cleaned():
    parsed = parse_summary(
        f"<summary>{SUMMARY}</summary>\n"
        "<key_events>\n1. Crosses the border\n- Finds the imprint\n</key_events>\n"
        "<characters>\n* Lin Feng — courier\n</characters>\n"
        "<cliffhanger>\nThe ledger is missing.\n</cliffhanger>"
    )
    assert parsed.sections.key_events == ["Crosses the border", "Finds the imprint"]
    assert parsed.sections.characters == ["Lin Feng — courier"]
    assert parsed.sections.cliffhanger == "The ledger is missing."


@pytest.mark.parametrize("raw", ["<cliffhanger>none</cliffhanger>", "<cliffhanger>N/A</cliffhanger>"])
def test_no_cliffhanger_words_become_none(raw):
    parsed = parse_summary(f"<summary>{SUMMARY}</summary>{raw}")
    assert parsed.sections.cliffhanger is None


def test_unknown_extra_tags_do_not_break_parsing():
    parsed = parse_summary(
        f"<summary>{SUMMARY}</summary>\n<foo>ignored</foo>\n<characters>Lin Feng</characters>"
    )
    assert parsed.summary_text == SUMMARY
    assert parsed.sections.characters == ["Lin Feng"]


def test_batch_parse_independent_chapters():
    raw = (
        "Sure, here are the summaries.\n"
        '<chapter index="3">\n<summary>Third chapter summary text.</summary>\n</chapter>\n'
        '<chapter index="4">\n<summary>Fourth chapter summary text.</summary>\n</chapter>'
    )
    parsed = parse_batch_summary(raw)
    assert set(parsed) == {3, 4}
    assert parsed[3].summary_text == "Third chapter summary text."
    assert parsed[4].summary_text == "Fourth chapter summary text."


def test_batch_parse_missing_closing_chapter_tag():
    raw = (
        '<chapter index="1">\n<summary>One summary.</summary>\n'
        '<chapter index="2">\n<summary>Two summary.</summary>'
    )
    parsed = parse_batch_summary(raw)
    assert parsed[1].summary_text == "One summary."
    assert parsed[2].summary_text == "Two summary."


def test_batch_parse_empty_and_no_blocks():
    assert parse_batch_summary("") == {}
    assert parse_batch_summary("chat only, no blocks") == {}


def test_extract_summary_html_keeps_only_the_summary_section():
    html = (
        "&lt;summary&gt;<p>Lin Feng <strong>crosses</strong> the border.</p>"
        "&lt;/summary&gt;&lt;key_events&gt;<p>event</p>&lt;/key_events&gt;"
    )
    assert extract_summary_html(html) == "<p>Lin Feng <strong>crosses</strong> the border.</p>"


def test_extract_summary_html_without_markers_is_unchanged():
    html = "<p>Plain rich answer</p>"
    assert extract_summary_html(html) == html
    assert extract_summary_html("") == ""

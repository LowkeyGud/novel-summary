"""Long-chapter splitting and opt-in short-chapter batching (Phase 4, task 3)."""

from __future__ import annotations

from contracts.entities import Chapter, ScrapeStatus, SummaryStatus
from summarizer.chunking import (
    build_batch_prompt,
    build_merge_prompt,
    needs_split,
    pack_short_chapters,
    split_chapter_parts,
)


def _chapter(index: int, text: str) -> Chapter:
    return Chapter(
        id=index,
        novel_id=1,
        chapter_index=index,
        title=f"Chapter {index}",
        cleaned_text=text,
        scrape_status=ScrapeStatus.SCRAPED,
        summary_status=SummaryStatus.PENDING,
    )


def test_short_text_is_not_split():
    assert split_chapter_parts("one paragraph", 1000) == ["one paragraph"]
    assert split_chapter_parts("   ", 1000) == []
    assert needs_split("x" * 50, 40) is True
    assert needs_split("x" * 10, 40) is False


def test_split_respects_paragraph_boundaries_and_loses_nothing():
    paragraphs = [f"Paragraph {i}. " + "word " * 30 for i in range(12)]
    text = "\n\n".join(paragraphs)
    parts = split_chapter_parts(text, 400)
    assert len(parts) > 1
    assert all(len(part) <= 400 for part in parts)
    joined_words = " ".join(" ".join(parts).split())
    original_words = " ".join(text.split())
    assert joined_words == original_words
    # No paragraph is cut in half at a blank line.
    for paragraph in paragraphs:
        assert any(paragraph.strip() in part for part in parts)


def test_oversized_single_paragraph_is_hard_split():
    text = ("Sentence number one is here. " * 200).strip()
    parts = split_chapter_parts(text, 500)
    assert len(parts) > 1
    assert all(len(part) <= 500 for part in parts)
    assert "".join(part.replace(" ", "") for part in parts) == text.replace(" ", "")


def test_batching_off_means_one_chapter_per_message():
    chapters = [_chapter(1, "short one"), _chapter(2, "short two")]
    assert pack_short_chapters(chapters, enabled=False) == [[chapters[0]], [chapters[1]]]


def test_batching_on_packs_short_chapters_and_isolates_long_ones():
    short = [_chapter(i, f"short chapter {i} text") for i in (1, 2, 3)]
    long = _chapter(4, "x" * 5000)
    groups = pack_short_chapters(
        short + [long] + [_chapter(5, "short five")],
        enabled=True,
        max_chapters=2,
        max_chars=1000,
        max_chapter_chars=2500,
    )
    assert groups[0] == [short[0], short[1]]
    assert groups[1] == [short[2]]
    assert groups[2] == [long]
    assert groups[3] == [groups[3][0]]
    assert all(len(group) <= 2 for group in groups)


def test_batch_prompt_delimits_every_chapter():
    prompt = build_batch_prompt(
        [(3, "Third", "third body"), (4, None, "fourth body")],
        language_name="English",
    )
    assert '<chapter index="3" title="Third">' in prompt
    assert '<chapter index="4">' in prompt
    assert prompt.count("<summary>") == 1  # the shape example, not per-chapter
    assert "third body" in prompt and "fourth body" in prompt
    assert "Third" in prompt and "English" in prompt


def test_merge_prompt_contains_only_the_parts():
    prompt = build_merge_prompt(
        7,
        "Lanterns in the Archive",
        ["Part one summary.", "Part two summary."],
        language_name="English",
        output_contract="<summary>...</summary>",
    )
    assert "chapter 7" in prompt
    assert "Part one summary." in prompt and "Part two summary." in prompt
    assert "<summary>...</summary>" in prompt
    assert "Chapter text" not in prompt

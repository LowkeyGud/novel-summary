"""Version history, thumbs stats and per-novel quality settings (Phase 4)."""

from __future__ import annotations

from contracts.entities import ScrapeStatus, SummarySections, SummaryStatus


def _novel(repo, chapters: int = 2):
    novel = repo.create_novel("https://fake.test/quality", title="Quality Novel")
    for index in range(1, chapters + 1):
        repo.upsert_chapter(
            novel.id,
            index,
            title=f"Chapter {index}",
            source_url=f"https://fake.test/quality/{index}",
        )
        repo.update_chapter_scrape_status(novel.id, index, ScrapeStatus.SCRAPED)
    return novel


def _chapter(repo, novel_id: int, index: int):
    chapter = repo.get_chapter(novel_id, index)
    assert chapter is not None
    return chapter


def test_quality_settings_default_and_update(repo):
    novel = _novel(repo)
    defaults = repo.get_novel_quality(novel.id)
    assert defaults == {
        "prompt_preset": None,
        "output_language": None,
        "summary_length": None,
        "glossary_enabled": 0,
        "batching_enabled": 0,
        "split_long_chapters": 1,
    }
    updated = repo.update_novel_quality(
        novel.id,
        prompt_preset="detailed",
        output_language="zh",
        glossary_enabled=1,
        batching_enabled=1,
        split_long_chapters=0,
        ignored_column="nope",
    )
    assert updated["prompt_preset"] == "detailed"
    assert updated["output_language"] == "zh"
    assert updated["glossary_enabled"] == 1
    assert updated["batching_enabled"] == 1
    assert updated["split_long_chapters"] == 0
    assert repo.get_novel_quality(999999) is None


def test_versions_append_in_order_and_never_rewrite(repo):
    novel = _novel(repo)
    chapter = _chapter(repo, novel.id, 1)
    first = repo.add_summary_version(
        chapter.id,
        novel.id,
        chapter.chapter_index,
        "standard",
        "First summary text.",
        sections=SummarySections(key_events=["one event"]),
    )
    second = repo.add_summary_version(
        chapter.id,
        novel.id,
        chapter.chapter_index,
        "detailed",
        "Second summary text.",
        source="regenerate",
    )
    assert (first.version, second.version) == (1, 2)
    history = repo.list_summary_versions(chapter.id)
    assert [row.version for row in history] == [2, 1]
    assert history[0].preset == "detailed"
    assert history[0].sections == SummarySections()
    assert history[1].sections.key_events == ["one event"]
    assert repo.get_summary_version(chapter.id, 1).summary_text == "First summary text."


def test_restore_reactivates_a_version(repo):
    novel = _novel(repo)
    chapter = _chapter(repo, novel.id, 1)
    repo.add_summary_version(chapter.id, novel.id, 1, "standard", "Old summary.", summary_html="<p>old</p>")
    repo.add_summary_version(chapter.id, novel.id, 1, "detailed", "New summary.")
    restored = repo.activate_summary_version(chapter.id, 1)
    assert restored is not None
    restored_version, chapter_row = restored
    assert restored_version.source == "restore"
    assert chapter_row.summary_text == "Old summary."
    assert chapter_row.summary_html == "<p>old</p>"
    assert chapter_row.summary_status == SummaryStatus.SUMMARIZED
    assert [row.source for row in repo.list_summary_versions(chapter.id)][0] == "restore"
    assert repo.activate_summary_version(chapter.id, 99) is None


def test_feedback_and_preset_stats(repo):
    novel = _novel(repo, chapters=3)
    for index, preset in ((1, "standard"), (2, "brief"), (3, "brief")):
        chapter = _chapter(repo, novel.id, index)
        repo.add_summary_version(
            chapter.id, novel.id, index, preset, f"Summary {index} with enough text."
        )
    first = _chapter(repo, novel.id, 1)
    second = _chapter(repo, novel.id, 2)
    assert repo.set_version_rating(first.id, 1).rating == 1
    assert repo.set_version_rating(second.id, -1).rating == -1

    stats = {row["preset_id"]: row for row in repo.preset_stats()}
    assert stats["standard"]["up"] == 1 and stats["brief"]["down"] == 1
    assert stats["standard"]["chapters"] == 1
    assert stats["brief"]["chapters"] == 2
    assert 0.0 < stats["brief"]["score"] < 1.0
    assert stats["standard"]["score"] > stats["brief"]["score"]

    # 0 clears; unknown chapter is a no-op.
    assert repo.set_version_rating(first.id, 0).rating is None
    assert repo.set_version_rating(999999, 1) is None


def test_user_glossary_terms_are_marked_and_deletable(repo):
    novel = _novel(repo)
    term = repo.set_user_glossary_term(
        novel.id, "Lin Feng", definition="the courier", term_type="character"
    )
    assert term.user_defined is True
    assert repo.get_glossary(novel.id)[0].term == "Lin Feng"
    repo.set_user_glossary_term(novel.id, "Lin Feng", definition="courier and spy")
    assert repo.get_glossary(novel.id)[0].definition == "courier and spy"
    assert repo.delete_glossary_term(novel.id, "Lin Feng") is True
    assert repo.delete_glossary_term(novel.id, "Lin Feng") is False


def test_deleting_a_novel_removes_its_versions(repo):
    novel = _novel(repo)
    chapter = _chapter(repo, novel.id, 1)
    repo.add_summary_version(chapter.id, novel.id, 1, "standard", "Summary text.")
    assert len(repo.list_summary_versions(chapter.id)) == 1
    repo.delete_novel(novel.id)
    assert repo.list_summary_versions(chapter.id) == []

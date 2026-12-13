"""Exhaustive CRUD coverage for sidecar/db/repository.py, including the FTS5
external-content index and the seeded settings from contracts/schema.sql."""

from __future__ import annotations

import sqlite3

import pytest

from contracts.entities import (
    Chapter,
    ContentMode,
    ExportFormat,
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)

# ---------------------------------------------------------------------------
# Novels
# ---------------------------------------------------------------------------


def test_create_novel_defaults_title_to_source_url(repo):
    novel = repo.create_novel("https://example.com/novel/a")
    assert novel.id > 0
    assert novel.title == "https://example.com/novel/a"
    assert novel.author is None
    assert novel.language == "en"
    assert novel.created_at and novel.updated_at


def test_create_novel_with_explicit_fields(repo):
    novel = repo.create_novel(
        "https://example.com/novel/b", title="Rebirth of the Ledger", author="Anon", language="zh"
    )
    assert novel.title == "Rebirth of the Ledger"
    assert novel.author == "Anon"
    assert novel.language == "zh"


def test_get_novel_roundtrip_and_missing(repo):
    created = repo.create_novel("https://example.com/novel/c", title="Found")
    fetched = repo.get_novel(created.id)
    assert fetched is not None and fetched.source_url == "https://example.com/novel/c"
    assert repo.get_novel(999_999) is None


def test_duplicate_source_url_raises_integrity_error(repo):
    repo.create_novel("https://example.com/novel/dup", title="First")
    with pytest.raises(sqlite3.IntegrityError):
        repo.create_novel("https://example.com/novel/dup", title="Second")


def test_list_novels_progress_counts(repo):
    novel = repo.create_novel("https://example.com/novel/progress", title="Progress")
    # ch1: fully summarized; ch2: summary FAILED; ch3: scrape FAILED
    repo.upsert_chapter(novel.id, 1, cleaned_text="alpha text")
    repo.upsert_chapter(novel.id, 2, cleaned_text="beta text")
    repo.upsert_chapter(novel.id, 3, cleaned_text="gamma text")
    repo.update_chapter_summary(novel.id, 1, "alpha summary")
    repo.update_chapter_summary(novel.id, 2, "bad", status=SummaryStatus.FAILED, error_code="EXTRACT_EMPTY")
    repo.update_chapter_scrape_status(novel.id, 3, ScrapeStatus.FAILED, error_code="HTTP_404")

    novels = repo.list_novels()
    assert len(novels) == 1
    row = novels[0]
    assert row.id == novel.id
    assert row.total_chapters == 3
    assert row.summarized_chapters == 1
    assert row.failed_chapters == 2  # ch2 (summary FAILED) + ch3 (scrape FAILED)


def test_list_novels_empty_library_zero_counts_and_ordering(repo):
    first = repo.create_novel("https://example.com/novel/first", title="First")
    second = repo.create_novel("https://example.com/novel/second", title="Second")
    novels = repo.list_novels()
    assert [n.id for n in novels] == [second.id, first.id]  # newest first
    for n in novels:
        assert (n.total_chapters, n.summarized_chapters, n.failed_chapters) == (0, 0, 0)


def test_delete_novel_cascades_every_dependent(repo):
    """Phase 4-B: DELETE /api/novels/{id} removes the novel plus ALL of its
    dependents in one transaction — chapters (FTS5 index kept in step by
    the delete trigger), the jobs and each job's job_logs + exports,
    glossary and reading_progress — while other novels stay untouched."""
    doomed = repo.create_novel("https://example.com/novel/doomed", title="Doomed Novel")
    survivor = repo.create_novel("https://example.com/novel/survivor", title="Survivor Novel")

    for idx in (1, 2, 3):
        repo.upsert_chapter(doomed.id, idx, title=f"Doomed {idx}", cleaned_text=f"doomed chapter text {idx}")
        repo.update_chapter_scrape_status(doomed.id, idx, ScrapeStatus.SCRAPED)
        repo.update_chapter_summary(doomed.id, idx, f"doomed summary {idx}")
    repo.upsert_chapter(survivor.id, 1, title="Survivor 1", cleaned_text="survivor chapter text 1")
    repo.upsert_glossary_term(doomed.id, "Lin Feng", definition="protagonist")
    repo.upsert_glossary_term(doomed.id, "the Ledger", term_type="item")
    repo.upsert_glossary_term(survivor.id, "Survivor Term", definition="untouched")

    done_job = repo.create_job(doomed.id, 1, 3, OutputMode.BOTH)
    repo.update_job_status(done_job.id, JobStatus.DONE)
    repo.append_job_log(done_job.id, JobLogLevel.INFO, "started")
    repo.append_job_log(done_job.id, JobLogLevel.ERROR, "boom", chapter_index=2)
    repo.create_export(done_job.id, ExportFormat.EPUB, ContentMode.SUMMARY, "/nowhere/doomed.epub")
    cancelled_job = repo.create_job(doomed.id, 2, 3, OutputMode.ORIGINAL)
    repo.update_job_status(cancelled_job.id, JobStatus.CANCELLED)
    repo.append_job_log(cancelled_job.id, JobLogLevel.WARN, "cancelled")
    survivor_job = repo.create_job(survivor.id, 1, 1, OutputMode.SUMMARY)

    # reading_progress has no repository API (frozen Phase 0 method list) —
    # seed and count it via raw SQL (test-only, same pattern as read_exports).
    with sqlite3.connect(str(repo.db_path)) as conn:
        conn.execute(
            "INSERT INTO reading_progress (novel_id, chapter_index, position) VALUES (?, 2, 0.5)",
            (doomed.id,),
        )

    report = repo.delete_novel(doomed.id)

    assert report.novel_id == doomed.id
    assert report.chapters == 3
    assert report.jobs == 2
    assert report.job_logs == 3
    assert report.exports == 1
    assert report.glossary_terms == 2
    assert report.reading_progress == 1

    with sqlite3.connect(str(repo.db_path)) as conn:
        # Every per-novel dependent table is empty for the doomed novel...
        for table in ("chapters", "jobs", "glossary", "reading_progress"):
            n = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE novel_id = ?", (doomed.id,)
            ).fetchone()[0]
            assert n == 0, table
        # job_logs of both doomed jobs are gone (job_logs has no novel_id)...
        n = conn.execute(
            "SELECT COUNT(*) FROM job_logs WHERE job_id IN (?, ?)", (done_job.id, cancelled_job.id)
        ).fetchone()[0]
        assert n == 0
        # ...and so are their exports rows (exports has no novel_id either).
        n = conn.execute(
            "SELECT COUNT(*) FROM exports WHERE job_id IN (?, ?)", (done_job.id, cancelled_job.id)
        ).fetchone()[0]
        assert n == 0
        assert conn.execute("SELECT COUNT(*) FROM novels WHERE id = ?", (doomed.id,)).fetchone()[0] == 0

    # The FTS5 index no longer answers for the deleted text...
    assert repo.search_chapters("doomed chapter text") == []
    # ...and every survivor row is untouched.
    assert repo.get_novel(survivor.id) is not None
    assert [c.title for c in repo.get_chapters(survivor.id)] == ["Survivor 1"]
    assert repo.get_job(survivor_job.id) is not None
    assert [t.term for t in repo.get_glossary(survivor.id)] == ["Survivor Term"]
    hits = repo.search_chapters("survivor chapter text")
    assert [h.novel_id for h in hits] == [survivor.id]


def test_delete_novel_missing_raises_value_error(repo):
    with pytest.raises(ValueError):
        repo.delete_novel(999_999)


def test_has_active_jobs_status_matrix(repo):
    novel = repo.create_novel("https://example.com/novel/active", title="Active")
    job = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    assert repo.has_active_jobs(novel.id)  # QUEUED

    for status in (JobStatus.SCRAPING, JobStatus.SUMMARIZING, JobStatus.EXPORTING, JobStatus.PAUSED):
        repo.update_job_status(job.id, status)
        assert repo.has_active_jobs(novel.id), status

    for status in (JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED):
        repo.update_job_status(job.id, status)
        assert not repo.has_active_jobs(novel.id), status


# ---------------------------------------------------------------------------
# Chapters
# ---------------------------------------------------------------------------


def test_upsert_chapter_insert_then_update_preserves_fields(repo):
    novel = repo.create_novel("https://example.com/novel/chapters", title="Chapters")
    created = repo.upsert_chapter(
        novel.id, 1, title="Chapter One", source_url="https://example.com/c/1", word_count=1200
    )
    assert created.title == "Chapter One"
    assert created.scrape_status == ScrapeStatus.PENDING
    assert created.summary_status == SummaryStatus.PENDING

    # Second upsert supplies only cleaned_text; earlier non-null fields must survive.
    updated = repo.upsert_chapter(novel.id, 1, cleaned_text="The hero awakened.")
    assert updated.id == created.id
    assert updated.title == "Chapter One"
    assert updated.source_url == "https://example.com/c/1"
    assert updated.word_count == 1200
    assert updated.cleaned_text == "The hero awakened."


def test_get_chapters_range_filtering_and_order(repo):
    novel = repo.create_novel("https://example.com/novel/range", title="Range")
    for idx in (5, 1, 3, 2, 4):  # shuffled insert order
        repo.upsert_chapter(novel.id, idx, title=f"Chapter {idx}")

    all_chapters = repo.get_chapters(novel.id)
    assert [c.chapter_index for c in all_chapters] == [1, 2, 3, 4, 5]

    window = repo.get_chapters(novel.id, start=2, end=4)
    assert [c.chapter_index for c in window] == [2, 3, 4]

    tail = repo.get_chapters(novel.id, start=4)
    assert [c.chapter_index for c in tail] == [4, 5]

    head = repo.get_chapters(novel.id, end=2)
    assert [c.chapter_index for c in head] == [1, 2]


def test_update_chapter_scrape_status_writes_and_clears_error_fields(repo):
    novel = repo.create_novel("https://example.com/novel/scrape", title="Scrape")
    repo.upsert_chapter(novel.id, 7, title="Chapter Seven")

    failed = repo.update_chapter_scrape_status(
        novel.id, 7, ScrapeStatus.FAILED, error_code="HTTP_503", error_message="upstream unavailable"
    )
    assert failed.scrape_status == ScrapeStatus.FAILED
    assert failed.error_code == "HTTP_503"
    assert failed.error_message == "upstream unavailable"

    # A later successful scrape clears the stale error fields.
    scraped = repo.update_chapter_scrape_status(novel.id, 7, ScrapeStatus.SCRAPED)
    assert scraped.scrape_status == ScrapeStatus.SCRAPED
    assert scraped.error_code is None
    assert scraped.error_message is None


def test_update_chapter_scrape_status_missing_chapter_raises(repo):
    novel = repo.create_novel("https://example.com/novel/missing", title="Missing")
    with pytest.raises(ValueError):
        repo.update_chapter_scrape_status(novel.id, 99, ScrapeStatus.SCRAPED)


def test_update_chapter_summary_sets_status_and_summarized_at(repo):
    novel = repo.create_novel("https://example.com/novel/summary", title="Summary")
    repo.upsert_chapter(novel.id, 1, title="Chapter One")

    summarized = repo.update_chapter_summary(novel.id, 1, "A quiet beginning.")
    assert summarized.summary_status == SummaryStatus.SUMMARIZED
    assert summarized.summary_text == "A quiet beginning."
    assert summarized.summarized_at is not None and summarized.summarized_at != ""
    assert summarized.error_code is None


def test_update_chapter_summary_failure_path_requires_existing_chapter(repo):
    novel = repo.create_novel("https://example.com/novel/summaryfail", title="SummaryFail")
    repo.upsert_chapter(novel.id, 2)
    failed = repo.update_chapter_summary(
        novel.id, 2, "", status=SummaryStatus.FAILED, error_code="EXTRACT_EMPTY", error_message="no text"
    )
    assert failed.summary_status == SummaryStatus.FAILED
    assert failed.error_code == "EXTRACT_EMPTY"


def test_update_chapter_summary_missing_chapter_raises(repo):
    novel = repo.create_novel("https://example.com/novel/summarymissing", title="SM")
    with pytest.raises(ValueError):
        repo.update_chapter_summary(novel.id, 42, "text")


# ---------------------------------------------------------------------------
# FTS5 search
# ---------------------------------------------------------------------------


@pytest.fixture()
def searchable_library(repo):
    """Two novels; novel A has a summarized chapter mentioning a dragon."""
    novel_a = repo.create_novel("https://example.com/novel/fts-a", title="Dragon Lore")
    novel_b = repo.create_novel("https://example.com/novel/fts-b", title="Sea Tales")
    repo.upsert_chapter(novel_a.id, 1, title="The Dragon Arrives", cleaned_text="A crimson dragon circled the tower.")
    repo.update_chapter_summary(novel_a.id, 1, "A crimson dragon attacks the coastal tower.")
    return novel_a, novel_b


def test_search_finds_summary_text_and_snippet(repo, searchable_library):
    novel_a, _ = searchable_library
    hits = repo.search_chapters("dragon")
    assert len(hits) == 1
    hit = hits[0]
    assert hit.novel_id == novel_a.id
    assert hit.chapter_id > 0
    assert hit.chapter_index == 1
    assert hit.chapter_title == "The Dragon Arrives"
    assert "<mark>" in hit.snippet and "</mark>" in hit.snippet
    # Phase 2-B: every hit carries its bm25 rank (higher = better match).
    assert isinstance(hit.score, float) and hit.score > 0.0


def test_search_orders_by_score_desc(repo):
    """Equal-length documents: more term occurrences -> higher score.

    bm25 length-normalizes, so the documents must be the same length for
    the term-frequency signal to dominate.
    """
    novel = repo.create_novel("https://example.com/novel/rank", title="Ranked")
    repo.upsert_chapter(novel.id, 1, cleaned_text="alpha beta gamma delta")
    repo.upsert_chapter(novel.id, 2, cleaned_text="alpha alpha beta gamma")
    hits = repo.search_chapters("alpha")
    assert [h.chapter_index for h in hits] == [2, 1]  # two matches first
    assert hits[0].score > hits[1].score > 0.0


def test_search_with_novel_filter(repo, searchable_library):
    novel_a, novel_b = searchable_library
    assert [h.novel_id for h in repo.search_chapters("dragon", novel_id=novel_a.id)] == [novel_a.id]
    assert repo.search_chapters("dragon", novel_id=novel_b.id) == []
    assert len(repo.search_chapters("dragon", novel_id=None)) == 1


def test_search_no_hit_returns_empty(repo):
    assert repo.search_chapters("zzz-no-such-term") == []


def test_search_malformed_query_returns_empty(repo):
    # Unbalanced quote / stray FTS operators must degrade to [] not raise.
    for bad in ('"unclosed phrase', "NEAR NEAR", "(", "AND OR", ""):
        assert repo.search_chapters(bad) == []


def test_search_reflects_updated_summary(repo, searchable_library):
    novel_a, _ = searchable_library
    # "coastal" exists only in the ORIGINAL summary text.
    assert len(repo.search_chapters("coastal")) == 1
    repo.update_chapter_summary(novel_a.id, 1, "A kraken rises instead.")
    # Old summary-only term is gone from the index...
    assert repo.search_chapters("coastal") == []
    # ...and the new summary-only term is searchable. ("dragon" still matches
    # this chapter via title/cleaned_text, which is correct FTS behaviour.)
    hits = repo.search_chapters("kraken")
    assert len(hits) == 1 and hits[0].novel_id == novel_a.id


def test_search_respects_limit(repo):
    novel = repo.create_novel("https://example.com/novel/limit", title="Limit")
    for idx in range(1, 6):
        repo.upsert_chapter(novel.id, idx, cleaned_text="repeated token haystack")
    assert len(repo.search_chapters("token", limit=3)) == 3
    assert len(repo.search_chapters("token", limit=50)) == 5


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------


def _make_novel_with_chapters(repo, count: int = 10, prefix: str = "jobs"):
    novel = repo.create_novel(f"https://example.com/novel/{prefix}", title=prefix.capitalize())
    for idx in range(1, count + 1):
        repo.upsert_chapter(novel.id, idx, title=f"Chapter {idx}")
    return novel


def test_create_job_defaults_to_queued(repo):
    novel = _make_novel_with_chapters(repo, prefix="createjob")
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)
    assert job.id > 0
    assert job.status == JobStatus.QUEUED
    assert job.current_chapter_index is None
    assert job.current_phase is None
    assert job.error_message is None
    assert job.created_at and job.updated_at


def test_get_job_missing(repo):
    assert repo.get_job(123_456) is None


def test_list_jobs_progress_numbers_and_order(repo):
    novel = _make_novel_with_chapters(repo, count=10, prefix="progress")
    job_old = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)
    job_new = repo.create_job(novel.id, 5, 8, OutputMode.BOTH)

    for idx in range(1, 4):
        repo.update_chapter_summary(novel.id, idx, f"summary {idx}")

    jobs = repo.list_jobs()
    assert [j.id for j in jobs] == [job_new.id, job_old.id]  # newest first
    old_row = jobs[1]  # range 1..10, chapters 1-3 summarized
    assert old_row.novel_title == "Progress"
    assert old_row.chapters_total == 10
    assert old_row.chapters_done == 3

    new_row = jobs[0]  # range 5..8: chapters_total is the range size...
    assert new_row.chapters_total == 4
    # ...and chapters_done counts SUMMARIZED chapters inside that range only.
    expected = sum(
        1
        for c in repo.get_chapters(novel.id, start=5, end=8)
        if c.summary_status == SummaryStatus.SUMMARIZED
    )
    assert new_row.chapters_done == expected == 0  # summaries 1-3 fall outside 5..8


def test_job_full_lifecycle_queued_to_done(repo):
    novel = _make_novel_with_chapters(repo, prefix="lifecycle")
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)

    j = repo.update_job_status(job.id, JobStatus.SCRAPING, current_chapter_index=1, current_phase="scrape")
    assert j.status == JobStatus.SCRAPING and j.current_chapter_index == 1 and j.current_phase == "scrape"

    j = repo.update_job_status(job.id, JobStatus.SUMMARIZING, current_chapter_index=3, current_phase="summarize")
    assert j.status == JobStatus.SUMMARIZING and j.current_chapter_index == 3

    j = repo.update_job_status(job.id, JobStatus.EXPORTING, current_phase="export")
    assert j.status == JobStatus.EXPORTING and j.current_chapter_index == 3  # COALESCE kept it

    j = repo.update_job_status(job.id, JobStatus.DONE, current_phase="done")
    assert j.status == JobStatus.DONE and j.current_phase == "done"
    assert j.updated_at != ""


def test_job_pause_then_resume_returns_to_previous_phase(repo):
    novel = _make_novel_with_chapters(repo, prefix="pause")
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.SCRAPING, current_chapter_index=4, current_phase="scrape")

    paused = repo.update_job_status(job.id, JobStatus.PAUSED)
    assert paused.status == JobStatus.PAUSED
    assert paused.current_chapter_index == 4 and paused.current_phase == "scrape"

    resumed = repo.update_job_status(job.id, JobStatus.SCRAPING)
    assert resumed.status == JobStatus.SCRAPING
    assert resumed.current_chapter_index == 4 and resumed.current_phase == "scrape"


def test_job_failed_records_error_message(repo):
    novel = _make_novel_with_chapters(repo, prefix="failed")
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)
    failed = repo.update_job_status(
        job.id, JobStatus.FAILED, error_message="every chapter in range failed to scrape"
    )
    assert failed.status == JobStatus.FAILED
    assert failed.error_message == "every chapter in range failed to scrape"


def test_update_job_status_coalesce_keeps_unset_fields(repo):
    novel = _make_novel_with_chapters(repo, prefix="coalesce")
    job = repo.create_job(novel.id, 1, 10, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.SCRAPING, current_chapter_index=2, current_phase="scrape")
    # None arguments preserve the stored values.
    same = repo.update_job_status(job.id, JobStatus.SCRAPING)
    assert same.current_chapter_index == 2
    assert same.current_phase == "scrape"


def test_update_job_status_missing_job_raises(repo):
    with pytest.raises(ValueError):
        repo.update_job_status(987_654, JobStatus.DONE)


# ---------------------------------------------------------------------------
# Job logs
# ---------------------------------------------------------------------------


def test_append_and_list_job_logs_order_and_limit(repo):
    novel = repo.create_novel("https://example.com/novel/logs", title="Logs")
    job = repo.create_job(novel.id, 1, 5, OutputMode.SUMMARY)

    for i in range(1, 6):
        repo.append_job_log(
            job.id,
            JobLogLevel.INFO if i % 2 else JobLogLevel.WARN,
            f"step {i}",
            chapter_index=i if i % 2 else None,
        )
    repo.append_job_log(job.id, JobLogLevel.ERROR, "boom", chapter_index=5)

    logs = repo.list_job_logs(job.id)  # newest first
    assert [log.message for log in logs] == ["boom", "step 5", "step 4", "step 3", "step 2", "step 1"]
    assert logs[0].level == JobLogLevel.ERROR
    assert logs[0].chapter_index == 5
    # step 4 was appended with level WARN and no chapter_index.
    assert logs[2].level == JobLogLevel.WARN and logs[2].chapter_index is None
    assert logs[3].level == JobLogLevel.INFO and logs[3].chapter_index == 3

    limited = repo.list_job_logs(job.id, limit=3)
    assert [log.message for log in limited] == ["boom", "step 5", "step 4"]


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------


def test_create_export_roundtrip(repo):
    novel = repo.create_novel("https://example.com/novel/export", title="Export")
    job = repo.create_job(novel.id, 1, 3, OutputMode.BOTH)
    export = repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, "C:/out/book.epub")
    assert export.id > 0
    assert export.job_id == job.id
    assert export.format == ExportFormat.EPUB
    assert export.content_mode == ContentMode.SUMMARY
    assert export.file_path == "C:/out/book.epub"
    assert export.created_at != ""


def test_get_export_roundtrip(repo):
    novel = repo.create_novel("https://example.com/novel/export2", title="Export2")
    job = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    created = repo.create_export(job.id, ExportFormat.PDF, ContentMode.ORIGINAL, "C:/out/book.pdf")
    fetched = repo.get_export(created.id)
    assert fetched is not None
    assert fetched.id == created.id
    assert fetched.format == ExportFormat.PDF
    assert repo.get_export(99999) is None


def test_list_exports_newest_first_and_job_filter(repo):
    novel = repo.create_novel("https://example.com/novel/export3", title="Export3")
    job_a = repo.create_job(novel.id, 1, 2, OutputMode.SUMMARY)
    job_b = repo.create_job(novel.id, 3, 4, OutputMode.SUMMARY)
    first = repo.create_export(job_a.id, ExportFormat.EPUB, ContentMode.SUMMARY, "C:/out/a.epub")
    second = repo.create_export(job_a.id, ExportFormat.TXT, ContentMode.ORIGINAL, "C:/out/a.txt")
    repo.create_export(job_b.id, ExportFormat.PDF, ContentMode.SUMMARY, "C:/out/b.pdf")

    all_exports = repo.list_exports()
    assert [e.id for e in all_exports] == sorted([e.id for e in all_exports], reverse=True)

    job_a_exports = repo.list_exports(job_id=job_a.id)
    assert [e.id for e in job_a_exports] == [second.id, first.id]
    assert {e.format for e in job_a_exports} == {ExportFormat.EPUB, ExportFormat.TXT}

    job_b_exports = repo.list_exports(job_id=job_b.id)
    assert len(job_b_exports) == 1 and job_b_exports[0].format == ExportFormat.PDF

    assert repo.list_exports(job_id=99999) == []


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------


def test_glossary_upsert_insert_then_update_keeps_first_seen(repo):
    novel = repo.create_novel("https://example.com/novel/glossary", title="Glossary")

    created = repo.upsert_glossary_term(novel.id, "Lin Feng", first_seen_chapter=3)
    assert created.term == "Lin Feng"
    assert created.first_seen_chapter == 3
    assert created.definition is None

    updated = repo.upsert_glossary_term(
        novel.id, "Lin Feng", definition="Protagonist, sword cultivator.", term_type="character"
    )
    assert updated.definition == "Protagonist, sword cultivator."
    assert updated.term_type == "character"
    assert updated.first_seen_chapter == 3  # earliest value is never overwritten

    again = repo.upsert_glossary_term(novel.id, "Lin Feng", definition="Updated definition.")
    assert again.definition == "Updated definition."
    assert again.first_seen_chapter == 3


def test_get_glossary_lists_terms_for_novel_only(repo):
    novel_a = repo.create_novel("https://example.com/novel/gloss-a", title="GA")
    novel_b = repo.create_novel("https://example.com/novel/gloss-b", title="GB")
    repo.upsert_glossary_term(novel_a.id, "Sect A")
    repo.upsert_glossary_term(novel_b.id, "Sect B")
    repo.upsert_glossary_term(novel_a.id, "Azure Peak", term_type="place")

    terms = repo.get_glossary(novel_a.id)
    assert [t.term for t in terms] == ["Azure Peak", "Sect A"]  # ORDER BY term


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_seeded_setting_present_after_init(db_path):
    from db.repository import Repository

    repo = Repository(db_path)
    seeded = repo.get_setting("summarizer.provider")
    assert seeded is not None
    assert seeded.key == "summarizer.provider"
    assert '"name":"user-custom-chat"' in seeded.value


def test_get_setting_missing(repo):
    assert repo.get_setting("no.such.key") is None


def test_set_setting_and_overwrite(repo):
    created = repo.set_setting("ui.theme", '"dark"')
    assert created.key == "ui.theme"
    assert created.value == '"dark"'
    assert repo.get_setting("ui.theme").value == '"dark"'

    overwritten = repo.set_setting("ui.theme", '"light"')
    assert overwritten.value == '"light"'
    assert repo.get_setting("ui.theme").value == '"light"'


def test_list_settings_includes_seed_and_upserts(repo):
    keys = {s.key for s in repo.list_settings()}
    assert "summarizer.provider" in keys
    repo.set_setting("export.default_format", '"EPUB"')
    keys = {s.key for s in repo.list_settings()}
    assert "export.default_format" in keys

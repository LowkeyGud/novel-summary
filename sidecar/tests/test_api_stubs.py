"""Contract tests for the sidecar API (sidecar/routers) against the frozen
response models in contracts/entities.py and contracts/api-v1.yaml.

Phase 1 status: the X-Stub header is RETIRED — every formerly stubbed route
now asserts REAL behaviour here (Agent A landed POST /api/novels, Agent B the
jobs-create persistence, Agent C the list reads, interim control endpoints,
settings allowlist and the quick provider check). POST /api/exports is
covered in test_exporter.py (the export engine's own test module). All auth
tests are unchanged."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts.entities import (
    ContentMode,
    ExportFormat,
    JobLogLevel,
    JobStatus,
    OutputMode,
    ScrapeStatus,
    SummaryStatus,
)

from scraper.base import ChapterContent, ChapterPreview, NovelAdapter, NovelMeta
from scraper.errors import ScrapeError, ScrapeErrorCode

AUTH = {"Authorization": "Bearer test-token"}


def _seed_novel_with_chapters(repo, title="QueueSeed", chapter_count=3):
    """Novel + N chapter rows with cleaned text (PENDING statuses)."""
    novel = repo.create_novel(f"https://example.com/novel/{title.lower()}", title=title)
    for idx in range(1, chapter_count + 1):
        repo.upsert_chapter(novel.id, idx, title=f"Chapter {idx}", cleaned_text=f"clean text {idx}")
    return novel


# ---------------------------------------------------------------------------
# Health / auth
# ---------------------------------------------------------------------------


def test_health_no_auth(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["version"] == "1.0.0"
    assert "build_id" in data


def test_health_with_wrong_token_still_open(client: TestClient):
    # /api/health is the ONLY unauthenticated route by contract.
    response = client.get("/api/health", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 200


def test_novels_without_token_401(client: TestClient):
    response = client.get("/api/novels")
    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid bearer token"


def test_novels_with_bad_token_401(client: TestClient):
    response = client.get("/api/novels", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401


def test_every_authenticated_endpoint_rejects_missing_token(client: TestClient):
    paths = [
        ("get", "/api/novels"),
        ("get", "/api/jobs"),
        ("get", "/api/settings"),
        ("get", "/api/search?q=x"),
        ("delete", "/api/novels/1"),
        ("post", "/api/shutdown"),
    ]
    for method, path in paths:
        response = getattr(client, method)(path)
        assert response.status_code == 401, f"{method} {path} must require the bearer token"


# ---------------------------------------------------------------------------
# GET /api/novels + GET /api/jobs — REAL reads (Agent C; X-Stub retired)
# ---------------------------------------------------------------------------


def test_novels_list_real_empty_library(client: TestClient):
    response = client.get("/api/novels", headers=AUTH)
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None  # no longer a stub
    assert response.json() == {"novels": []}


def test_novels_list_returns_library_with_progress(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="LibraryList")
    repo.update_chapter_summary(novel.id, 1, "A summary.")
    response = client.get("/api/novels", headers=AUTH)
    assert response.status_code == 200
    novels = response.json()["novels"]
    assert len(novels) == 1
    assert novels[0]["id"] == novel.id
    assert novels[0]["title"] == "LibraryList"
    assert novels[0]["total_chapters"] == 3
    assert novels[0]["summarized_chapters"] == 1
    assert novels[0]["failed_chapters"] == 0


def test_jobs_list_real_empty_queue(client: TestClient):
    response = client.get("/api/jobs", headers=AUTH)
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    assert response.json() == {"jobs": []}


def test_jobs_list_returns_queue_newest_first(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="QueueList")
    old = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    new = repo.create_job(novel.id, 2, 3, OutputMode.BOTH)
    response = client.get("/api/jobs", headers=AUTH)
    assert response.status_code == 200
    jobs = response.json()["jobs"]
    assert [j["id"] for j in jobs] == [new.id, old.id]  # newest first
    assert jobs[0]["novel_title"] == "QueueList"
    assert jobs[0]["chapters_total"] == 2


# ---------------------------------------------------------------------------
# POST /api/novels — REAL (Phase 1-A): TOC fetch -> novel + chapter rows
# ---------------------------------------------------------------------------


class _FakeSiteAdapter(NovelAdapter):
    """Canned adapter for POST /api/novels tests (no network, no browser).

    ``meta`` is a NovelMeta or an Exception (metadata is best-effort);
    ``toc_error`` simulates a failing TOC fetch.
    """

    name = "fake-site"
    sites = ("example.com",)

    def __init__(self, meta=None, toc=None, toc_error=None):
        self._meta = meta
        self._toc = list(toc or [])
        self._toc_error = toc_error

    def can_handle(self, url: str) -> bool:
        return True

    async def fetch_toc(self, url: str):
        if self._toc_error is not None:
            raise self._toc_error
        return list(self._toc)

    async def fetch_chapter(self, url: str) -> ChapterContent:
        raise AssertionError("fetch_chapter must not be called by POST /api/novels")

    async def fetch_metadata(self, url: str):
        if isinstance(self._meta, Exception):
            raise self._meta
        return self._meta


def _install_fake_registry(monkeypatch, adapter):
    """Point ``scraper.registry.resolve`` at ``adapter`` whether or not A1's
    real registry module has landed: fake both the ``sys.modules`` entry and
    the ``scraper`` package attribute (monkeypatch restores both)."""
    import scraper

    fake = types.ModuleType("scraper.registry")
    fake.resolve = lambda url: adapter
    monkeypatch.setitem(sys.modules, "scraper.registry", fake)
    monkeypatch.setattr(scraper, "registry", fake, raising=False)


def test_add_novel_real_registers_novel_and_chapters(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(
        meta=NovelMeta(title="Meta Title", author="Meta Author"),
        toc=[
            ChapterPreview(chapter_index=1, title="One", url="https://example.com/novel/x/1"),
            ChapterPreview(chapter_index=2, title="Two", url="https://example.com/novel/x/2"),
        ],
    )
    _install_fake_registry(monkeypatch, adapter)

    response = client.post(
        "/api/novels",
        headers=AUTH,
        json={"source_url": "https://example.com/novel/x"},
    )

    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None  # no longer a stub
    body = response.json()
    assert body["novel"]["id"] > 0
    assert body["novel"]["source_url"] == "https://example.com/novel/x"
    assert body["novel"]["title"] == "Meta Title"  # meta fallback (no payload title)
    assert body["novel"]["author"] == "Meta Author"
    assert body["toc"] == [
        {"chapter_index": 1, "title": "One", "scrape_status": "PENDING", "summary_status": "PENDING", "volume": None},
        {"chapter_index": 2, "title": "Two", "scrape_status": "PENDING", "summary_status": "PENDING", "volume": None},
    ]
    # Chapter rows are really persisted.
    chapters = repo.get_chapters(body["novel"]["id"])
    assert [c.chapter_index for c in chapters] == [1, 2]
    assert [c.source_url for c in chapters] == [
        "https://example.com/novel/x/1",
        "https://example.com/novel/x/2",
    ]
    assert all(c.scrape_status == ScrapeStatus.PENDING for c in chapters)


def test_add_novel_duplicate_source_url_409(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(toc=[ChapterPreview(chapter_index=1, url="https://example.com/novel/dup/1")])
    _install_fake_registry(monkeypatch, adapter)

    first = client.post("/api/novels", headers=AUTH, json={"source_url": "https://example.com/novel/dup"})
    assert first.status_code == 200

    second = client.post("/api/novels", headers=AUTH, json={"source_url": "https://example.com/novel/dup"})
    assert second.status_code == 409
    assert second.json()["detail"] == "a novel with this source_url already exists"
    # Fail fast: only ONE novel row, with only the first registration's chapters.
    assert len(repo.list_novels()) == 1
    assert len(repo.get_chapters(first.json()["novel"]["id"])) == 1


def test_add_novel_toc_scrape_error_502(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(toc_error=ScrapeError(ScrapeErrorCode.HTTP_404, "TOC page missing"))
    _install_fake_registry(monkeypatch, adapter)

    response = client.post("/api/novels", headers=AUTH, json={"source_url": "https://example.com/novel/err"})

    assert response.status_code == 502
    assert response.json()["detail"] == "failed to fetch TOC: HTTP_404: TOC page missing"
    # No orphan novel/chapter rows on failure.
    assert repo.list_novels() == []


def test_add_novel_empty_toc_502(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(toc=[])
    _install_fake_registry(monkeypatch, adapter)

    response = client.post("/api/novels", headers=AUTH, json={"source_url": "https://example.com/novel/empty"})

    assert response.status_code == 502
    assert response.json()["detail"] == "TOC contained no chapters"
    assert repo.list_novels() == []


def test_add_novel_payload_title_wins_over_meta(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(
        meta=NovelMeta(title="Meta Title", author="Meta Author"),
        toc=[ChapterPreview(chapter_index=1, url="https://example.com/novel/wins/1")],
    )
    _install_fake_registry(monkeypatch, adapter)

    response = client.post(
        "/api/novels",
        headers=AUTH,
        json={"source_url": "https://example.com/novel/wins", "title": "Payload Title", "author": "Payload Author"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["novel"]["title"] == "Payload Title"
    assert body["novel"]["author"] == "Payload Author"


def test_add_novel_title_fallback_slugified_url_segment(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(
        meta=None, toc=[ChapterPreview(chapter_index=1, url="https://example.com/novel/rebirth-of-the-ledger/1")]
    )
    _install_fake_registry(monkeypatch, adapter)

    response = client.post(
        "/api/novels",
        headers=AUTH,
        json={"source_url": "https://example.com/novel/rebirth-of-the-ledger"},
    )

    assert response.status_code == 200
    assert response.json()["novel"]["title"] == "rebirth-of-the-ledger"


def test_add_novel_metadata_failure_is_best_effort(client: TestClient, repo, monkeypatch):
    adapter = _FakeSiteAdapter(
        meta=RuntimeError("metadata scrape blew up"),
        toc=[ChapterPreview(chapter_index=1, url="https://example.com/novel/best-effort/1")],
    )
    _install_fake_registry(monkeypatch, adapter)

    response = client.post(
        "/api/novels",
        headers=AUTH,
        json={"source_url": "https://example.com/novel/best-effort"},
    )

    assert response.status_code == 200
    assert response.json()["novel"]["title"] == "best-effort"  # slugified URL fallback


# ---------------------------------------------------------------------------
# Job control endpoints — REAL, interim direct writes (Agent C; Phase 2's
# runner will replace the direct writes with signalling, rules unchanged)
# ---------------------------------------------------------------------------


def _job_status(client: TestClient, job_id: int) -> str:
    detail = client.get(f"/api/jobs/{job_id}", headers=AUTH)
    assert detail.status_code == 200
    return detail.json()["job"]["status"]


def test_control_unknown_job_404(client: TestClient):
    for action in ("pause", "resume", "cancel", "retry-failed"):
        response = client.post(f"/api/jobs/424242/{action}", headers=AUTH)
        assert response.status_code == 404, action
        assert response.json()["detail"] == "job 424242 not found"


def test_create_job_appends_creation_log(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="JobLog")
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": novel.id, "start_chapter_index": 2, "end_chapter_index": 5, "output_mode": "BOTH"},
    )
    assert response.status_code == 200
    job_id = response.json()["id"]
    detail = client.get(f"/api/jobs/{job_id}", headers=AUTH)
    logs = detail.json()["logs"]
    assert any(
        log["message"].startswith(f"created job for novel {novel.id} (2-5,")
        for log in logs
    )


def test_pause_from_queued_pauses_and_logs(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="PauseQ")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    response = client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    assert response.json()["ok"] is True
    assert _job_status(client, job.id) == "PAUSED"
    logs = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()["logs"]
    assert logs[0]["message"] == "job paused"  # newest first


def test_pause_twice_from_paused_is_noop_ack(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="PauseTwice")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    assert client.post(f"/api/jobs/{job.id}/pause", headers=AUTH).status_code == 200
    response = client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert _job_status(client, job.id) == "PAUSED"


def test_pause_from_terminal_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="PauseDone")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.DONE)
    response = client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "cannot pause job in status DONE"
    assert _job_status(client, job.id) == "DONE"


def test_resume_returns_paused_queued_job_to_queued(client: TestClient, repo):
    # Paused straight out of QUEUED (current_phase is NULL): resume goes back
    # to QUEUED (interim semantics — the Phase 2 runner turns QUEUED into a
    # START, i.e. SCRAPING).
    novel = _seed_novel_with_chapters(repo, title="ResumeQ")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    response = client.post(f"/api/jobs/{job.id}/resume", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert _job_status(client, job.id) == "QUEUED"
    # Resume point untouched: current_phase stayed NULL through pause+resume.
    detail = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()
    assert detail["job"]["current_phase"] is None


def test_resume_reenters_stored_phase(client: TestClient, repo):
    # A job paused mid-scrape resumes into the stored current_phase.
    novel = _seed_novel_with_chapters(repo, title="ResumePhase")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.SCRAPING, current_chapter_index=2, current_phase="SCRAPING")
    client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    assert _job_status(client, job.id) == "PAUSED"

    response = client.post(f"/api/jobs/{job.id}/resume", headers=AUTH)
    assert response.status_code == 200
    assert _job_status(client, job.id) == "SCRAPING"
    detail = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()["job"]
    assert detail["current_phase"] == "SCRAPING"  # untouched by pause AND resume
    assert detail["current_chapter_index"] == 2


def test_resume_from_non_paused_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="ResumeBad")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    response = client.post(f"/api/jobs/{job.id}/resume", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "cannot resume job in status QUEUED"


def test_cancel_from_queued_cancels(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="CancelQ")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    response = client.post(f"/api/jobs/{job.id}/cancel", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert _job_status(client, job.id) == "CANCELLED"
    logs = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()["logs"]
    assert logs[0]["message"] == "job cancelled"


def test_cancel_from_paused_cancels_and_repeat_is_noop(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="CancelP")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    client.post(f"/api/jobs/{job.id}/pause", headers=AUTH)
    assert client.post(f"/api/jobs/{job.id}/cancel", headers=AUTH).status_code == 200
    assert _job_status(client, job.id) == "CANCELLED"

    repeat = client.post(f"/api/jobs/{job.id}/cancel", headers=AUTH)
    assert repeat.status_code == 200  # cancelling a CANCELLED job: no-op ack
    assert repeat.json()["ok"] is True


def test_cancel_from_done_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="CancelDone")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.DONE)
    response = client.post(f"/api/jobs/{job.id}/cancel", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "cannot cancel job in status DONE"


def test_retry_from_non_failed_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="RetryQ")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "cannot retry-failed job in status QUEUED"


def test_retry_from_failed_reenters_scraping(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="RetryScrape")  # PENDING scrape rows
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="sidecar restarted mid-run")

    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert _job_status(client, job.id) == "SCRAPING"
    logs = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()["logs"]
    assert logs[0]["message"] == "retry-failed: re-entering SCRAPING"


def test_retry_from_failed_reenters_summarizing(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="RetrySum")
    for idx in range(1, 4):
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="boom")

    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 200
    assert _job_status(client, job.id) == "SUMMARIZING"


def test_retry_from_failed_original_mode_needs_no_summaries(client: TestClient, repo):
    # ORIGINAL mode skips summarizing entirely: with everything scraped there
    # is nothing to retry even though summaries are missing.
    novel = _seed_novel_with_chapters(repo, title="RetryOrig")
    for idx in range(1, 4):
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, 3, OutputMode.ORIGINAL)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="boom")

    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "nothing to retry"
    assert _job_status(client, job.id) == "FAILED"  # job left FAILED


def test_retry_from_failed_with_nothing_to_retry_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="RetryNone")
    for idx in range(1, 4):
        repo.update_chapter_scrape_status(novel.id, idx, ScrapeStatus.SCRAPED)
        repo.update_chapter_summary(novel.id, idx, "done", status=SummaryStatus.SUMMARIZED)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="boom")

    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 409
    assert response.json()["detail"] == "nothing to retry"


def test_retry_counts_failed_chapters_as_needing_scrape(client: TestClient, repo):
    # A FAILED chapter must be picked up by retry (not only PENDING ones).
    novel = _seed_novel_with_chapters(repo, title="RetryFailedCh")
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    repo.update_chapter_scrape_status(novel.id, 2, ScrapeStatus.FAILED, error_code="HTTP_404")
    repo.update_chapter_scrape_status(novel.id, 3, ScrapeStatus.SCRAPED)
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.FAILED, error_message="boom")

    response = client.post(f"/api/jobs/{job.id}/retry-failed", headers=AUTH)
    assert response.status_code == 200
    assert _job_status(client, job.id) == "SCRAPING"


# ---------------------------------------------------------------------------
# Jobs create
# ---------------------------------------------------------------------------


def test_create_job_real_persists_queued_row(client: TestClient, repo):
    # Phase 1-B: POST /api/jobs is REAL persist-only (no runner yet — Phase 2).
    novel = repo.create_novel("https://example.com/novel/jobcreate", title="JC")
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": novel.id, "start_chapter_index": 1, "end_chapter_index": 10, "output_mode": "SUMMARY"},
    )
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None  # no longer a stub
    body = response.json()
    assert body["id"] > 0
    assert body["novel_id"] == novel.id
    assert body["status"] == "QUEUED"
    assert body["start_chapter_index"] == 1
    assert body["end_chapter_index"] == 10

    # The row is durable and readable through GET /api/jobs/{id}.
    detail = client.get(f"/api/jobs/{body['id']}", headers=AUTH)
    assert detail.status_code == 200
    assert detail.json()["job"]["id"] == body["id"]


def test_create_job_unknown_novel_404(client: TestClient):
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": 999, "start_chapter_index": 1, "end_chapter_index": 10},
    )
    assert response.status_code == 404
    assert "novel 999" in response.json()["detail"]


def test_create_job_inverted_range_422(client: TestClient):
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": 1, "start_chapter_index": 10, "end_chapter_index": 1},
    )
    assert response.status_code == 422


def test_create_job_bad_output_mode_422(client: TestClient):
    response = client.post(
        "/api/jobs",
        headers=AUTH,
        json={"novel_id": 1, "start_chapter_index": 1, "end_chapter_index": 2, "output_mode": "NOPE"},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Real-lite endpoints (repository-backed, no X-Stub)
# ---------------------------------------------------------------------------


def test_get_novel_detail_404_when_missing(client: TestClient, repo):
    response = client.get("/api/novels/999", headers=AUTH)
    assert response.status_code == 404
    assert response.headers.get("X-Stub") is None


def test_get_novel_detail_with_progress(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/detail", title="Detail")
    repo.upsert_chapter(novel.id, 1, title="One", cleaned_text="once upon a time")
    repo.update_chapter_summary(novel.id, 1, "The beginning.")

    response = client.get(f"/api/novels/{novel.id}", headers=AUTH)
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    body = response.json()
    assert body["novel"]["id"] == novel.id
    assert body["novel"]["total_chapters"] == 1
    assert body["novel"]["summarized_chapters"] == 1
    assert [c["chapter_index"] for c in body["chapters"]] == [1]


def test_get_novel_toc_404_and_entries(client: TestClient, repo):
    assert client.get("/api/novels/424242/toc", headers=AUTH).status_code == 404

    novel = repo.create_novel("https://example.com/novel/toc", title="Toc")
    repo.upsert_chapter(novel.id, 2, title="Two")
    response = client.get(f"/api/novels/{novel.id}/toc", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["novel_id"] == novel.id
    assert body["chapters"][0]["chapter_index"] == 2
    assert body["chapters"][0]["scrape_status"] == "PENDING"


def test_get_job_detail_with_logs(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/jobdetail", title="JD")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.append_job_log(job.id, JobLogLevel.INFO, "job started")

    assert client.get("/api/jobs/777777", headers=AUTH).status_code == 404

    response = client.get(f"/api/jobs/{job.id}", headers=AUTH)
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    body = response.json()
    assert body["job"]["id"] == job.id
    assert body["job"]["status"] == "QUEUED"
    assert [log["message"] for log in body["logs"]] == ["job started"]


def test_get_summary_missing_chapter_404(client: TestClient, repo):
    response = client.get("/api/summaries/123/9", headers=AUTH)
    assert response.status_code == 404


def test_get_summary_returns_stored_text(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/sum", title="Sum")
    repo.upsert_chapter(novel.id, 4, title="Four")
    repo.update_chapter_summary(novel.id, 4, "A dragon guards the bridge.")

    response = client.get(f"/api/summaries/{novel.id}/4", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["novel_id"] == novel.id
    assert body["chapter_index"] == 4
    assert body["title"] == "Four"
    assert body["summary_text"] == "A dragon guards the bridge."
    assert body["summarized_at"]


def test_get_summary_unsummarized_chapter_empty_text(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/sumempty", title="SE")
    repo.upsert_chapter(novel.id, 1)
    response = client.get(f"/api/summaries/{novel.id}/1", headers=AUTH)
    assert response.status_code == 200
    assert response.json()["summary_text"] == ""


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def test_search_requires_q(client: TestClient):
    assert client.get("/api/search", headers=AUTH).status_code == 422


def test_search_empty_database_shape(client: TestClient, repo):
    response = client.get("/api/search", params={"q": "dragon"}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body == {"query": "dragon", "novel_id": None, "results": []}


def test_search_finds_seeded_summary(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/search", title="Search")
    repo.upsert_chapter(novel.id, 1, title="Dragons", cleaned_text="The dragon slept.")
    repo.update_chapter_summary(novel.id, 1, "A dragon appears.")

    response = client.get("/api/search", params={"q": "dragon", "novel_id": novel.id, "limit": 5}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "dragon"
    assert body["novel_id"] == novel.id
    assert len(body["results"]) == 1
    hit = body["results"][0]
    assert hit["novel_id"] == novel.id
    assert hit["chapter_index"] == 1
    assert hit["chapter_title"] == "Dragons"
    assert hit["snippet"]  # snippet() produced text
    assert isinstance(hit["score"], (int, float))


def test_search_malformed_query_returns_empty_not_500(client: TestClient):
    response = client.get("/api/search", params={"q": '"unbalanced'}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["results"] == []


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_get_settings_includes_seed(client: TestClient, repo):
    response = client.get("/api/settings", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    keys = {s["key"] for s in body["settings"]}
    assert "summarizer.provider" in keys
    provider = next(s for s in body["settings"] if s["key"] == "summarizer.provider")
    assert '"name":"user-custom-chat"' in provider["value"]


def test_put_settings_upserts_and_returns_setting(client: TestClient, repo):
    response = client.put("/api/settings", headers=AUTH, json={"key": "ui.theme", "value": '"dark"'})
    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None  # validation landed; stub retired
    body = response.json()
    assert body == {"key": "ui.theme", "value": '"dark"'}

    # The write is real: GET now sees it.
    response = client.get("/api/settings", headers=AUTH)
    assert {"key": "ui.theme", "value": '"dark"'} in response.json()["settings"]


def test_put_settings_invalid_body_422(client: TestClient):
    response = client.put("/api/settings", headers=AUTH, json={"key": "only-key"})
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# PUT /api/settings — key allowlist + JSON validation (Agent C)
# ---------------------------------------------------------------------------


def test_put_settings_unknown_key_422(client: TestClient):
    response = client.put(
        "/api/settings", headers=AUTH, json={"key": "not.a.key", "value": "1"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "unknown settings key: not.a.key"


def test_put_settings_invalid_json_422(client: TestClient):
    response = client.put(
        "/api/settings", headers=AUTH, json={"key": "ui.theme", "value": "dark"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "settings value must be valid JSON"


@pytest.mark.parametrize(
    ("key", "value", "expected_fragment"),
    [
        ("ui.theme", '"neon"', "ui.theme"),
        ("ui.theme", "3", "ui.theme"),
        ("ui.notifications", '"true"', "ui.notifications"),  # string, not boolean
        ("ui.notifications", "1", "ui.notifications"),
        ("export.default_format", '"DOCX"', "export.default_format"),
        ("export.default_format", '"epub"', "export.default_format"),  # case-sensitive enum
        ("export.default_content_mode", '"INVALID_MODE"', "export.default_content_mode"),
        ("summarizer.parallel_lanes", "0", "summarizer.parallel_lanes"),
        ("summarizer.parallel_lanes", "51", "summarizer.parallel_lanes"),
        ("summarizer.parallel_lanes", "true", "summarizer.parallel_lanes"),
        ("summarizer.parallel_lanes", '"3"', "summarizer.parallel_lanes"),
    ],
)
def test_put_settings_rejects_wrong_values(client: TestClient, key, value, expected_fragment):
    response = client.put("/api/settings", headers=AUTH, json={"key": key, "value": value})
    assert response.status_code == 422
    assert expected_fragment in response.json()["detail"]


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("export.default_format", '"EPUB"'),
        ("export.default_format", '"PDF"'),
        ("export.default_format", '"TXT"'),
        ("export.default_content_mode", '"SUMMARY"'),
        ("export.default_content_mode", '"ORIGINAL"'),
        ("ui.theme", '"dark"'),
        ("ui.theme", '"light"'),
        ("ui.notifications", "true"),
        ("ui.notifications", "false"),
        ("summarizer.parallel_lanes", "3"),
        ("summarizer.parallel_lanes", "50"),
    ],
)
def test_put_settings_accepts_valid_values(client: TestClient, key, value):
    response = client.put("/api/settings", headers=AUTH, json={"key": key, "value": value})
    assert response.status_code == 200
    assert response.json() == {"key": key, "value": value}


def test_put_settings_prompt_template_roundtrip(client: TestClient, repo):
    """Phase 2-C: the summary-style preset key accepts template names only."""
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.prompt_template", "value": '"detailed_prose"'},
    )
    assert response.status_code == 200
    assert response.json() == {"key": "summarizer.prompt_template", "value": '"detailed_prose"'}
    stored = repo.get_setting("summarizer.prompt_template")
    assert stored is not None
    assert stored.value == '"detailed_prose"'


def test_put_settings_prompt_template_rejects_unknown_name(client: TestClient):
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.prompt_template", "value": '"concise"'},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "summarizer.prompt_template" in detail
    assert "detailed_prose" in detail  # valid names are listed in the detail


def test_put_settings_valid_provider_config_roundtrip(client: TestClient, repo):
    seeded = repo.get_setting("summarizer.provider")
    assert seeded is not None  # the schema seeds a valid default config
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.provider", "value": seeded.value},
    )
    assert response.status_code == 200
    assert response.json() == {"key": "summarizer.provider", "value": seeded.value}


_VALID_PROVIDER = {
    "name": "my-chat",
    "url": "https://chat.example.org",
    "selectors": {"input": "textarea", "send_button": "#send", "response_container": ".reply"},
    "timing": {
        "min_interval_seconds": 15,
        "cooldown_calls": 5,
        "cooldown_seconds": 120,
        "daily_quota": 30,
        "response_stability_polls": 3,
    },
}


@pytest.mark.parametrize(
    ("mutation", "expected_fragment"),
    [
        (lambda c: c.pop("selectors"), '"selectors"'),
        (lambda c: c.pop("timing"), '"timing"'),
        (lambda c: c.pop("name"), '"name"'),
        (lambda c: c.update(name=""), '"name"'),
        (lambda c: c.update(url=None), '"url"'),
        (lambda c: c["selectors"].update(input=""), '"input"'),
        (lambda c: c["selectors"].update(send_button=42), '"send_button"'),
        (lambda c: c["selectors"].pop("response_container"), '"response_container"'),
        (lambda c: c["timing"].update(daily_quota="40"), '"daily_quota"'),
        (lambda c: c["timing"].pop("response_stability_polls"), '"response_stability_polls"'),
        (lambda c: c["timing"].update(cooldown_calls=True), '"cooldown_calls"'),
    ],
)
def test_put_settings_provider_config_validation_422(client: TestClient, repo, mutation, expected_fragment):
    import copy
    import json as jsonlib

    config = copy.deepcopy(_VALID_PROVIDER)
    mutation(config)
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.provider", "value": jsonlib.dumps(config)},
    )
    assert response.status_code == 422
    assert expected_fragment in response.json()["detail"]


def test_put_settings_provider_preserves_stored_id_and_provenance(client: TestClient, repo):
    """Saving Settings with a payload that lacks "id" (the form rebuilds only
    name/url/selectors/timing) must not wipe the applied preset identity —
    the per-provider prompt-preset mapping keys off it."""
    import copy
    import json as jsonlib

    stored_cfg = copy.deepcopy(_VALID_PROVIDER)
    stored_cfg["id"] = "gemini"
    repo.set_setting("summarizer.provider", jsonlib.dumps(stored_cfg, indent=2))
    repo.set_setting("summarizer.provider_id", jsonlib.dumps("gemini"))

    payload_cfg = copy.deepcopy(_VALID_PROVIDER)  # no "id", like the Settings form
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "summarizer.provider", "value": jsonlib.dumps(payload_cfg)},
    )
    assert response.status_code == 200
    stored_after = jsonlib.loads(repo.get_setting("summarizer.provider").value)
    assert stored_after["id"] == "gemini"
    assert stored_after["name"] == payload_cfg["name"]
    provenance = jsonlib.loads(repo.get_setting("summarizer.provider_id").value)
    assert provenance == "gemini"


def test_put_settings_provider_rejects_non_object_value(client: TestClient):
    response = client.put(
        "/api/settings", headers=AUTH, json={"key": "summarizer.provider", "value": '"just a string"'}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "summarizer.provider must be a JSON object"


# ---------------------------------------------------------------------------
# GET /api/summarizer/provider-check — quick doctor (Agent C, additive)
# ---------------------------------------------------------------------------


def test_provider_check_returns_both_checks_with_seeded_config(client: TestClient):
    response = client.get("/api/summarizer/provider-check", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    # 200 ALWAYS — failing checks are reported, not thrown.
    assert isinstance(body["ok"], bool)
    assert body["url"] == "https://user-ai-site.example.com"  # seeded config
    assert body["checked_at"]
    names = [check["name"] for check in body["checks"]]
    assert names == ["config", "url_reachable"]
    config_check = body["checks"][0]
    assert config_check["ok"] is True  # the seeded config is valid
    assert "user-custom-chat" in config_check["detail"]
    # url_reachable probe ran (the seeded domain is a placeholder — either
    # outcome is a correct report; it must simply be present with a detail).
    assert body["checks"][1]["detail"]


def test_provider_check_reports_config_error_not_http_error(client: TestClient, repo):
    repo.set_setting(
        "summarizer.provider",
        '{"name":"broken","url":"https://x.example.org","selectors":{},"timing":{}}',
    )
    response = client.get("/api/summarizer/provider-check", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    config_check = body["checks"][0]
    assert config_check["name"] == "config" and config_check["ok"] is False
    assert '"input"' in config_check["detail"]
    # No URL check possible without a valid config...
    url_check = body["checks"][1]
    assert url_check["name"] == "url_reachable" and url_check["ok"] is False
    assert body["url"] is None


# ---------------------------------------------------------------------------
# Shutdown
# ---------------------------------------------------------------------------


def test_shutdown_acks_without_server_state(client: TestClient):
    # app.state.server is intentionally unset by the conftest app fixture.
    response = client.post("/api/shutdown", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "detail": "shutdown requested"}
    assert response.headers.get("X-Stub") is None


def test_shutdown_sets_should_exit_when_server_present(app):
    from fastapi.testclient import TestClient

    class FakeServer:
        def __init__(self) -> None:
            self.should_exit = False

    fake = FakeServer()
    app.state.server = fake
    try:
        client = TestClient(app)
        response = client.post("/api/shutdown", headers=AUTH)
        assert response.status_code == 200
        assert fake.should_exit is True
    finally:
        del app.state.server


# ---------------------------------------------------------------------------
# DELETE /api/novels/{id} — REAL cascade delete (Phase 4-B)
# ---------------------------------------------------------------------------


def test_delete_novel_cascade_report(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="DeleteMe")
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    repo.update_chapter_summary(novel.id, 1, "delete me summary")
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.DONE)
    repo.append_job_log(job.id, JobLogLevel.INFO, "job started")
    repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, "/nowhere/x.epub")
    repo.upsert_glossary_term(novel.id, "Term A", definition="gloss")

    response = client.delete(f"/api/novels/{novel.id}", headers=AUTH)

    assert response.status_code == 200
    assert response.headers.get("X-Stub") is None
    assert response.json() == {
        "novel_id": novel.id,
        "chapters": 3,
        "jobs": 1,
        "job_logs": 1,
        "exports": 1,
        "glossary_terms": 1,
        "reading_progress": 0,
        "reader_annotations": 0,
    }
    assert repo.get_novel(novel.id) is None
    assert repo.get_chapters(novel.id) == []
    assert repo.get_job(job.id) is None
    assert repo.list_exports(job.id) == []
    assert repo.get_glossary(novel.id) == []
    assert repo.list_novels() == []


def test_delete_novel_unknown_id_404(client: TestClient):
    response = client.delete("/api/novels/999999", headers=AUTH)
    assert response.status_code == 404
    assert "novel 999999 not found" in response.json()["detail"]


def test_delete_novel_with_non_terminal_job_409(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="StillBusy")
    repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)  # QUEUED — non-terminal

    response = client.delete(f"/api/novels/{novel.id}", headers=AUTH)

    assert response.status_code == 409
    assert "non-terminal jobs" in response.json()["detail"]
    # The novel survives: the 409 is a refusal, not a partial delete.
    assert repo.get_novel(novel.id) is not None


def test_delete_novel_terminal_jobs_are_deleted_with_the_novel(client: TestClient, repo):
    novel = _seed_novel_with_chapters(repo, title="FinishedJobs")
    job = repo.create_job(novel.id, 1, 3, OutputMode.ORIGINAL)
    repo.update_job_status(job.id, JobStatus.CANCELLED)

    response = client.delete(f"/api/novels/{novel.id}", headers=AUTH)

    assert response.status_code == 200
    assert response.json()["jobs"] == 1
    assert repo.get_novel(novel.id) is None


# ---------------------------------------------------------------------------
# Export location (export.directory) + format options (export.format_options)
# ---------------------------------------------------------------------------


def test_put_settings_export_directory_roundtrip(client: TestClient, repo):
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "export.directory", "value": '"D:/NovelExports"'},
    )
    assert response.status_code == 200
    stored = repo.get_setting("export.directory")
    assert stored is not None and stored.value == '"D:/NovelExports"'


def test_put_settings_export_directory_rejects_non_string(client: TestClient):
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "export.directory", "value": "42"},
    )
    assert response.status_code == 422
    assert "export.directory" in response.json()["detail"]


def test_put_settings_format_options_roundtrip(client: TestClient, repo):
    payload = {
        "epub": {"include_cover": False, "toc": None, "drop_cap": True},
        "pdf": {"page_size": "Letter", "include_page_numbers": False},
        "txt": {"separator": "===="},
    }
    payload["epub"].pop("toc")
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={"key": "export.format_options", "value": json.dumps(payload)},
    )
    assert response.status_code == 200
    stored = repo.get_setting("export.format_options")
    assert stored is not None
    decoded = json.loads(stored.value)
    assert decoded["epub"]["include_cover"] is False
    assert decoded["epub"]["drop_cap"] is True
    assert decoded["pdf"]["page_size"] == "Letter"
    assert decoded["txt"]["separator"] == "===="
    # Values are stored verbatim; defaults are merged at LOAD time
    # (exporter.options.load_format_options), not on save.


def test_put_settings_format_options_rejects_bad_sections(client: TestClient):
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={
            "key": "export.format_options",
            "value": json.dumps({"epub": {"sections": ["toc", "toc", "chapters"]}}),
        },
    )
    assert response.status_code == 422
    assert "sections" in response.json()["detail"]


def test_put_settings_format_options_rejects_unknown_block(client: TestClient):
    response = client.put(
        "/api/settings",
        headers=AUTH,
        json={
            "key": "export.format_options",
            "value": json.dumps({"mobi": {}}),
        },
    )
    assert response.status_code == 422
    assert "mobi" in response.json()["detail"]


def test_create_export_uses_custom_export_directory(client: TestClient, repo, tmp_path):
    novel = _seed_novel_with_chapters(repo, title="CustomDir")
    for index in range(1, 4):
        repo.update_chapter_summary(
            novel.id,
            index,
            summary_text=f"Summary {index}",
            status=SummaryStatus.SUMMARIZED,
        )
    job = repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)
    repo.update_job_status(job.id, JobStatus.DONE)
    target = tmp_path / "custom-exports"
    repo.set_setting("export.directory", json.dumps(str(target)))

    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": job.id, "format": "TXT", "content_mode": "SUMMARY"},
    )
    assert response.status_code == 200
    file_path = response.json()["export"]["file_path"]
    assert str(target).lower() in file_path.lower()
    assert Path(file_path).is_file()


def test_system_paths_reports_export_dir(client: TestClient, repo, tmp_path):
    response = client.get("/api/system/paths", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["is_custom"] is False
    assert Path(body["export_dir"]) == Path(body["default_export_dir"])

    custom = tmp_path / "elsewhere"
    repo.set_setting("export.directory", json.dumps(str(custom)))
    body = client.get("/api/system/paths", headers=AUTH).json()
    assert body["is_custom"] is True
    assert body["export_dir"] == str(custom)


def test_system_open_path_reveals_existing_dir(client: TestClient, tmp_path, monkeypatch):
    opened: list[Path] = []
    monkeypatch.setattr(
        "routers.api._open_in_file_explorer", lambda path: opened.append(path)
    )
    response = client.post(
        "/api/system/open-path", headers=AUTH, json={"path": str(tmp_path)}
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert opened == [tmp_path]


def test_system_open_path_404_for_missing_path(client: TestClient, tmp_path):
    response = client.post(
        "/api/system/open-path",
        headers=AUTH,
        json={"path": str(tmp_path / "does-not-exist")},
    )
    assert response.status_code == 404

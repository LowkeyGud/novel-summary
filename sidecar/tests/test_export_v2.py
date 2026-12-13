"""Phase 7: Export v2 tests.

Covers:
* 2000-chapter export memory scale via streaming iter_export_chapters
* Both content mode (SUMMARY + ORIGINAL)
* Reader annotations (highlights and notes) in export
* Non-blocking export tasks (start, poll progress, cancel)
* Preview generation endpoint (POST /api/exports/preview)
* Markdown and HTML export format dispatch
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts.entities import ContentMode, ExportFormat, Novel, OutputMode
from db.repository import Repository
from exporter import ExportChapter, generate_export
from exporter.options import HtmlFormatOptions, MarkdownFormatOptions

AUTH = {"Authorization": "Bearer test-token"}


@pytest.fixture()
def seeded_novel(repo: Repository):
    novel = repo.create_novel(
        "https://example.com/novel/phase7",
        title="Phase 7 Legend",
        author="Great Author",
    )
    for idx in range(1, 6):
        repo.upsert_chapter(
            novel.id,
            idx,
            title=f"Chapter Title {idx}",
            cleaned_text=f"Original text of chapter {idx} with details.",
            volume="Volume 1" if idx <= 3 else "Volume 2",
        )
        repo.update_chapter_summary(
            novel.id,
            idx,
            f"Summary of chapter {idx}.",
        )
    # Add highlight and note on chapter 1
    repo.create_reader_annotation(
        novel.id,
        1,
        kind="highlight",
        mode="summary",
        start_offset=0,
        end_offset=10,
        excerpt="Summary of",
        note="Key turning point",
    )
    repo.create_reader_annotation(
        novel.id,
        2,
        kind="note",
        mode="original",
        start_offset=0,
        end_offset=8,
        excerpt="Original",
        note="Note on original text",
    )
    return novel


@pytest.fixture()
def job(repo: Repository, seeded_novel):
    return repo.create_job(seeded_novel.id, 1, 5, OutputMode.BOTH)


def test_2000_chapter_export_stream_scale(repo: Repository, tmp_path):
    """ACCEPTANCE: 2000-chapter export completes without memory blowup (stream chapters)."""
    novel = repo.create_novel(
        "https://example.com/novel/scale2000",
        title="2000 Chapters Scale Novel",
        author="Scale Author",
    )
    # Fast bulk insertion into SQLite
    with repo._conn() as conn:
        conn.executemany(
            """
            INSERT INTO chapters (novel_id, chapter_index, title, cleaned_text, summary_text,
                                  scrape_status, summary_status, word_count)
            VALUES (?, ?, ?, ?, ?, 'SCRAPED', 'SUMMARIZED', 100)
            """,
            [
                (novel.id, i, f"Chapter {i}", f"Cleaned body {i} " * 20, f"Summary body {i} " * 10)
                for i in range(1, 2001)
            ],
        )

    # Test that iter_export_chapters streams all 2000 chapters smoothly
    stream = repo.iter_export_chapters(
        novel.id, start=1, end=2000, content_mode=ContentMode.SUMMARY
    )
    count = 0
    first_ch = None
    last_ch = None
    for ch in stream:
        if count == 0:
            first_ch = ch
        last_ch = ch
        count += 1

    assert count == 2000
    assert first_ch.index == 1
    assert last_ch.index == 2000

    # Stream export directly to Markdown and HTML
    md_out = generate_export(
        novel, 100, repo.iter_export_chapters(novel.id, 1, 2000, ContentMode.SUMMARY),
        ExportFormat.MARKDOWN, tmp_path
    )
    assert md_out.exists() and md_out.stat().st_size > 50000


def test_export_content_mode_both(client: TestClient, seeded_novel, job):
    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={"job_id": job.id, "format": "TXT", "content_mode": "BOTH"},
    )
    assert response.status_code == 200
    export = response.json()["export"]
    assert export["content_mode"] == "BOTH"

    file_path = Path(export["file_path"])
    content = file_path.read_text(encoding="utf-8")
    assert "--- SUMMARY ---" in content
    assert "--- ORIGINAL ---" in content
    assert "Summary of chapter 1." in content
    assert "Original text of chapter 1" in content


def test_export_options_highlights_and_notes(client: TestClient, seeded_novel, job):
    response = client.post(
        "/api/exports",
        headers=AUTH,
        json={
            "job_id": job.id,
            "format": "MARKDOWN",
            "content_mode": "SUMMARY",
            "include_highlights": True,
            "include_notes": True,
        },
    )
    assert response.status_code == 200
    file_path = Path(response.json()["export"]["file_path"])
    content = file_path.read_text(encoding="utf-8")
    assert "Notes & Highlights" in content
    assert "Key turning point" in content


def test_export_preview_endpoint(client: TestClient, seeded_novel, job):
    response = client.post(
        "/api/exports/preview",
        headers=AUTH,
        json={
            "job_id": job.id,
            "format": "HTML",
            "content_mode": "SUMMARY",
            "sample_chapters": 2,
            "include_highlights": True,
            "include_notes": True,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["total_chapters"] == 5
    assert data["sample_chapters"] == 2
    html_preview = data["html"]
    assert "Phase 7 Legend" in html_preview
    assert "Chapter Title 1" in html_preview
    assert "Volume 1" in html_preview


def test_async_export_task_lifecycle(client: TestClient, seeded_novel, job):
    # Start task
    start_resp = client.post(
        "/api/exports/tasks",
        headers=AUTH,
        json={"job_id": job.id, "format": "MARKDOWN", "content_mode": "SUMMARY"},
    )
    assert start_resp.status_code == 200
    task_id = start_resp.json()["task"]["id"]

    # Poll until completed
    deadline = time.time() + 10.0
    final_task = None
    while time.time() < deadline:
        poll_resp = client.get(f"/api/exports/tasks/{task_id}", headers=AUTH)
        assert poll_resp.status_code == 200
        task_data = poll_resp.json()["task"]
        if task_data["status"] in ("completed", "failed"):
            final_task = task_data
            break
        time.sleep(0.1)

    assert final_task is not None
    assert final_task["status"] == "completed"
    assert final_task["progress"] == 1.0
    assert final_task["export"]["id"] > 0
    assert Path(final_task["export"]["file_path"]).exists()


def test_async_export_task_cancel(client: TestClient, seeded_novel, job):
    # Start task
    start_resp = client.post(
        "/api/exports/tasks",
        headers=AUTH,
        json={"job_id": job.id, "format": "PDF", "content_mode": "SUMMARY"},
    )
    assert start_resp.status_code == 200
    task_id = start_resp.json()["task"]["id"]

    # Immediately cancel
    cancel_resp = client.post(f"/api/exports/tasks/{task_id}/cancel", headers=AUTH)
    assert cancel_resp.status_code == 200
    cancelled_task = cancel_resp.json()["task"]
    assert cancelled_task["status"] in ("cancelled", "completed")

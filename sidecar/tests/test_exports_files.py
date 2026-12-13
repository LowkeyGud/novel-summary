"""Tests for the export list + file-serving endpoints (Phase 2 Agent B, B2)
and the exporter-level file_server helpers they sit on.

Covers:
* GET /api/exports — per-job and library-wide listing (newest first), each
  row enriched into the contract's ExportFile model (file_name, size_bytes,
  content_type, exists) from REAL generated artifacts,
* GET /api/exports/{id}/file — EPUB/PDF/TXT bytes with the correct
  Content-Type and Content-Disposition attachment header (zip/PDF magic
  asserted on the streamed bytes),
* 404 semantics — unknown job, unknown export, missing-on-disk file, and
  PATH TRAVERSAL (a row whose stored path escapes <db dir>/exports answers
  404 WITHOUT leaking the absolute path),
* LIST resilience — a deleted artifact is exists=False, never a list failure,
* auth — both endpoints sit behind the bearer-token gate,
* file_server unit edges — outside-exports-dir reason, unknown format.

Artifacts are generated for real via ``exporter.generate_export`` (like
test_exporter.py); PDF generation needs the GTK runtime, so run with
``NOVEL_SUMMARY_GTK_BIN`` pointing at the .gtk3/bin directory when the
repo-local runtime is not installed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts.entities import ContentMode, Export, ExportFormat, OutputMode
from exporter import ExportChapter, generate_export
from exporter.file_server import ExportFileUnavailable, build_export_file, resolve_export_file

AUTH = {"Authorization": "Bearer test-token"}

NOVEL_TITLE = "Rebirth of the Ledger"
NOVEL_AUTHOR = "Anon"
# Chapter texts contain no digits (mirrors test_exporter.py).
CHAPTERS = {
    1: ("The Beginning", "Lin Feng wakes in a broken world.\n\nHe finds a rusted ledger that whispers names."),
    2: ("The Iron Gate", "The gate groans open at dusk.\n\nBeyond it waits a courtyard of stone statues."),
    3: ("The Long Road", "The road north is patient.\n\nStatues follow him when the moon is out."),
}


# ---------------------------------------------------------------------------
# Fixtures — real novel/chapters/jobs, real generated artifacts
# ---------------------------------------------------------------------------


@pytest.fixture()
def novel(repo):
    """Novel with three fully scraped + summarized chapters."""
    created = repo.create_novel(
        "https://example.com/novel/export-files", title=NOVEL_TITLE, author=NOVEL_AUTHOR
    )
    for idx, (title, body) in CHAPTERS.items():
        repo.upsert_chapter(created.id, idx, title=title, cleaned_text=f"original text for chapter {idx}")
        repo.update_chapter_summary(created.id, idx, body)
    return created


@pytest.fixture()
def job(repo, novel):
    return repo.create_job(novel.id, 1, 3, OutputMode.SUMMARY)


@pytest.fixture()
def job2(repo, novel):
    """A second job so the unfiltered listing spans several jobs."""
    return repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)


@pytest.fixture()
def exports_root(db_path: Path) -> Path:
    """``<db dir>/exports`` — the same derivation the routers use."""
    return db_path.parent / "exports"


@pytest.fixture()
def export_chapters() -> list[ExportChapter]:
    return [
        ExportChapter(index=idx, title=title, body=body)
        for idx, (title, body) in CHAPTERS.items()
    ]


@pytest.fixture()
def seeded(repo, novel, job, job2, export_chapters, exports_root):
    """Generate REAL EPUB/PDF/TXT artifacts and persist their export rows.

    Insert order (drives the newest-first assertions): job's EPUB, PDF, TXT,
    then job2's TXT.
    """
    epub_path = generate_export(novel, job.id, export_chapters, ExportFormat.EPUB, exports_root)
    epub_row = repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, str(epub_path))

    pdf_path = generate_export(novel, job.id, export_chapters, ExportFormat.PDF, exports_root)
    pdf_row = repo.create_export(job.id, ExportFormat.PDF, ContentMode.SUMMARY, str(pdf_path))

    txt_path = generate_export(novel, job.id, export_chapters, ExportFormat.TXT, exports_root)
    txt_row = repo.create_export(job.id, ExportFormat.TXT, ContentMode.SUMMARY, str(txt_path))

    txt2_path = generate_export(novel, job2.id, export_chapters, ExportFormat.TXT, exports_root)
    txt2_row = repo.create_export(job2.id, ExportFormat.TXT, ContentMode.SUMMARY, str(txt2_path))

    return {"epub": epub_row, "pdf": pdf_row, "txt": txt_row, "txt2": txt2_row}


# ---------------------------------------------------------------------------
# GET /api/exports — the list endpoint
# ---------------------------------------------------------------------------


def test_list_exports_for_job_newest_first(client: TestClient, seeded, job):
    response = client.get(f"/api/exports?job_id={job.id}", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    items = body["exports"]
    # Persisted EPUB -> PDF -> TXT, so id DESC yields TXT, PDF, EPUB.
    assert [item["format"] for item in items] == ["TXT", "PDF", "EPUB"]

    expected = {
        "EPUB": (".epub", "application/epub+zip"),
        "PDF": (".pdf", "application/pdf"),
        "TXT": (".txt", "text/plain"),
    }
    for item in items:
        suffix, content_type = expected[item["format"]]
        assert item["file_name"].endswith(suffix)
        assert item["size_bytes"] > 0
        assert item["content_type"] == content_type
        assert item["exists"] is True
        assert item["file_path"]


def test_list_exports_without_job_filter_returns_all_across_jobs(client: TestClient, seeded, job, job2):
    response = client.get("/api/exports", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 4
    # Newest first: job2's TXT is the last-inserted row.
    assert [item["format"] for item in body["exports"]] == ["TXT", "TXT", "PDF", "EPUB"]
    assert {item["job_id"] for item in body["exports"]} == {job.id, job2.id}


def test_list_exports_unknown_job_404(client: TestClient):
    response = client.get("/api/exports?job_id=99999", headers=AUTH)
    assert response.status_code == 404
    assert response.json()["detail"] == "job 99999 not found"


def test_list_exports_deleted_file_reports_exists_false(
    client: TestClient, repo, job, exports_root
):
    """A row whose artifact vanished still lists — as exists=False, size None."""
    doomed = exports_root / "doomed.epub"
    exports_root.mkdir(parents=True, exist_ok=True)
    doomed.write_bytes(b"PK doomed")
    row = repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, str(doomed))
    doomed.unlink()

    response = client.get(f"/api/exports?job_id={job.id}", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    item = body["exports"][0]
    assert item["id"] == row.id
    assert item["file_name"] == "doomed.epub"
    assert item["exists"] is False
    assert item["size_bytes"] is None
    assert item["content_type"] == "application/epub+zip"


# ---------------------------------------------------------------------------
# GET /api/exports/{export_id}/file — the file endpoint
# ---------------------------------------------------------------------------


def test_get_export_file_epub_bytes_and_headers(client: TestClient, seeded):
    response = client.get(f"/api/exports/{seeded['epub'].id}/file", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/epub+zip")
    assert response.content[:2] == b"PK"  # EPUB is a zip archive

    disposition = response.headers["content-disposition"]
    assert "attachment" in disposition
    assert Path(seeded["epub"].file_path).name in disposition


def test_get_export_file_pdf_bytes(client: TestClient, seeded):
    response = client.get(f"/api/exports/{seeded['pdf'].id}/file", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content[:4] == b"%PDF"


def test_get_export_file_txt_body(client: TestClient, seeded):
    response = client.get(f"/api/exports/{seeded['txt'].id}/file", headers=AUTH)
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    text = response.content.decode("utf-8")
    assert NOVEL_TITLE in text


def test_get_export_file_unknown_id_404(client: TestClient):
    response = client.get("/api/exports/99999/file", headers=AUTH)
    assert response.status_code == 404
    assert response.json()["detail"] == "export 99999 not found"


def test_get_export_file_missing_on_disk_404(client: TestClient, repo, job, exports_root):
    """Row inside exports_root but no artifact -> 404 'missing on disk'."""
    row = repo.create_export(
        job.id, ExportFormat.EPUB, ContentMode.SUMMARY, str(exports_root / "ghost.epub")
    )
    response = client.get(f"/api/exports/{row.id}/file", headers=AUTH)
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "missing on disk" in detail
    # No filesystem layout leaks even for the in-root case.
    assert str(exports_root) not in detail


def test_get_export_file_path_traversal_404_without_path_leak(
    client: TestClient, repo, job, tmp_path
):
    """A tampered row pointing OUTSIDE <db dir>/exports must never serve.

    The file exists on disk (so only the traversal guard can refuse it) and
    the 404 detail must not contain the absolute path.
    """
    evil = tmp_path / "evil.epub"
    evil.write_bytes(b"PK evil bytes outside exports")
    row = repo.create_export(job.id, ExportFormat.EPUB, ContentMode.SUMMARY, str(evil))

    response = client.get(f"/api/exports/{row.id}/file", headers=AUTH)
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail == "export file is not accessible"
    assert str(evil) not in detail
    assert "evil" not in detail


# ---------------------------------------------------------------------------
# Auth — both endpoints sit behind verify_token
# ---------------------------------------------------------------------------


def test_export_endpoints_require_token(client: TestClient, seeded):
    list_response = client.get("/api/exports")
    assert list_response.status_code == 401
    file_response = client.get(f"/api/exports/{seeded['epub'].id}/file")
    assert file_response.status_code == 401


# ---------------------------------------------------------------------------
# exporter.file_server — unit-level guard edges
# ---------------------------------------------------------------------------


def test_resolve_export_file_rejects_outside_path(tmp_path):
    exports_root = tmp_path / "exports"
    exports_root.mkdir()
    outside = tmp_path / "outside.epub"
    outside.write_bytes(b"PK")

    export = Export(
        id=1,
        job_id=1,
        format=ExportFormat.EPUB,
        content_mode=ContentMode.SUMMARY,
        file_path=str(outside),
        created_at="now",
    )
    with pytest.raises(ExportFileUnavailable) as excinfo:
        resolve_export_file(export, exports_root)
    assert excinfo.value.reason == "outside_exports_dir"


def test_build_export_file_unknown_format_raises(tmp_path):
    """Defence in depth: a format outside the frozen enum is refused.

    ``Export.model_construct`` skips pydantic validation, simulating a row
    smuggled past the ExportFormat enum boundary.
    """
    export = Export.model_construct(
        id=1,
        job_id=1,
        format="DOCX",
        content_mode=ContentMode.SUMMARY,
        file_path=str(tmp_path / "book.docx"),
        created_at="now",
    )
    with pytest.raises(ExportFileUnavailable) as excinfo:
        build_export_file(export, tmp_path)
    assert excinfo.value.reason == "unknown_format"

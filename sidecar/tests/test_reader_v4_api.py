"""HTTP tests for the reader v4 additions that do not need a browser.

Covers the novel editor (PATCH + cover deletion), the reader-initiated
chapter refresh job, and the provider-preset store. Everything here runs
against the real app object with a temporary database; the degraded job
queue used by the test client cannot spawn a runner, so jobs are only
inspected, never executed.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

AUTH = {"Authorization": "Bearer test-token"}


def _seed(repo, *, with_source: bool = True):
    novel = repo.create_novel("https://example.com/novel/v4", title="Reader v4")
    repo.upsert_chapter(
        novel.id,
        1,
        title="The Ford",
        source_url="https://example.com/novel/v4/1" if with_source else None,
        cleaned_text="The hero crossed the river at dawn.",
        word_count=7,
    )
    return novel


# ---------------------------------------------------------------------------
# Launch session
# ---------------------------------------------------------------------------


def test_last_session_is_null_on_a_fresh_database(client: TestClient):
    response = client.get("/api/reader/last", headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"session": None}


# ---------------------------------------------------------------------------
# Novel editing
# ---------------------------------------------------------------------------


def test_patch_novel_updates_title_and_author(client: TestClient, repo):
    novel = _seed(repo)

    response = client.patch(
        f"/api/novels/{novel.id}",
        headers=AUTH,
        json={"title": "  New Title  ", "author": "Someone"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == "New Title"
    assert body["author"] == "Someone"
    assert repo.get_novel(novel.id).title == "New Title"


def test_patch_novel_clears_author_when_empty(client: TestClient, repo):
    novel = _seed(repo)
    repo.update_novel(novel.id, author="Temp")

    response = client.patch(
        f"/api/novels/{novel.id}", headers=AUTH, json={"author": "   "}
    )

    assert response.status_code == 200
    assert response.json()["author"] is None


def test_patch_novel_rejects_a_non_http_cover(client: TestClient, repo):
    novel = _seed(repo)

    response = client.patch(
        f"/api/novels/{novel.id}",
        headers=AUTH,
        json={"cover_url": "javascript:alert(1)"},
    )

    assert response.status_code == 422


def test_patch_unknown_novel_is_404(client: TestClient):
    response = client.patch("/api/novels/9999", headers=AUTH, json={"title": "x"})
    assert response.status_code == 404


def test_cover_route_is_404_without_a_cover(client: TestClient, repo):
    novel = _seed(repo)
    response = client.get(f"/api/novels/{novel.id}/cover", headers=AUTH)
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Chapter refresh from the reader
# ---------------------------------------------------------------------------


def test_refresh_creates_a_reader_origin_job(client: TestClient, repo):
    novel = _seed(repo)

    response = client.post(
        f"/api/summaries/{novel.id}/1/refresh", headers=AUTH, json={"force": True}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reused"] is False
    job = body["job"]
    assert job["origin"] == "reader"
    assert job["start_chapter_index"] == 1
    assert job["end_chapter_index"] == 1


def test_refresh_reuses_the_active_job(client: TestClient, repo):
    novel = _seed(repo)
    first = client.post(f"/api/summaries/{novel.id}/1/refresh", headers=AUTH, json={})
    assert first.status_code == 200

    second = client.post(f"/api/summaries/{novel.id}/1/refresh", headers=AUTH, json={})

    assert second.status_code == 200
    body = second.json()
    assert body["reused"] is True
    assert body["job"]["id"] == first.json()["job"]["id"]


def test_refresh_of_summarized_chapter_ignores_normal_active_job(client: TestClient, repo):
    """A normal active job would collect-and-skip a SUMMARIZED chapter, so
    reusing it would silently no-op the reader refresh — a fresh forced
    reader job must be queued instead."""
    from contracts.entities import OutputMode

    novel = _seed(repo)
    repo.update_chapter_summary(novel.id, 1, "Existing good summary.")
    normal = repo.create_job(novel.id, 1, 1, OutputMode.SUMMARY)
    assert normal.origin != "reader"

    response = client.post(f"/api/summaries/{novel.id}/1/refresh", headers=AUTH, json={})

    assert response.status_code == 200
    body = response.json()
    assert body["reused"] is False
    assert body["job"]["id"] != normal.id
    assert body["job"]["origin"] == "reader"


def test_refresh_chapter_without_source_url_is_422(client: TestClient, repo):
    novel = _seed(repo, with_source=False)

    response = client.post(f"/api/summaries/{novel.id}/1/refresh", headers=AUTH, json={})

    assert response.status_code == 422


def test_refresh_unknown_chapter_is_404(client: TestClient, repo):
    novel = _seed(repo)
    response = client.post(f"/api/summaries/{novel.id}/9/refresh", headers=AUTH, json={})
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# Provider presets
# ---------------------------------------------------------------------------


def test_builtin_presets_are_listed_with_their_verification_state(client: TestClient):
    response = client.get("/api/summarizer/presets", headers=AUTH)

    assert response.status_code == 200
    presets = {preset["id"]: preset for preset in response.json()["presets"]}
    assert "chatgpt" in presets
    assert "duck-ai" in presets
    assert "gemini" in presets
    assert presets["chatgpt"]["verified"] is True
    # Duck.ai's and Gemini's DOM is unverified on purpose — the UI shows a
    # warning badge for both.
    assert presets["duck-ai"]["verified"] is False
    assert presets["gemini"]["verified"] is False
    assert presets["gemini"]["url"] == "https://gemini.google.com/app"


def test_applying_a_preset_writes_the_provider_row(client: TestClient, repo):
    response = client.post("/api/summarizer/presets/chatgpt/apply", headers=AUTH)

    assert response.status_code == 200
    provider = repo.get_setting("summarizer.provider")
    assert provider is not None
    config = json.loads(provider.value)
    assert "chatgpt.com" in config["url"]
    assert config["selectors"]["input"]

    listed = client.get("/api/summarizer/presets", headers=AUTH).json()
    assert listed["applied_id"] == "chatgpt"
    assert next(p for p in listed["presets"] if p["id"] == "chatgpt")["applied"] is True


def test_applying_an_unknown_preset_is_404(client: TestClient):
    response = client.post("/api/summarizer/presets/nope/apply", headers=AUTH)
    assert response.status_code == 404


def test_builtin_presets_cannot_be_deleted(client: TestClient):
    response = client.delete("/api/summarizer/presets/chatgpt", headers=AUTH)
    assert response.status_code == 409


def test_saving_a_preset_with_a_bad_id_is_422(client: TestClient, repo):
    # Snapshotting requires an applied config first, but the id check runs
    # before that lookup so no config is needed to prove the validation.
    response = client.post(
        "/api/summarizer/presets",
        headers=AUTH,
        json={"id": "Not Valid!", "name": "Nope"},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Selected-chapter scraping (request validation only — no network)
# ---------------------------------------------------------------------------


def test_scrape_request_rejects_an_empty_chapter_index_list(client: TestClient, repo):
    novel = _seed(repo)
    response = client.post(
        "/api/scrape",
        headers=AUTH,
        json={"novel_id": novel.id, "chapter_indexes": []},
    )
    assert response.status_code == 422

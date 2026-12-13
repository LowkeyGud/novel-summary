"""Tests for novel detail overhaul endpoints (stars, notes, scratchpad, defaults, health, sessions, export/import, updates)."""

from __future__ import annotations

from fastapi.testclient import TestClient

AUTH = {"Authorization": "Bearer test-token"}


def _seed(repo) -> tuple[int, list[int]]:
    novel = repo.create_novel("https://example.com/novel/features", title="Test Novel")
    c1 = repo.upsert_chapter(novel.id, 1, "Chapter 1: Start", "https://example.com/1")
    c2 = repo.upsert_chapter(novel.id, 2, "Chapter 2: Middle", "https://example.com/2")
    # Gap at 3, duplicate title at 4
    c4 = repo.upsert_chapter(novel.id, 4, "Chapter 2: Middle", "https://example.com/4")
    return novel.id, [c1.id, c2.id, c4.id]


def test_star_and_notes(client: TestClient, repo):
    _, cids = _seed(repo)
    res = client.patch(f"/api/chapters/{cids[0]}/star", json={"is_starred": True}, headers=AUTH)
    assert res.status_code == 200
    assert res.json()["is_starred"] is True

    res = client.patch(f"/api/chapters/{cids[0]}/notes", json={"notes": "Important twist"}, headers=AUTH)
    assert res.status_code == 200
    assert res.json()["notes"] == "Important twist"


def test_scratchpad_and_defaults(client: TestClient, repo):
    novel_id, _ = _seed(repo)
    res = client.patch(
        f"/api/novels/{novel_id}/scratchpad",
        json={"story_so_far": "# Arc 1\nHero leaves village."},
        headers=AUTH,
    )
    assert res.status_code == 200
    assert "Arc 1" in res.json()["story_so_far"]

    res = client.patch(
        f"/api/novels/{novel_id}/defaults",
        json={"default_preset_id": "concise", "default_language": "en", "default_lanes": 2},
        headers=AUTH,
    )
    assert res.status_code == 200
    assert res.json()["default_lanes"] == 2
    # Per-novel preset removed: accepted but ignored, always stored NULL.
    assert res.json()["default_preset_id"] is None


def test_health_report_detects_gap_and_duplicate(client: TestClient, repo):
    novel_id, _ = _seed(repo)
    res = client.get(f"/api/novels/{novel_id}/health", headers=AUTH)
    assert res.status_code == 200
    data = res.json()
    assert 3 in data["missing_numbers"]
    assert len(data["duplicate_titles"]) == 1
    assert data["duplicate_titles"][0]["chapter_index"] == 4


def test_reading_sessions_and_export_import(client: TestClient, repo):
    novel_id, cids = _seed(repo)
    res = client.post(
        f"/api/novels/{novel_id}/reading-sessions",
        json={"chapter_id": cids[0], "duration_seconds": 120, "words_read": 1500},
        headers=AUTH,
    )
    assert res.status_code == 200

    res = client.get(f"/api/novels/{novel_id}/reading-sessions", headers=AUTH)
    assert res.status_code == 200
    assert len(res.json()) == 1

    client.patch(f"/api/chapters/{cids[0]}/star", json={"is_starred": True}, headers=AUTH)
    exp = client.get(f"/api/novels/{novel_id}/export-state", headers=AUTH)
    assert exp.status_code == 200
    payload = exp.json()
    assert len(payload["chapters"]) == 1
    assert payload["chapters"][0]["is_starred"] is True

    imp = client.post(f"/api/novels/{novel_id}/import-state", json=payload, headers=AUTH)
    assert imp.status_code == 200
    assert imp.json()["updated_chapters"] == 1


def test_library_updates(client: TestClient, repo):
    _seed(repo)
    res = client.get("/api/library/updates", headers=AUTH)
    assert res.status_code == 200
    assert len(res.json()) >= 1
    assert res.json()[0]["unread_chapters"] == 3

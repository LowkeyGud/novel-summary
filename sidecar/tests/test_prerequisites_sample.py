"""Tests for Phase 9 prerequisites and sample novel endpoints."""
from fastapi.testclient import TestClient


def test_system_prerequisites_endpoint(client: TestClient, auth_headers: dict):
    resp = client.get("/api/system/prerequisites", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert "browser" in data
    assert "webview2" in data
    assert "overall_ok" in data
    assert isinstance(data["browser"]["available"], bool)
    assert isinstance(data["webview2"]["available"], bool)
    assert isinstance(data["overall_ok"], bool)
    assert "message" in data["browser"]
    assert "message" in data["webview2"]


def test_create_sample_novel_endpoint(client: TestClient, auth_headers: dict):
    # First creation
    resp = client.post("/api/novels/sample", headers=auth_headers)
    assert resp.status_code == 201
    data = resp.json()
    assert data["title"] == "The Ledger of Drowned Ships"
    assert data["chapter_count"] == 8
    novel_id = data["novel_id"]

    # Verify chapters exist
    detail_resp = client.get(f"/api/novels/{novel_id}", headers=auth_headers)
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert len(detail["chapters"]) == 8
    assert detail["chapters"][0]["title"] == "Chapter 1: The Flooded Archive"
    assert detail["chapters"][0]["word_count"] > 50

    # Verify summary exists
    summary_resp = client.get(f"/api/summaries/{novel_id}/1", headers=auth_headers)
    assert summary_resp.status_code == 200
    summary = summary_resp.json()
    assert "Chapter 1:" in summary["summary_text"]
    assert "<strong>Overview.</strong>" in summary["summary_html"]

    # Second call is idempotent
    resp2 = client.post("/api/novels/sample", headers=auth_headers)
    assert resp2.status_code == 201
    data2 = resp2.json()
    assert data2["novel_id"] == novel_id
    assert data2["chapter_count"] == 8

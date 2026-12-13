"""Tests for collections/shelves, library metadata (tags, status), reorder, and covers."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

AUTH = {"Authorization": "Bearer test-token"}


def _create_sample_png() -> bytes:
    """Creates a tiny 10x10 in-memory PNG."""
    buf = io.BytesIO()
    img = Image.new("RGB", (10, 10), color=(255, 0, 0))
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_collections_crud_and_counts(client: TestClient, repo):
    # 1. Create collection
    resp = client.post("/api/collections", json={"name": "Favorites", "description": "Top tier books"}, headers=AUTH)
    assert resp.status_code == 200
    col = resp.json()
    assert col["name"] == "Favorites"
    assert col["description"] == "Top tier books"
    assert col["novel_count"] == 0
    col_id = col["id"]

    # 2. Duplicate name returns 409
    resp_dup = client.post("/api/collections", json={"name": "Favorites"}, headers=AUTH)
    assert resp_dup.status_code == 409

    # 3. Create second collection
    resp2 = client.post("/api/collections", json={"name": "To Read Later"}, headers=AUTH)
    assert resp2.status_code == 200
    col2_id = resp2.json()["id"]

    # 4. List collections
    list_resp = client.get("/api/collections", headers=AUTH)
    assert list_resp.status_code == 200
    names = [c["name"] for c in list_resp.json()["collections"]]
    assert "Favorites" in names and "To Read Later" in names

    # 5. Assign a novel to both collections
    novel = repo.create_novel("https://example.com/novel/shelf1", title="Shelf Novel 1")
    assign_resp = client.put(f"/api/novels/{novel.id}/collections", json={"collection_ids": [col_id, col2_id]}, headers=AUTH)
    assert assign_resp.status_code == 200

    # Verify counts in list_collections
    list_resp2 = client.get("/api/collections", headers=AUTH)
    cols = {c["id"]: c["novel_count"] for c in list_resp2.json()["collections"]}
    assert cols[col_id] == 1
    assert cols[col2_id] == 1

    # Verify novel in list_novels includes collection IDs
    novels = repo.list_novels()
    n_match = next(n for n in novels if n.id == novel.id)
    assert set(n_match.collections) == {col_id, col2_id}

    # 6. Update collection
    patch_resp = client.patch(f"/api/collections/{col_id}", json={"name": "All-Time Favorites"}, headers=AUTH)
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "All-Time Favorites"

    # 7. Delete collection
    del_resp = client.delete(f"/api/collections/{col2_id}", headers=AUTH)
    assert del_resp.status_code == 200
    assert del_resp.json()["ok"] is True


def test_novel_status_tags_and_reorder(client: TestClient, repo):
    novel_a = repo.create_novel("https://example.com/novel/ord-a", title="Novel A")
    novel_b = repo.create_novel("https://example.com/novel/ord-b", title="Novel B")

    # Update status and tags
    patch_resp = client.patch(
        f"/api/novels/{novel_a.id}",
        json={"status": "completed", "tags": ["cultivation", "action"]},
        headers=AUTH,
    )
    assert patch_resp.status_code == 200

    novels = repo.list_novels()
    na = next(n for n in novels if n.id == novel_a.id)
    assert na.status == "completed"
    assert "cultivation" in na.tags and "action" in na.tags

    # Reorder novels
    reorder_resp = client.put("/api/novels/reorder", json={"novel_ids": [novel_b.id, novel_a.id]}, headers=AUTH)
    assert reorder_resp.status_code == 200

    # Ordered list should now return Novel B first
    novels_ordered = repo.list_novels()
    assert novels_ordered[0].id == novel_b.id
    assert novels_ordered[1].id == novel_a.id


def test_upload_manual_cover_file(client: TestClient, repo, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    novel = repo.create_novel("https://example.com/novel/manual-cover", title="Cover Test Novel")

    png_bytes = _create_sample_png()
    files = {"file": ("my_cover.png", png_bytes, "image/png")}

    resp = client.post(f"/api/novels/{novel.id}/cover", files=files, headers=AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert body["novel_id"] == novel.id
    assert body["cover_path"].endswith(".png")

    # Stored file should exist
    assert Path(body["cover_path"]).is_file()

    # Get cover endpoint returns image
    get_resp = client.get(f"/api/novels/{novel.id}/cover", headers=AUTH)
    assert get_resp.status_code == 200
    assert get_resp.headers["content-type"] == "image/png"
    assert len(get_resp.content) == len(png_bytes)

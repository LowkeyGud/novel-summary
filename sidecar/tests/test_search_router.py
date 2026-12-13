"""HTTP contract tests for GET /api/search (Phase 2 Agent B, B1).

Exercises the real route as served by the shared app from ``sidecar/main.py``
(the search router is registered FIRST in ``routers/__init__.py``, so these
tests also prove the Phase 2-B route — not the interim copy in
``routers/api.py`` — is the one answering). Mirrors the repository-level
search tests in ``test_repository.py`` over the wire.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

AUTH = {"Authorization": "Bearer test-token"}


def _seed_dragon_library(repo):
    """Two novels; novel A has a chapter mentioning a dragon (title,
    cleaned text and summary), like test_repository.py's searchable_library."""
    novel_a = repo.create_novel("https://example.com/novel/fts-a", title="Dragon Lore")
    novel_b = repo.create_novel("https://example.com/novel/fts-b", title="Sea Tales")
    repo.upsert_chapter(
        novel_a.id, 1, title="The Dragon Arrives", cleaned_text="A crimson dragon circled the tower."
    )
    repo.update_chapter_summary(novel_a.id, 1, "A crimson dragon attacks the coastal tower.")
    return novel_a, novel_b


# ---------------------------------------------------------------------------
# Scored hits + <mark> highlighting
# ---------------------------------------------------------------------------


def test_search_returns_marked_snippet_title_and_score(client: TestClient, repo):
    novel_a, _ = _seed_dragon_library(repo)
    response = client.get("/api/search", params={"q": "dragon"}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "dragon"
    assert body["novel_id"] is None
    assert len(body["results"]) == 1
    hit = body["results"][0]
    assert hit["chapter_id"] > 0
    assert hit["novel_id"] == novel_a.id
    assert hit["chapter_index"] == 1
    assert hit["chapter_title"] == "The Dragon Arrives"  # populated from chapters.title
    assert "<mark>" in hit["snippet"] and "</mark>" in hit["snippet"]
    assert "dragon" in hit["snippet"].lower()
    assert isinstance(hit["score"], float) and hit["score"] > 0.0


# ---------------------------------------------------------------------------
# Novel filter
# ---------------------------------------------------------------------------


def test_search_novel_filter_restricts_hits(client: TestClient, repo):
    novel_a, novel_b = _seed_dragon_library(repo)

    response = client.get(
        "/api/search", params={"q": "dragon", "novel_id": novel_a.id}, headers=AUTH
    )
    assert response.status_code == 200
    body = response.json()
    assert body["novel_id"] == novel_a.id
    assert [hit["novel_id"] for hit in body["results"]] == [novel_a.id]

    # Novel B has no dragon — the filter matches nothing.
    response = client.get(
        "/api/search", params={"q": "dragon", "novel_id": novel_b.id}, headers=AUTH
    )
    assert response.status_code == 200
    assert response.json()["results"] == []

    # Without the filter the hit is found again.
    response = client.get("/api/search", params={"q": "dragon"}, headers=AUTH)
    assert response.status_code == 200
    assert len(response.json()["results"]) == 1


def test_search_unknown_novel_id_returns_empty_200(client: TestClient, repo):
    """A well-formed but nonexistent novel_id filters everything out (200,
    empty list) — not a 404 (the filter is a narrowing, not a resource)."""
    _seed_dragon_library(repo)
    response = client.get(
        "/api/search", params={"q": "dragon", "novel_id": 999999}, headers=AUTH
    )
    assert response.status_code == 200
    body = response.json()
    assert body["novel_id"] == 999999
    assert body["results"] == []


# ---------------------------------------------------------------------------
# Score ordering
# ---------------------------------------------------------------------------


def test_search_orders_by_score_desc(client: TestClient, repo):
    """Equal-length documents: more term occurrences -> higher score, best
    first (mirrors test_repository.py::test_search_orders_by_score_desc)."""
    novel = repo.create_novel("https://example.com/novel/rank", title="Ranked")
    repo.upsert_chapter(novel.id, 1, cleaned_text="alpha beta gamma delta")
    repo.upsert_chapter(novel.id, 2, cleaned_text="alpha alpha beta gamma")

    response = client.get("/api/search", params={"q": "alpha"}, headers=AUTH)
    assert response.status_code == 200
    hits = response.json()["results"]
    assert [hit["chapter_index"] for hit in hits] == [2, 1]
    assert hits[0]["score"] > hits[1]["score"] > 0.0


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


def test_search_default_limit_is_20(client: TestClient, repo):
    """25 matching chapters, no limit param -> exactly 20 hits (Phase 2-B
    debounce-friendly default; the interim route returned up to 50)."""
    novel = repo.create_novel("https://example.com/novel/limit", title="Limit")
    for idx in range(1, 26):
        repo.upsert_chapter(novel.id, idx, cleaned_text=f"token filler {idx}")

    response = client.get("/api/search", params={"q": "token"}, headers=AUTH)
    assert response.status_code == 200
    assert len(response.json()["results"]) == 20


def test_search_limit_bounds(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/bounds", title="Bounds")
    repo.upsert_chapter(novel.id, 1, cleaned_text="token text")

    over = client.get("/api/search", params={"q": "token", "limit": 51}, headers=AUTH)
    assert over.status_code == 422  # le=50 (was le=200 on the interim route)

    at_max = client.get("/api/search", params={"q": "token", "limit": 50}, headers=AUTH)
    assert at_max.status_code == 200
    body = at_max.json()
    assert body["query"] == "token"
    assert len(body["results"]) == 1


# ---------------------------------------------------------------------------
# Short-query guard (<2 characters never hits FTS5)
# ---------------------------------------------------------------------------


def test_search_single_character_returns_empty_200(client: TestClient, repo):
    """Even though the index contains the standalone token "a", the 1-char
    query short-circuits to an empty result list (no FTS round trip)."""
    novel = repo.create_novel("https://example.com/novel/short", title="Short")
    repo.upsert_chapter(novel.id, 1, cleaned_text="a b c d")

    response = client.get("/api/search", params={"q": "a"}, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"query": "a", "novel_id": None, "results": []}


def test_search_two_characters_runs_the_real_search(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/twochar", title="TwoChar")
    repo.upsert_chapter(novel.id, 1, cleaned_text="ab cd ef")

    response = client.get("/api/search", params={"q": "ab"}, headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["query"] == "ab"
    assert len(body["results"]) == 1
    assert body["results"][0]["novel_id"] == novel.id
    assert body["results"][0]["chapter_index"] == 1


# ---------------------------------------------------------------------------
# Malformed queries + auth
# ---------------------------------------------------------------------------


def test_search_malformed_fts5_query_returns_empty_200(client: TestClient, repo):
    _seed_dragon_library(repo)
    response = client.get("/api/search", params={"q": '"unbalanced'}, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["results"] == []


def test_search_requires_bearer_token(client: TestClient):
    response = client.get("/api/search", params={"q": "dragon"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid bearer token"


def test_search_with_chapter_range_filter(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/range", title="Range Novel")
    for i in range(1, 10):
        repo.upsert_chapter(novel.id, i, cleaned_text=f"Chapter {i} containing crystal core")

    # Range 3..5 should match chapters 3, 4, 5 only
    resp = client.get(
        "/api/search",
        params={"q": "crystal core", "novel_id": novel.id, "start_chapter": 3, "end_chapter": 5},
        headers=AUTH,
    )
    assert resp.status_code == 200
    indices = [h["chapter_index"] for h in resp.json()["results"]]
    assert set(indices) == {3, 4, 5}


def test_search_with_summary_only_filter(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/summary-only", title="Summary Only")
    # Chapter 1: keyword only in cleaned_text
    repo.upsert_chapter(novel.id, 1, cleaned_text="Ancient phoenix awakens in the mountain.")
    repo.update_chapter_summary(novel.id, 1, "The mountain shakes.")
    # Chapter 2: keyword in summary_text
    repo.upsert_chapter(novel.id, 2, cleaned_text="Fire and smoke billow.")
    repo.update_chapter_summary(novel.id, 2, "An ancient phoenix appears above.")

    # Without summary_only=True: matches both
    resp_all = client.get("/api/search", params={"q": "phoenix", "novel_id": novel.id}, headers=AUTH)
    assert len(resp_all.json()["results"]) == 2

    # With summary_only=True: matches only chapter 2
    resp_sum = client.get(
        "/api/search",
        params={"q": "phoenix", "novel_id": novel.id, "summary_only": True},
        headers=AUTH,
    )
    assert resp_sum.status_code == 200
    results = resp_sum.json()["results"]
    assert len(results) == 1
    assert results[0]["chapter_index"] == 2


def test_search_includes_notes_and_highlights(client: TestClient, repo):
    novel = repo.create_novel("https://example.com/novel/annots", title="Annot Novel")
    repo.upsert_chapter(novel.id, 1, cleaned_text="Quiet village life.")
    repo.update_chapter_summary(novel.id, 1, "Daily routine.")
    repo.create_reader_annotation(
        novel.id,
        1,
        kind="highlight",
        mode="original",
        excerpt="a hidden runic obsidian seal beneath the well",
        note="crucial plot point",
    )

    resp = client.get("/api/search", params={"q": "obsidian seal", "novel_id": novel.id}, headers=AUTH)
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert len(results) == 1
    hit = results[0]
    assert hit["match_type"] == "highlight"
    assert "<mark>" in hit["snippet"]

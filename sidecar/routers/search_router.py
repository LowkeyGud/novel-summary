"""GET /api/search — scored full-text search (Phase 2 Agent B, B1).

The real upgrade of the Phase 0 REAL-LITE search endpoint. The repository
layer (``Repository.search_chapters``) already returns bm25-ranked
``SearchResult`` models; this router adds the Phase 2-B HTTP behaviour on
top:

* every hit carries ``score`` — the negated FTS5 ``bm25()`` rank, so HIGHER
  is a BETTER match — and hits arrive score-ordered (best first);
* ``limit`` defaults to 20 with a hard maximum of 50 (the interim route in
  ``routers/api.py`` used default=50/le=200 — this module's tighter bounds
  match ``contracts/api-v1.yaml`` and keep the debounce-heavy search UI
  cheap);
* a query shorter than 2 characters (after stripping) returns 200 with an
  empty result list WITHOUT hitting FTS5 at all — a single character is not
  worth a round trip, and the UI debounces on top of this guard.

This route SUPERSEDES the interim ``GET /api/search`` in
``routers/api.py``: this module is registered FIRST in
``routers/__init__.py`` (before ``routers.api``), so FastAPI matches this
route definition and the interim copy below it never serves.
"""

from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Depends, Query

from contracts.entities import SearchResponse

from db.repository import Repository

from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


@router.get("/search", response_model=SearchResponse, tags=["search"])
def search_chapters(
    q: str = Query(..., min_length=1, description="FTS5 MATCH expression"),
    novel_id: Optional[int] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    start_chapter: Optional[int] = Query(default=None),
    end_chapter: Optional[int] = Query(default=None),
    summary_only: bool = Query(default=False),
    include_annotations: bool = Query(default=True),
    repo: Repository = Depends(get_repo),
) -> SearchResponse:
    """REAL (Phase 6): score-ranked FTS5 search with filters and timing stats.

    Supports global search (Ctrl+K) with filters (novel, chapter range, summary-only).
    Hits carry neg-bm25 ranking and <mark> snippets.
    """
    # Debounce-friendly guard: 0- or 1-character queries never reach FTS5.
    if len(q.strip()) < 2:
        return SearchResponse(query=q, novel_id=novel_id, results=[])
    start_t = time.perf_counter()
    hits = repo.search_chapters(
        q,
        novel_id=novel_id,
        limit=limit,
        start_chapter=start_chapter,
        end_chapter=end_chapter,
        summary_only=summary_only,
        include_annotations=include_annotations,
    )
    duration_ms = round((time.perf_counter() - start_t) * 1000.0, 2)
    return SearchResponse(query=q, novel_id=novel_id, results=hits)

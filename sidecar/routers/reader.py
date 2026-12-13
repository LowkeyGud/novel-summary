"""Reader feature routes (v3, additive) — the in-app reader's data surface.

Three groups, all behind the shared bearer-token dependency:

* **Chapter content** — ``GET /api/chapters/{novel_id}/{chapter_index}``
  serves the ORIGINAL pane: the scraped ``cleaned_text`` of one chapter
  (404 for unknown chapters AND for chapters that never finished scraping —
  the reader shows its friendly empty state either way).

* **Reading progress** — ``GET /api/reader/progress/{novel_id}`` lists every
  stored pane position (plus the most recent one, for "continue where you
  left off"); ``PUT`` upserts one (chapter, mode) position with the scroll
  fraction. Positions are independent per reading mode (schema v3).

* **Annotations** — bookmarks / highlights / notes CRUD. Highlights and
  anchored notes carry character offsets into the pane's PLAIN text plus the
  verbatim excerpt; the reader re-anchors them by matching the excerpt.

Routes live in their own module (like ``search_router``) so the shared
``routers/api.py`` stays untouched; registration order in
``routers/__init__.py`` makes ``/api/chapters/...`` answer before any future
conflicting route could.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from contracts.entities import (
    ChapterContentResponse,
    CreateReaderAnnotationRequest,
    ReaderAnnotation,
    ReaderAnnotationListResponse,
    ReaderLastSession,
    ReaderLastSessionResponse,
    ReaderProgressResponse,
    UpdateReaderAnnotationRequest,
    UpsertReadingProgressRequest,
)
from db.repository import Repository
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


# ---------------------------------------------------------------------------
# Chapter content (Original pane)
# ---------------------------------------------------------------------------


@router.get(
    "/chapters/{novel_id}/{chapter_index}",
    response_model=ChapterContentResponse,
    tags=["reader"],
)
def get_chapter_content(
    novel_id: int,
    chapter_index: int,
    repo: Repository = Depends(get_repo),
) -> ChapterContentResponse:
    """Original scraped text of one chapter (the reader's Original pane).

    404 when the chapter row is missing OR it has no cleaned text yet (never
    scraped / scrape failed): the reader treats both as "original not
    available" and shows its empty state.
    """
    chapter = repo.get_chapter_content(novel_id, chapter_index)
    if chapter is None or not (chapter.cleaned_text or "").strip():
        raise HTTPException(
            status_code=404,
            detail=(
                f"original text of chapter {chapter_index} is not available "
                "(not scraped yet, or the scrape failed)"
            ),
        )
    text = chapter.cleaned_text or ""
    word_count = chapter.word_count or len(text.split())
    return ChapterContentResponse(
        novel_id=novel_id,
        chapter_index=chapter_index,
        title=chapter.title,
        text=text,
        word_count=int(word_count),
    )


# ---------------------------------------------------------------------------
# Reading progress
# ---------------------------------------------------------------------------


@router.get(
    "/reader/last",
    response_model=ReaderLastSessionResponse,
    tags=["reader"],
)
def get_last_session(repo: Repository = Depends(get_repo)) -> ReaderLastSessionResponse:
    """The app's launch destination: the most recently read chapter anywhere.

    Always 200 — ``session: null`` means "never read anything yet" (fresh
    install) and the shell falls back to its local hint and then the
    Library. The query is one indexed-ish ORDER BY over a tiny table.
    """
    row = repo.get_last_session()
    if row is None:
        return ReaderLastSessionResponse(session=None)
    mode = "original" if row.get("reading_mode") == "original" else "summary"
    return ReaderLastSessionResponse(
        session=ReaderLastSession(
            novel_id=int(row["novel_id"]),
            novel_title=str(row["novel_title"]),
            chapter_index=int(row["chapter_index"]),
            reading_mode=mode,
            updated_at=str(row["updated_at"]),
        )
    )


@router.get(
    "/reader/progress/{novel_id}",
    response_model=ReaderProgressResponse,
    tags=["reader"],
)
def get_reading_progress(
    novel_id: int,
    repo: Repository = Depends(get_repo),
) -> ReaderProgressResponse:
    """All stored reading positions of a novel (most recent first) plus the
    most recent one for the "continue where you left off" flow."""
    positions = repo.list_reading_progress(novel_id)
    return ReaderProgressResponse(positions=positions, last=positions[0] if positions else None)


@router.put(
    "/reader/progress/{novel_id}",
    response_model=ReaderProgressResponse,
    tags=["reader"],
)
def put_reading_progress(
    novel_id: int,
    request: UpsertReadingProgressRequest,
    repo: Repository = Depends(get_repo),
) -> ReaderProgressResponse:
    """Upsert one pane's reading position (scroll/page fraction in [0, 1]).

    The position is stored per (chapter, reading mode) — switching between
    summary and original never loses either pane's place. Returns the novel's
    full progress list so the client can refresh its cache in one round trip.
    """
    mode = request.reading_mode if request.reading_mode in ("summary", "original") else "summary"
    repo.upsert_reading_progress(
        novel_id,
        request.chapter_index,
        request.position,
        reading_mode=mode,
    )
    positions = repo.list_reading_progress(novel_id)
    return ReaderProgressResponse(positions=positions, last=positions[0] if positions else None)


# ---------------------------------------------------------------------------
# Annotations — bookmarks / highlights / notes
# ---------------------------------------------------------------------------


class AnnotationDeleteResponse(BaseModel):
    """Body of DELETE /api/reader/annotations/{annotation_id}."""

    deleted: bool = Field(description="True when a row was removed")


@router.get(
    "/reader/annotations",
    response_model=ReaderAnnotationListResponse,
    tags=["reader"],
)
def list_reader_annotations(
    novel_id: int,
    chapter_index: Optional[int] = None,
    repo: Repository = Depends(get_repo),
) -> ReaderAnnotationListResponse:
    """Saved annotations of a novel (optionally scoped to one chapter),
    ordered by chapter then anchor position — the reader collection's data."""
    return ReaderAnnotationListResponse(
        annotations=repo.list_reader_annotations(novel_id, chapter_index)
    )


@router.post(
    "/reader/annotations",
    response_model=ReaderAnnotation,
    tags=["reader"],
    status_code=201,
)
def create_reader_annotation(
    request: CreateReaderAnnotationRequest,
    repo: Repository = Depends(get_repo),
) -> ReaderAnnotation:
    """Save one bookmark / highlight / note.

    Anchored kinds (highlight, note-with-selection) carry ``start_offset``/
    ``end_offset`` into the pane's plain text plus the verbatim ``excerpt``;
    bookmarks (and chapter-level notes) carry ``position`` instead. The
    chapter row must exist (the reader only annotates chapters it opened).
    """
    chapter = repo.get_chapter_content(request.novel_id, request.chapter_index)
    if chapter is None:
        raise HTTPException(
            status_code=404,
            detail=f"chapter {request.chapter_index} of novel {request.novel_id} not found",
        )
    if request.kind == "highlight":
        if request.start_offset is None or request.end_offset is None:
            raise HTTPException(
                status_code=422,
                detail="a highlight needs start_offset and end_offset",
            )
        if request.end_offset <= request.start_offset:
            raise HTTPException(
                status_code=422,
                detail="highlight end_offset must be greater than start_offset",
            )
    return repo.create_reader_annotation(
        request.novel_id,
        request.chapter_index,
        request.kind,
        mode=request.mode,
        color=request.color,
        start_offset=request.start_offset,
        end_offset=request.end_offset,
        excerpt=request.excerpt,
        note=request.note,
        position=request.position,
    )


@router.put(
    "/reader/annotations/{annotation_id}",
    response_model=ReaderAnnotation,
    tags=["reader"],
)
def update_reader_annotation(
    annotation_id: int,
    request: UpdateReaderAnnotationRequest,
    repo: Repository = Depends(get_repo),
) -> ReaderAnnotation:
    """Edit one annotation's color (highlights) or note text. 404 unknown id."""
    updated = repo.update_reader_annotation(
        annotation_id, color=request.color, note=request.note
    )
    if updated is None:
        raise HTTPException(status_code=404, detail=f"annotation {annotation_id} not found")
    return updated


@router.delete(
    "/reader/annotations/{annotation_id}",
    response_model=AnnotationDeleteResponse,
    tags=["reader"],
)
def delete_reader_annotation(
    annotation_id: int,
    repo: Repository = Depends(get_repo),
) -> AnnotationDeleteResponse:
    """Remove one annotation. 200 with ``deleted: false`` for an unknown id —
    deleting twice is a no-op ack, matching the control endpoints' style."""
    return AnnotationDeleteResponse(deleted=repo.delete_reader_annotation(annotation_id))

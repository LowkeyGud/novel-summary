"""Novel detail overhaul endpoints: stars, notes, scratchpad, defaults, health, sessions, state export/import, library updates."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException

from contracts.entities import (
    ChapterNotesRequest,
    ChapterStarRequest,
    LibraryUpdateEntry,
    NovelDefaultsRequest,
    NovelHealthIssue,
    NovelHealthReport,
    NovelReadingStateChapter,
    NovelReadingStateExport,
    NovelReadingStateImportResponse,
    NovelScratchpadRequest,
    ReadingSession,
    ReadingSessionCreateRequest,
)
from db.repository import Repository
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.patch("/chapters/{chapter_id}/star")
def set_chapter_star(
    chapter_id: int,
    body: ChapterStarRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    with repo._conn() as conn:
        cur = conn.execute(
            "UPDATE chapters SET is_starred = ? WHERE id = ?",
            (1 if body.is_starred else 0, chapter_id),
        )
        conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Chapter not found")
    return {"chapter_id": chapter_id, "is_starred": body.is_starred}


@router.patch("/chapters/{chapter_id}/notes")
def set_chapter_notes(
    chapter_id: int,
    body: ChapterNotesRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    with repo._conn() as conn:
        cur = conn.execute(
            "UPDATE chapters SET notes = ? WHERE id = ?",
            (body.notes, chapter_id),
        )
        conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Chapter not found")
    return {"chapter_id": chapter_id, "notes": body.notes}


@router.patch("/novels/{novel_id}/scratchpad")
def set_novel_scratchpad(
    novel_id: int,
    body: NovelScratchpadRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    with repo._conn() as conn:
        cur = conn.execute(
            "UPDATE novels SET story_so_far = ?, updated_at = ? WHERE id = ?",
            (body.story_so_far, _utc_now(), novel_id),
        )
        conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Novel not found")
    return {"novel_id": novel_id, "story_so_far": body.story_so_far}


@router.patch("/novels/{novel_id}/defaults")
def set_novel_defaults(
    novel_id: int,
    body: NovelDefaultsRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    # default_preset_id is accepted but ignored (Settings → Providers is the
    # only prompt-preset control); always stored NULL so no stale per-novel
    # value can shadow the provider assignment.
    with repo._conn() as conn:
        cur = conn.execute(
            """
            UPDATE novels
            SET default_preset_id = NULL, default_language = ?, default_lanes = ?, updated_at = ?
            WHERE id = ?
            """,
            (body.default_language, body.default_lanes, _utc_now(), novel_id),
        )
        conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Novel not found")
    return {
        "novel_id": novel_id,
        "default_preset_id": None,
        "default_language": body.default_language,
        "default_lanes": body.default_lanes,
    }


@router.get("/novels/{novel_id}/health", response_model=NovelHealthReport)
def get_novel_health(
    novel_id: int,
    repo: Repository = Depends(get_repo),
) -> NovelHealthReport:
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail="Novel not found")

    with repo._conn() as conn:
        rows = conn.execute(
            """
            SELECT id, chapter_index, title, word_count, scrape_status, quality_flag
            FROM chapters
            WHERE novel_id = ?
            ORDER BY chapter_index ASC
            """,
            (novel_id,),
        ).fetchall()

    indices = [int(r["chapter_index"]) for r in rows]
    missing_numbers: List[int] = []
    if indices:
        present = set(indices)
        for idx in range(indices[0], indices[-1] + 1):
            if idx not in present:
                missing_numbers.append(idx)

    seen_titles: dict[str, int] = {}
    duplicate_titles: List[NovelHealthIssue] = []
    short_chapters: List[NovelHealthIssue] = []
    quality_flagged: List[NovelHealthIssue] = []

    for r in rows:
        cid = int(r["id"])
        cidx = int(r["chapter_index"])
        title = r["title"]
        if title:
            norm = title.strip().lower()
            if norm in seen_titles:
                duplicate_titles.append(
                    NovelHealthIssue(
                        chapter_id=cid,
                        chapter_index=cidx,
                        title=title,
                        reason=f"Duplicate of chapter {seen_titles[norm]}",
                    )
                )
            else:
                seen_titles[norm] = cidx

        wc = r["word_count"]
        if r["scrape_status"] == "scraped" and wc is not None and int(wc) < 50:
            short_chapters.append(
                NovelHealthIssue(
                    chapter_id=cid,
                    chapter_index=cidx,
                    title=title,
                    reason=f"Only {wc} words",
                )
            )

        qflag = r["quality_flag"]
        if qflag:
            quality_flagged.append(
                NovelHealthIssue(
                    chapter_id=cid,
                    chapter_index=cidx,
                    title=title,
                    reason=str(qflag),
                )
            )

    return NovelHealthReport(
        novel_id=novel_id,
        missing_numbers=missing_numbers,
        duplicate_titles=duplicate_titles,
        short_chapters=short_chapters,
        quality_flagged=quality_flagged,
    )


@router.get("/novels/{novel_id}/reading-sessions", response_model=List[ReadingSession])
def list_reading_sessions(
    novel_id: int,
    repo: Repository = Depends(get_repo),
) -> List[ReadingSession]:
    with repo._conn() as conn:
        rows = conn.execute(
            """
            SELECT id, novel_id, chapter_id, started_at, duration_seconds, words_read
            FROM reading_sessions
            WHERE novel_id = ?
            ORDER BY started_at DESC
            LIMIT 100
            """,
            (novel_id,),
        ).fetchall()
    return [
        ReadingSession(
            id=str(r["id"]),
            novel_id=int(r["novel_id"]),
            chapter_id=int(r["chapter_id"]),
            started_at=str(r["started_at"]),
            duration_seconds=int(r["duration_seconds"]),
            words_read=int(r["words_read"]),
        )
        for r in rows
    ]


@router.post("/novels/{novel_id}/reading-sessions", response_model=ReadingSession)
def create_reading_session(
    novel_id: int,
    body: ReadingSessionCreateRequest,
    repo: Repository = Depends(get_repo),
) -> ReadingSession:
    sid = str(uuid.uuid4())
    now = _utc_now()
    with repo._conn() as conn:
        conn.execute(
            """
            INSERT INTO reading_sessions (id, novel_id, chapter_id, started_at, duration_seconds, words_read)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (sid, novel_id, body.chapter_id, now, body.duration_seconds, body.words_read),
        )
        conn.execute(
            "UPDATE novels SET last_read_chapter_id = ?, updated_at = ? WHERE id = ?",
            (body.chapter_id, now, novel_id),
        )
        conn.commit()
    return ReadingSession(
        id=sid,
        novel_id=novel_id,
        chapter_id=body.chapter_id,
        started_at=now,
        duration_seconds=body.duration_seconds,
        words_read=body.words_read,
    )


@router.get("/novels/{novel_id}/export-state", response_model=NovelReadingStateExport)
def export_novel_reading_state(
    novel_id: int,
    repo: Repository = Depends(get_repo),
) -> NovelReadingStateExport:
    with repo._conn() as conn:
        novel_row = conn.execute(
            "SELECT id, title, story_so_far, last_read_chapter_id FROM novels WHERE id = ?",
            (novel_id,),
        ).fetchone()
        if novel_row is None:
            raise HTTPException(status_code=404, detail="Novel not found")

        chap_rows = conn.execute(
            """
            SELECT chapter_index, is_read, read_at, is_starred, notes
            FROM chapters
            WHERE novel_id = ? AND (is_read = 1 OR is_starred = 1 OR notes IS NOT NULL)
            ORDER BY chapter_index ASC
            """,
            (novel_id,),
        ).fetchall()

    return NovelReadingStateExport(
        version=1,
        novel_id=novel_id,
        novel_title=str(novel_row["title"]),
        exported_at=_utc_now(),
        story_so_far=novel_row["story_so_far"],
        last_read_chapter_id=novel_row["last_read_chapter_id"],
        chapters=[
            NovelReadingStateChapter(
                chapter_index=int(r["chapter_index"]),
                is_read=bool(r["is_read"]),
                read_at=r["read_at"],
                is_starred=bool(r["is_starred"]),
                notes=r["notes"],
            )
            for r in chap_rows
        ],
    )


@router.post("/novels/{novel_id}/import-state", response_model=NovelReadingStateImportResponse)
def import_novel_reading_state(
    novel_id: int,
    body: NovelReadingStateExport,
    repo: Repository = Depends(get_repo),
) -> NovelReadingStateImportResponse:
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail="Novel not found")

    updated = 0
    with repo._conn() as conn:
        for ch in body.chapters:
            cur = conn.execute(
                """
                UPDATE chapters
                SET is_read = ?, read_at = ?, is_starred = ?, notes = ?
                WHERE novel_id = ? AND chapter_index = ?
                """,
                (
                    1 if ch.is_read else 0,
                    ch.read_at,
                    1 if ch.is_starred else 0,
                    ch.notes,
                    novel_id,
                    ch.chapter_index,
                ),
            )
            updated += cur.rowcount

        story_updated = False
        if body.story_so_far is not None:
            conn.execute(
                "UPDATE novels SET story_so_far = ?, updated_at = ? WHERE id = ?",
                (body.story_so_far, _utc_now(), novel_id),
            )
            story_updated = True
        conn.commit()

    return NovelReadingStateImportResponse(
        novel_id=novel_id,
        updated_chapters=updated,
        story_so_far_updated=story_updated,
    )


@router.get("/library/updates", response_model=List[LibraryUpdateEntry])
def get_library_updates(
    repo: Repository = Depends(get_repo),
) -> List[LibraryUpdateEntry]:
    with repo._conn() as conn:
        rows = conn.execute(
            """
            SELECT
                n.id AS novel_id,
                n.title AS title,
                n.updated_at AS updated_at,
                COUNT(c.id) AS total_chapters,
                SUM(CASE WHEN c.is_read = 0 THEN 1 ELSE 0 END) AS unread_chapters,
                SUM(CASE WHEN c.summary_status != 'summarized' THEN 1 ELSE 0 END) AS unsummarized_chapters
            FROM novels n
            LEFT JOIN chapters c ON c.novel_id = n.id
            GROUP BY n.id
            HAVING unread_chapters > 0 OR unsummarized_chapters > 0
            ORDER BY n.updated_at DESC
            """
        ).fetchall()
    return [
        LibraryUpdateEntry(
            novel_id=int(r["novel_id"]),
            title=str(r["title"]),
            total_chapters=int(r["total_chapters"] or 0),
            unread_chapters=int(r["unread_chapters"] or 0),
            unsummarized_chapters=int(r["unsummarized_chapters"] or 0),
            updated_at=str(r["updated_at"]),
        )
        for r in rows
    ]

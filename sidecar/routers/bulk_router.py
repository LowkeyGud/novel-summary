"""Bulk chapter actions endpoint (Phase 6)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from contracts.entities import (
    BulkChapterActionRequest,
    BulkChapterActionResponse,
    BulkChapterActionType,
    JobLogLevel,
    MarkChaptersReadResponse,
    MarkPreviousRequest,
    MarkRangeRequest,
    OutputMode,
)
from db.repository import Repository
from jobs.queue import JobQueue
from jobs.snapshot import resolve_job_snapshot
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


def _get_queue(request: Request, repo: Repository) -> JobQueue:
    queue = getattr(request.app.state, "job_queue", None)
    if queue is not None and getattr(queue, "bound_repo", None) is repo:
        return queue
    return JobQueue(repo)


@router.post("/novels/{novel_id}/chapters/bulk", response_model=BulkChapterActionResponse, tags=["chapters"])
def bulk_chapter_action(
    novel_id: int,
    payload: BulkChapterActionRequest,
    request: Request,
    repo: Repository = Depends(get_repo),
) -> BulkChapterActionResponse:
    """Multi-select chapters to rescrape, resummarize, delete, or mark read/unread."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")

    chapter_indices = sorted(set(payload.chapter_indices))
    if not chapter_indices:
        raise HTTPException(status_code=422, detail="No chapter indices provided")

    action = payload.action
    job_id: Optional[int] = None
    affected_count = len(chapter_indices)
    skipped_count = 0

    if action == BulkChapterActionType.MARK_READ:
        affected_count = repo.mark_chapters_read(novel_id, chapter_indices, is_read=True)

    elif action == BulkChapterActionType.MARK_UNREAD:
        affected_count = repo.mark_chapters_read(novel_id, chapter_indices, is_read=False)

    elif action == BulkChapterActionType.DELETE:
        affected_count = repo.delete_chapters_bulk(novel_id, chapter_indices)

    elif action == BulkChapterActionType.RESCRAPE:
        # Mark selected chapters PENDING for scrape
        placeholders = ", ".join("?" for _ in chapter_indices)
        with repo._conn() as conn:
            conn.execute(
                f"UPDATE chapters SET scrape_status = 'PENDING' WHERE novel_id = ? AND chapter_index IN ({placeholders})",
                (novel_id, *chapter_indices),
            )
        start_idx = min(chapter_indices)
        end_idx = max(chapter_indices)
        snapshot = resolve_job_snapshot(repo, novel_id=novel_id)
        snapshot.chapter_indices = chapter_indices
        job = repo.create_job(
            novel_id,
            start_idx,
            end_idx,
            OutputMode.ORIGINAL,
            origin="bulk_rescrape",
            prompt_preset=snapshot.preset_id,
            config_snapshot=snapshot,
        )
        repo.append_job_log(
            job.id,
            JobLogLevel.INFO,
            f"Bulk rescrape job {job.id} enqueued for chapters {start_idx}-{end_idx}",
        )
        _get_queue(request, repo).enqueue(job.id)
        job_id = job.id

    elif action == BulkChapterActionType.RESUMMARIZE:
        # Skip already-SUMMARIZED chapters (and unknown indices): a good
        # summary must never be re-sent or demoted by this action. The
        # old code flipped every selected row to PENDING here, which
        # defeated the collector's skip guard and, on job failure,
        # destroyed the previous summary. Eligible chapters keep their
        # current status until the runner writes a result.
        eligible: list[int] = []
        for idx in chapter_indices:
            chapter = repo.get_chapter(novel_id, idx)
            if chapter is None or chapter.summary_status == "SUMMARIZED":
                skipped_count += 1
                continue
            eligible.append(idx)
        affected_count = len(eligible)

        if eligible:
            start_idx = min(eligible)
            end_idx = max(eligible)
            snapshot = resolve_job_snapshot(repo, novel_id=novel_id)
            snapshot.chapter_indices = eligible
            job = repo.create_job(
                novel_id,
                start_idx,
                end_idx,
                OutputMode.SUMMARY,
                origin="bulk_resummarize",
                prompt_preset=snapshot.preset_id,
                config_snapshot=snapshot,
            )
            repo.append_job_log(
                job.id,
                JobLogLevel.INFO,
                f"Bulk resummarize job {job.id} enqueued for chapters {start_idx}-{end_idx}"
                + (f" (skipped {skipped_count} already summarized)" if skipped_count else ""),
            )
            _get_queue(request, repo).enqueue(job.id)
            job_id = job.id

    return BulkChapterActionResponse(
        novel_id=novel_id,
        action=action,
        affected_count=affected_count,
        job_id=job_id,
        skipped_count=skipped_count,
    )


@router.post(
    "/novels/{novel_id}/chapters/mark-range",
    response_model=MarkChaptersReadResponse,
    tags=["chapters"],
)
def mark_chapters_range(
    novel_id: int,
    payload: MarkRangeRequest,
    repo: Repository = Depends(get_repo),
) -> MarkChaptersReadResponse:
    """Mark an inclusive range of chapter indices as read or unread in one SQL UPDATE."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")
    affected = repo.mark_chapters_range(
        novel_id, payload.from_index, payload.to_index, is_read=payload.read
    )
    return MarkChaptersReadResponse(
        novel_id=novel_id, affected_count=affected, read=payload.read
    )


@router.post(
    "/novels/{novel_id}/chapters/mark-previous",
    response_model=MarkChaptersReadResponse,
    tags=["chapters"],
)
def mark_chapters_previous(
    novel_id: int,
    payload: MarkPreviousRequest,
    repo: Repository = Depends(get_repo),
) -> MarkChaptersReadResponse:
    """Mark all chapters with chapter_index <= index as read or unread in one SQL UPDATE."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")
    affected = repo.mark_chapters_previous(
        novel_id, payload.index, is_read=payload.read
    )
    return MarkChaptersReadResponse(
        novel_id=novel_id, affected_count=affected, read=payload.read
    )

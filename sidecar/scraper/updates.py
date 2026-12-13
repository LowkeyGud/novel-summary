"""TOC update checker — diff remote TOC against SQLite chapters."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict, List, Optional, Set

from contracts.entities import (
    ChangedChapterInfo,
    CheckChaptersResponse,
    ScrapeStatus,
    SummaryStatus,
    TocEntry,
)
from db.repository import Repository
from scraper.base import ChapterPreview, NovelAdapter
from scraper.registry import resolve

__all__ = ["check_novel_for_updates"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


async def check_novel_for_updates(
    repo: Repository,
    novel_id: int,
    *,
    adapter: Optional[NovelAdapter] = None,
) -> CheckChaptersResponse:
    """Re-fetch a novel's TOC, add new chapters, flag changed ones, and persist count."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise ValueError(f"novel {novel_id} not found")

    active_adapter = adapter if adapter is not None else resolve(novel.source_url)
    remote_toc: List[ChapterPreview] = await active_adapter.fetch_toc(novel.source_url)

    existing_chapters = repo.get_chapters(novel_id)
    by_url: Dict[str, object] = {}
    by_index: Dict[int, object] = {}
    for ch in existing_chapters:
        by_index[ch.chapter_index] = ch
        if ch.source_url:
            by_url[ch.source_url.rstrip("/")] = ch

    remote_urls: Set[str] = {entry.url.rstrip("/") for entry in remote_toc}
    matched_indices: Set[int] = set()
    next_free_index = max((c.chapter_index for c in existing_chapters), default=0) + 1

    new_chapters: List[TocEntry] = []
    changed_chapters: List[ChangedChapterInfo] = []

    for entry in remote_toc:
        url_key = entry.url.rstrip("/")
        if url_key in by_url:
            existing = by_url[url_key]
            matched_indices.add(existing.chapter_index)
            title_changed = bool(entry.title and existing.title and entry.title != existing.title)
            title_added = bool(entry.title and not existing.title)
            volume_changed = entry.volume != existing.volume and entry.volume is not None
            if title_changed:
                repo.update_chapter_toc_entry(
                    novel_id,
                    existing.chapter_index,
                    title=entry.title,
                    volume=entry.volume if entry.volume is not None else existing.volume,
                    toc_changed=True,
                )
                changed_chapters.append(
                    ChangedChapterInfo(
                        chapter_index=existing.chapter_index,
                        old_title=existing.title,
                        new_title=entry.title,
                        old_url=existing.source_url,
                        new_url=entry.url,
                        reason="title_changed",
                    )
                )
            elif title_added or volume_changed:
                repo.update_chapter_toc_entry(
                    novel_id,
                    existing.chapter_index,
                    title=entry.title or existing.title,
                    volume=entry.volume if entry.volume is not None else existing.volume,
                )
            continue

        # Check if same chapter_index exists and its old URL disappeared from remote
        # (indicating an in-place URL replacement rather than an inserted chapter).
        cand = by_index.get(entry.chapter_index)
        if (
            cand is not None
            and cand.chapter_index not in matched_indices
            and cand.source_url
            and cand.source_url.rstrip("/") not in remote_urls
        ):
            matched_indices.add(cand.chapter_index)
            repo.update_chapter_toc_entry(
                novel_id,
                cand.chapter_index,
                title=entry.title or cand.title,
                source_url=entry.url,
                volume=entry.volume if entry.volume is not None else cand.volume,
                toc_changed=True,
            )
            changed_chapters.append(
                ChangedChapterInfo(
                    chapter_index=cand.chapter_index,
                    old_title=cand.title,
                    new_title=entry.title,
                    old_url=cand.source_url,
                    new_url=entry.url,
                    reason="url_changed",
                )
            )
            continue

        # Brand new chapter
        if entry.chapter_index not in by_index:
            target_idx = entry.chapter_index
            if target_idx >= next_free_index:
                next_free_index = target_idx + 1
        else:
            target_idx = next_free_index
            next_free_index += 1

        created = repo.upsert_chapter(
            novel_id,
            target_idx,
            title=entry.title,
            source_url=entry.url,
            volume=entry.volume,
        )
        by_index[target_idx] = created
        by_url[url_key] = created
        new_chapters.append(
            TocEntry(
                chapter_index=target_idx,
                title=entry.title,
                scrape_status=ScrapeStatus.PENDING,
                summary_status=SummaryStatus.PENDING,
                volume=entry.volume,
            )
        )

    checked_at = _now()
    existing_progress = [n for n in repo.list_novels() if n.id == novel_id]
    prior_new = existing_progress[0].new_chapters_count if existing_progress else 0
    total_badge_count = (prior_new + len(new_chapters)) if new_chapters else prior_new
    repo.set_novel_check_result(
        novel_id,
        new_chapters_count=total_badge_count,
        checked_at=checked_at,
    )

    warnings: List[str] = []
    analysis = getattr(active_adapter, "last_toc_analysis", None)
    if analysis is not None:
        warnings = list(analysis.warnings)

    return CheckChaptersResponse(
        novel_id=novel_id,
        total_remote=len(remote_toc),
        added_count=len(new_chapters),
        changed_count=len(changed_chapters),
        new_chapters=new_chapters,
        changed_chapters=changed_chapters,
        warnings=warnings,
        checked_at=checked_at,
    )

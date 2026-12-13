"""EPUB and TXT novel import endpoints (Phase 6)."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from contracts.entities import ImportNovelResponse
from db.repository import Repository
# Round 1 boot-time: the importer (ebooklib chain, ~0.3 s) imports on
# first use, not at boot.
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api/novels/import", dependencies=[Depends(verify_token)])


@router.post("/txt", response_model=ImportNovelResponse, tags=["import"])
async def import_txt(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    author: Optional[str] = Form(default=None),
    repo: Repository = Depends(get_repo),
) -> ImportNovelResponse:
    """Import an existing plain text (.txt) novel file, parsing chapters automatically."""
    from importer import import_txt_novel  # lazy: boot path

    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="The uploaded text file is empty")
    try:
        return import_txt_novel(
            repo,
            data,
            file.filename or "novel.txt",
            title_override=title,
            author_override=author,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to import TXT novel: {exc}") from exc


@router.post("/epub", response_model=ImportNovelResponse, tags=["import"])
async def import_epub(
    file: UploadFile = File(...),
    title: Optional[str] = Form(default=None),
    author: Optional[str] = Form(default=None),
    repo: Repository = Depends(get_repo),
) -> ImportNovelResponse:
    """Import an existing EPUB (.epub) file, parsing chapters, metadata, and cover."""
    data = await file.read()
    if not data:
        raise HTTPException(status_code=422, detail="The uploaded EPUB file is empty")
    try:
        from importer import import_epub_novel  # lazy: boot path

        return import_epub_novel(
            repo,
            data,
            file.filename or "novel.epub",
            title_override=title,
            author_override=author,
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Failed to import EPUB novel: {exc}") from exc

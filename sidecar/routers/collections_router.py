"""Collections, shelves, reorder, and cover management endpoints (Phase 6)."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse

from contracts.entities import (
    Collection,
    CollectionsResponse,
    CoverResponse,
    CreateCollectionRequest,
    ReorderNovelsRequest,
    SetCoverUrlRequest,
    SetNovelCollectionsRequest,
    UpdateCollectionRequest,
)
from db.repository import Repository
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


@router.get("/collections", response_model=CollectionsResponse, tags=["collections"])
def list_collections(repo: Repository = Depends(get_repo)) -> CollectionsResponse:
    """List all user-defined novel shelves/collections with novel counts."""
    return CollectionsResponse(collections=repo.list_collections())


@router.post("/collections", response_model=Collection, tags=["collections"])
def create_collection(
    payload: CreateCollectionRequest, repo: Repository = Depends(get_repo)
) -> Collection:
    """Create a new collection shelf."""
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=422, detail="Collection name must not be empty")
    try:
        return repo.create_collection(name, payload.description)
    except Exception as exc:
        raise HTTPException(status_code=409, detail=f"Collection '{name}' already exists") from exc


@router.patch("/collections/{collection_id}", response_model=Collection, tags=["collections"])
def update_collection(
    collection_id: int,
    payload: UpdateCollectionRequest,
    repo: Repository = Depends(get_repo),
) -> Collection:
    """Update a collection's name, description, or sort order."""
    col = repo.update_collection(
        collection_id,
        name=payload.name,
        description=payload.description,
        sort_order=payload.sort_order,
    )
    if col is None:
        raise HTTPException(status_code=404, detail=f"Collection {collection_id} not found")
    return col


@router.delete("/collections/{collection_id}", tags=["collections"])
def delete_collection(collection_id: int, repo: Repository = Depends(get_repo)) -> dict:
    """Delete a collection shelf."""
    if not repo.delete_collection(collection_id):
        raise HTTPException(status_code=404, detail=f"Collection {collection_id} not found")
    return {"ok": True}


@router.put("/novels/{novel_id}/collections", tags=["collections"])
def set_novel_collections(
    novel_id: int,
    payload: SetNovelCollectionsRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    """Assign a novel to multiple collection shelves."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")
    repo.set_novel_collections(novel_id, payload.collection_ids)
    return {"ok": True}


@router.put("/novels/reorder", tags=["novels"])
def reorder_novels(
    payload: ReorderNovelsRequest,
    repo: Repository = Depends(get_repo),
) -> dict:
    """Reorder library novels by updating sort_order sequentially."""
    repo.reorder_novels(payload.novel_ids)
    return {"ok": True}


@router.post("/novels/{novel_id}/cover", response_model=CoverResponse, tags=["novels"])
async def upload_novel_cover(
    novel_id: int,
    file: UploadFile = File(...),
    repo: Repository = Depends(get_repo),
) -> CoverResponse:
    """Manual upload and storage of a cover image for a novel."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")

    import covers

    data = await file.read()
    try:
        path = covers.save_cover_bytes(data, file.filename or "cover.jpg", novel_id)
    except covers.CoverError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    repo.update_novel(novel_id, cover_path=str(path))
    return CoverResponse(novel_id=novel_id, cover_path=str(path))


@router.post("/novels/{novel_id}/cover/fetch", response_model=CoverResponse, tags=["novels"])
def fetch_novel_cover(
    novel_id: int,
    payload: SetCoverUrlRequest,
    repo: Repository = Depends(get_repo),
) -> CoverResponse:
    """Fetch cover image from a remote URL and store locally."""
    novel = repo.get_novel(novel_id)
    if novel is None:
        raise HTTPException(status_code=404, detail=f"Novel {novel_id} not found")

    import covers

    try:
        path = covers.save_cover(payload.url, novel_id)
    except covers.CoverError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    repo.update_novel(novel_id, cover_path=str(path))
    return CoverResponse(novel_id=novel_id, cover_path=str(path))

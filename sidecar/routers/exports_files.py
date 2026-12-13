"""Export list + file-serving routes (Phase 2 Agent B, B2).

Routes in this file:

* ``GET /api/exports``            — export history (per job or the whole
  library, newest first), each row enriched into the contract's
  ``ExportFile`` model by ``exporter.file_server.build_export_file``.
* ``GET /api/exports/{export_id}/file`` — stream the artifact with the
  proper Content-Type and a Content-Disposition attachment header, guarded
  against path traversal (resolution lives in
  ``exporter.file_server.resolve_export_file``; a non-servable row answers
  404 with the generic message, never the resolved path).

Registered BEFORE ``routers/api`` in ``routers/__init__.py``; the generation
write ``POST /api/exports`` stays in ``routers/api.py`` (it needs the
chapter-selection logic and owns the ``repo.create_export`` insert).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from contracts.entities import ExportListResponse
from db.repository import Repository
from exporter.file_server import (
    CONTENT_TYPES,
    ExportFileUnavailable,
    build_export_file,
    resolve_export_file,
)
from exporter.options import resolve_output_dir
from routers.deps import get_repo, verify_token

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


def _exports_root(request: Request, repo: Repository) -> Path:
    """The directory file-serving reads from.

    Resolved the same way ``POST /api/exports`` (routers/api.py) derives its
    output dir — the ``export.directory`` setting when set, else
    ``<db dir>/exports`` — so rows written to a custom location resolve here
    too. (Rows written under a PREVIOUS location stop resolving after the
    setting changes; they are reported ``exists=False`` and their folder can
    still be revealed via POST /api/system/open-path.)
    """
    return resolve_output_dir(repo, Path(request.app.state.db_path).parent)


@router.get("/exports", response_model=ExportListResponse, tags=["exports"])
def list_exports(
    request: Request,
    job_id: Optional[int] = Query(default=None, ge=1),
    repo: Repository = Depends(get_repo),
) -> ExportListResponse:
    """REAL (Phase 2-B): export history with file-serving metadata.

    With ``job_id``, that job's export history (404 when the job is
    unknown); without it, every export in the library. Newest first
    (``Repository.list_exports`` orders by ``id DESC``). A row whose
    artifact is missing on disk — or whose stored path escapes the exports
    directory — is reported ``exists=False`` rather than failing the list.
    """
    if job_id is not None and repo.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail=f"job {job_id} not found")
    exports_root = _exports_root(request, repo)
    items = [build_export_file(row, exports_root) for row in repo.list_exports(job_id)]
    return ExportListResponse(exports=items, total=len(items))


@router.get("/exports/{export_id}/file", tags=["exports"])
def get_export_file(
    export_id: int, request: Request, repo: Repository = Depends(get_repo)
) -> FileResponse:
    """REAL (Phase 2-B): stream a generated export artifact.

    Path resolution + traversal guard live in ``exporter.file_server``; any
    ``ExportFileUnavailable`` becomes a plain 404 whose detail is the
    exception's generic message — it must never include the resolved path.
    ``FileResponse`` emits the ``Content-Disposition: attachment`` header
    from ``filename=`` (the stored row's basename).
    """
    export = repo.get_export(export_id)
    if export is None:
        raise HTTPException(status_code=404, detail=f"export {export_id} not found")

    try:
        resolved_path = resolve_export_file(export, _exports_root(request, repo))
    except ExportFileUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return FileResponse(
        resolved_path,
        media_type=CONTENT_TYPES[export.format],
        filename=Path(export.file_path).name,
    )

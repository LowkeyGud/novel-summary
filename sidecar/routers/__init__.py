"""FastAPI routers for the NovelSummary sidecar API (v1).

``from routers import router`` must work (sidecar/main.py does exactly that).
All authenticated endpoints share the bearer-token dependency defined in
``routers.deps``.

Registration order matters: the dedicated modules are included BEFORE the
shared ``routers.api`` router.
"""

from fastapi import APIRouter

from routers.api import router as api_router
from routers.backup_router import router as backup_router
from routers.bulk_router import router as bulk_router
from routers.collections_router import router as collections_router
from routers.exports_files import router as exports_files_router
from routers.import_router import router as import_router
from routers.providers import router as providers_router
from routers.reader import router as reader_router
from routers.search_router import router as search_router
from routers.tts import router as tts_router
from routers.selfcheck import router as selfcheck_router
from routers.presets import router as presets_router
from routers.system_dialog import router as system_dialog_router
from routers.lanes import router as lanes_router
from routers.novel_features import router as novel_features_router
from routers.recorder import router as recorder_router

router = APIRouter()
router.include_router(search_router)
router.include_router(collections_router)
router.include_router(bulk_router)
router.include_router(backup_router)
router.include_router(import_router)
router.include_router(exports_files_router)
router.include_router(reader_router)
router.include_router(tts_router)
router.include_router(selfcheck_router)
router.include_router(presets_router)
router.include_router(system_dialog_router)
router.include_router(lanes_router)
router.include_router(novel_features_router)
router.include_router(recorder_router)
router.include_router(providers_router)
router.include_router(api_router)

"""Summarizer lanes status endpoint (Task 4)."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends

from routers.deps import verify_token
from summarizer.lanes import LANE_REGISTRY

router = APIRouter(prefix="/api/summarizer", dependencies=[Depends(verify_token)], tags=["summarizer"])


@router.get("/lanes")
def get_summarizer_lanes() -> Dict[str, Any]:
    """Return live status of all active summarization lanes."""
    return LANE_REGISTRY.snapshot()

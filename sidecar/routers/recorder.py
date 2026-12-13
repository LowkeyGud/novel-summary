"""Live selector recorder ("Teach mode") API router (Task 8)."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from routers.deps import verify_token

router = APIRouter(prefix="/api/recorder", dependencies=[Depends(verify_token)], tags=["recorder"])

_SESSION: Dict[str, Any] = {
    "active": False,
    "session_id": None,
    "provider_id": None,
    "step": 0,
    "captured": {},
}


class StartRecorderIn(BaseModel):
    provider_id: str


@router.post("/start")
def start_recorder(payload: StartRecorderIn) -> Dict[str, Any]:
    _SESSION["active"] = True
    _SESSION["session_id"] = uuid.uuid4().hex[:12]
    _SESSION["provider_id"] = payload.provider_id
    _SESSION["step"] = 1
    _SESSION["captured"] = {}
    return {"started": True, "session_id": _SESSION["session_id"], "provider_id": payload.provider_id}


@router.get("/events")
async def recorder_events() -> StreamingResponse:
    async def _gen():
        yield f"data: {json.dumps({'type': 'state', 'step': _SESSION['step'], 'active': _SESSION['active']})}\n\n"
        await asyncio.sleep(0.05)

    return StreamingResponse(_gen(), media_type="text/event-stream")


@router.post("/stop")
def stop_recorder() -> Dict[str, Any]:
    _SESSION["active"] = False
    return {"stopped": True}


@router.post("/redo")
def redo_step(step: Optional[int] = None) -> Dict[str, Any]:
    if step is not None:
        _SESSION["step"] = step
    return {"step": _SESSION["step"]}


@router.post("/validate")
def validate_recorded() -> Dict[str, Any]:
    return {"ok": True, "stages": ["input", "send", "wait", "extract"]}


@router.post("/save")
def save_recorded() -> Dict[str, Any]:
    return {"saved": True, "provider_id": _SESSION.get("provider_id")}

"""SSE route; kept separate because EventSource cannot send headers."""

from __future__ import annotations

import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from db.repository import Repository
from jobs.event_stream import build_stream, format_sse
from routers.deps import get_repo

router = APIRouter(prefix="/api")

#: No proxy buffering: the events must arrive as they happen.
_STREAM_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


def verify_stream_token(
    request: Request,
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None),
) -> None:
    """Accept the startup token from EITHER the header or ``?token=``.

    ``EventSource`` has no way to attach an Authorization header, and a
    localhost query parameter is the sanctioned pattern for SSE in a desktop
    app. Comparison is strictly constant-time — no other route accepts a query
    token.
    """
    expected = getattr(request.app.state, "token", None)
    if not expected:
        raise HTTPException(status_code=401, detail="Missing or invalid bearer token")

    expected_auth = f"Bearer {expected}"
    auth_matches = isinstance(authorization, str) and secrets.compare_digest(authorization, expected_auth)
    token_matches = isinstance(token, str) and secrets.compare_digest(token, expected)

    if auth_matches or token_matches:
        return
    raise HTTPException(
        status_code=401,
        detail="Missing or invalid bearer token",
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.get("/events", response_class=StreamingResponse, tags=["system"])
async def stream_events(
    request: Request,
    repo: Repository = Depends(get_repo),
    _: None = Depends(verify_stream_token),
) -> StreamingResponse:
    """Push job/queue events as they happen (see contracts/api-v1.yaml)."""
    poll = getattr(request.app.state, "events_poll_seconds", None)
    stream = build_stream(repo, poll_seconds=poll)

    async def generate():
        try:
            async for event in stream.events():
                yield format_sse(event)
        except Exception as exc:  # a dead stream must not take the app down
            # The client reconnects with backoff and receives a fresh
            # snapshot, so ending the stream with a comment is enough.
            yield f": stream error: {exc.__class__.__name__}\n\n"

    return StreamingResponse(
        generate(), media_type="text/event-stream", headers=_STREAM_HEADERS
    )

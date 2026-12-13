"""Shared FastAPI dependencies for the sidecar API routes.

* ``verify_token`` — bearer-token gate applied to every route in the
  ``routers.api`` router (via router-level ``dependencies=[...]``). The token
  is generated at sidecar startup and stored on ``app.state.token`` by
  ``sidecar/main.py``; ``/api/health`` is defined in main.py and is the ONLY
  route without this dependency.
* ``get_repo`` — hands the ``Repository`` stored on ``app.state.repository``
  to route handlers.
"""

from __future__ import annotations

import secrets
from fastapi import Header, HTTPException, Request

from db.repository import Repository

#: Boot-trace marker (Round 1): records the first authenticated API call.
_FIRST_AUTH_SEEN = [False]


def verify_token(request: Request, authorization: str | None = Header(None)) -> None:
    """Reject requests whose ``Authorization`` header does not carry the
    exact startup token as ``Bearer <token>``.

    401 is returned both when the header is missing/malformed and when the
    token does not match (never reveal which case happened). Constant-time
    comparison is enforced to prevent timing attacks.
    """
    token = getattr(request.app.state, "token", None)
    if not token or not authorization:
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    expected = f"Bearer {token}"
    if not secrets.compare_digest(authorization, expected):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not _FIRST_AUTH_SEEN[0]:
        _FIRST_AUTH_SEEN[0] = True
        try:
            from boot_trace import stage

            stage("first_auth_call")
        except Exception:
            pass


def get_repo(request: Request) -> Repository:
    """Return the ``Repository`` configured at startup (``app.state.repository``)."""
    repo = getattr(request.app.state, "repository", None)
    if repo is None:
        # Startup order in sidecar/main.py always sets it before serving; a
        # miss here means the app object was used without proper bootstrap.
        raise HTTPException(status_code=500, detail="Sidecar repository not initialised")
    return repo

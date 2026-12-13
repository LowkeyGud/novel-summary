"""NovelSummary Python sidecar — process bootstrap.

FastAPI app bound to 127.0.0.1 on an OS-assigned ephemeral port.

Bootstrap protocol (frozen contract with the Tauri shell):
  1. Bind an ephemeral port on 127.0.0.1, generate a random URL-safe token.
  2. Emit EXACTLY one line to stdout:
       NOVEL_SUMMARY_HANDSHAKE {"port": <port>, "token": "<token>", "pid": <pid>}
  3. Start uvicorn on that port.
  4. Watch the parent (Tauri) process; exit gracefully if it dies.

The Tauri shell parses the handshake line, polls GET /api/health until it
returns 200 (10 s timeout), then injects
``window.__NOVEL_SUMMARY__ = { port, token }`` into the WebView. Every API
route except /api/health requires ``Authorization: Bearer <token>``.

stdout discipline: NOTHING except the handshake line may ever be written to
stdout — uvicorn logs go to stderr, and the Tauri shell matches the prefix
above.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

# Make the repo root importable when running from source so the frozen
# `contracts` package resolves. PyInstaller handles frozen mode via --paths
# (see scripts/build-sidecar.ps1).
SOURCE_ROOT = Path(__file__).resolve().parent.parent
if not getattr(sys, "frozen", False) and str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

# Round 1 boot trace: FIRST import so every later stage measures from
# interpreter start; then stdlib-only imports are free.
from boot_trace import stage, snapshot  # noqa: E402  (deliberately first)

stage("interpreter_ready")

import psutil
import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

stage("framework_imports", detail="psutil+uvicorn+fastapi")

from db.connection import backup_database, init_db
from db.repository import Repository
from jobs.queue import JobQueue
from logging_config import configure_logging, get_logger, logs_dir_for
from routers import router as api_router
from routers.events import router as events_router

stage("routers_imported", detail="db+queue+routers")

logger = get_logger("sidecar.main")

APP_VERSION = "1.0.0"
HANDSHAKE_PREFIX = "NOVEL_SUMMARY_HANDSHAKE "
PARENT_POLL_SECONDS = 2.0


def _free_port() -> int:
    """Ask the OS for an ephemeral TCP port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _data_dir() -> Path:
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def _parent_pid() -> int | None:
    explicit = os.environ.get("NOVEL_SUMMARY_PARENT_PID")
    if explicit:
        try:
            return int(explicit)
        except ValueError:
            return None
    try:
        current = psutil.Process(os.getpid()).parent()
    except psutil.Error:
        return None
    if current is None or current.pid == 0:
        return None
    return current.pid


def _watch_parent(server: uvicorn.Server, parent_pid: int | None) -> None:
    """Exit gracefully when the Tauri shell (parent process) dies."""
    if parent_pid is None:
        return
    try:
        parent = psutil.Process(parent_pid)
    except psutil.Error:
        logger.warning("parent pid %s not found; watchdog disabled", parent_pid)
        return
    while not server.should_exit:
        if not parent.is_running():
            logger.info("parent process exited; shutting down")
            server.should_exit = True
            break
        time.sleep(PARENT_POLL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Wire the job queue: construction → serve → graceful shutdown.

    Round 1 boot-time: uvicorn does not accept connections until the
    lifespan's startup half completes, so everything that can run AFTER the
    bind does — the preset snapshot refresh, crash recovery
    (``queue.recover``) and ``queue.start()`` are scheduled as an immediate
    background task instead of blocking the first health check. The task
    begins on the event loop's next tick (before the shell's adaptive
    health poll can realistically win the race) and ``recover()`` is one
    synchronous SQLite block, so a request observing a pre-recovery row is
    a theoretical race at worst. PAUSED rows survive restarts untouched
    (crash recovery must NOT auto-resume them —
    contracts/job-state-machine.md); QUEUED rows are picked up by
    ``queue.start()`` right after recovery, and the queue's supervisor scan
    keeps dequeuing rows created at runtime.
    """
    repo = getattr(app.state, "repository", None)
    queue = None
    if repo is not None:
        queue = JobQueue(repo)
        app.state.job_queue = queue

        async def _post_bind_warmup() -> None:
            stage("post_bind_warmup_start")
            # A built-in preset the user applied earlier is a SNAPSHOT in the
            # settings row. Upgrade only an untouched snapshot (exact match).
            try:
                from summarizer.presets import refresh_applied_builtin

                refresh_applied_builtin(repo)
            except Exception as exc:  # startup must never fail on this
                logger.warning("preset refresh skipped: %s", exc)
            queue.recover(repo)
            await queue.start()
            stage("post_bind_warmup_done", detail="presets+recovery+queue.start")

        app.state.post_bind_warmup_task = asyncio.create_task(_post_bind_warmup())
    stage("lifespan_enter")
    yield
    if queue is not None:
        warm_task = getattr(app.state, "post_bind_warmup_task", None)
        if warm_task is not None and not warm_task.done():
            warm_task.cancel()
        # Graceful shutdown: cancel the runners, then CHECKPOINT every job
        # that was still mid-run as INTERRUPTED (never FAILED) so the next
        # startup can offer to resume it at the exact chapter.
        await queue.shutdown()
        app.state.job_queue = None  # don't leak a stale queue into the next test/user


app = FastAPI(title="NovelSummary Sidecar", version=APP_VERSION, lifespan=lifespan)

# Hardened CORS policy: no wildcard origins allowed. Only localhost/127.0.0.1
# and Tauri webview origins are permitted.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://tauri.localhost",
        "https://tauri.localhost",
        "tauri://localhost",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:[0-9]+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    # The WebView must be able to READ X-Stub: true (the sanctioned signal that
    # an endpoint is still a Phase 0 placeholder); without expose_headers,
    # fetch() hides it cross-origin.
    expose_headers=["X-Stub"],
)


@app.get("/api/health", response_model=None, tags=["system"])
def health() -> dict:
    """Health check — the ONLY unauthenticated route."""
    if not _FIRST_HEALTH_SEEN[0]:
        _FIRST_HEALTH_SEEN[0] = True
        stage("first_health_ok")
    from _build_stamp import BUILD_ID
    return {"status": "ok", "version": APP_VERSION, "build_id": BUILD_ID}


_FIRST_HEALTH_SEEN = [False]


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Capture unhandled route exceptions, log full traceback to stderr/file, and return safe 500."""
    logger.error("Unhandled exception on %s %s: %s", request.method, request.url.path, exc, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "An internal server error occurred. Check diagnostics for details."},
    )


# The SSE stream authenticates itself (header OR ?token=), because
# EventSource cannot attach an Authorization header.
app.include_router(events_router)
app.include_router(api_router)


def _post_handshake_maintenance(db_path: Path) -> None:
    """Deferred startup work (Round 1 boot-time).

    Everything that must happen at boot but must never sit on the path to
    the first health check: the rolling pre-upgrade DB backup (was inline in
    ``init_db``). Runs on a daemon thread at low priority; any failure is a
    warning, never a crash.
    """
    stage("post_handshake_maintenance_start")
    try:
        backup_database(db_path)
    except Exception as exc:
        logger.warning("startup DB backup skipped: %s", exc)
    stage("post_handshake_maintenance_done", detail="db backup")


def _write_boot_error(exc: BaseException) -> None:
    """Write pre-handshake fatal errors to stderr and a fallback boot log."""
    import tempfile
    import traceback

    tb = traceback.format_exc()
    print(f"[sidecar-boot-error] {exc}\n{tb}", file=sys.stderr, flush=True)
    for candidate_dir in (
        _data_dir() / "logs",
        Path(tempfile.gettempdir()),
    ):
        try:
            candidate_dir.mkdir(parents=True, exist_ok=True)
            log_path = candidate_dir / "sidecar-boot-error.log"
            log_path.write_text(f"{exc}\n{tb}", encoding="utf-8")
            break
        except OSError:
            continue


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    port = _free_port()
    token = secrets.token_urlsafe(32)
    pid = os.getpid()

    data_dir = _data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    logs_dir_for(data_dir)
    try:
        configure_logging(data_dir)
    except OSError as exc:
        print(f"[sidecar-warn] configure_logging failed ({exc}); using stderr only", file=sys.stderr, flush=True)
    stage("logging_ready")

    db_path = data_dir / "novel-summary.db"
    # Round 1 boot-time: migrations still run BEFORE serving (the schema
    # must be current before any request), but the pre-upgrade DB backup is
    # deferred to the post-handshake thread — a file copy must not delay
    # the first health check. run_migrations early-returns for a current
    # version (one PRAGMA read + one MAX(version) query).
    init_db(db_path, backup=False)
    stage("db_ready", detail="schema current, backup deferred")

    app.state.token = token
    app.state.start_time = time.time()
    app.state.db_path = db_path
    app.state.repository = Repository(db_path)
    stage("repository_ready")

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
        log_config=None,
    )
    server = uvicorn.Server(config)
    app.state.server = server  # allows POST /api/shutdown to stop gracefully

    # The handshake MUST precede uvicorn startup and be the only stdout line.
    stage("handshake_sent")
    print(
        HANDSHAKE_PREFIX + json.dumps({"port": port, "token": token, "pid": pid}),
        flush=True,
    )

    # Low-priority startup work, strictly AFTER the handshake line.
    threading.Thread(
        target=_post_handshake_maintenance, args=(db_path,), daemon=True
    ).start()

    threading.Thread(
        target=_watch_parent, args=(server, _parent_pid()), daemon=True
    ).start()

    server.run()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:
        _write_boot_error(exc)
        sys.exit(1)

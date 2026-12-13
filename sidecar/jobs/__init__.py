"""NovelSummary job runner package (Phase 2).

``jobs.runner`` — the per-job state machine sequencer: a literal
transcription of ``contracts/job-state-machine.md`` sequencing
SCRAPING → SUMMARIZING → EXPORTING → DONE with cooperative pause/cancel,
resume/retry continuation and single-writer job-row updates.

``jobs.queue`` (separate module) — the asyncio task queue that dequeues
QUEUED jobs and hands each one to :func:`jobs.runner.run_job` together
with a :class:`jobs.runner.RunnerControls` implementation (stop-intent
checks + the shared summarizer semaphore).

Round 1 boot-time: the runner is NOT imported at package import — the
sidecar boot path imports ``jobs.queue`` (via ``routers``) long before any
job runs. Re-exports resolve lazily (PEP 562 ``__getattr__``), so
``from jobs import run_job`` still works everywhere; PyInstaller keeps the
module bundled via the build script's hidden imports.
"""

from typing import Any

_LAZY = ("JobInterrupted", "RunnerControls", "run_job")

__all__ = list(_LAZY)


def __getattr__(name: str) -> Any:
    if name in _LAZY:
        from jobs import runner

        return getattr(runner, name)
    raise AttributeError(f"module 'jobs' has no attribute {name!r}")

"""Startup trace: monotonic timestamps per boot stage (Round 1, Task 3).

Import this module FIRST in ``sidecar/main.py`` — its import records the
earliest instrumented point, so every later stage measures against
interpreter start as observed by Python (not the OS process spawn, which
the shell measures separately).

Stages are appended to an in-memory list, logged to stderr (stdout is
reserved for the handshake line), and served by
``GET /api/system/boot-trace`` for the hidden diagnostics panel. Recording
is best-effort and thread-safe; a trace can never break a boot.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List

from logging_config import get_logger

logger = get_logger("sidecar.boot_trace")

#: Earliest instrumented point: importing THIS module. main.py imports it
#: before every heavy module so the "imports" stage captures their cost.
PROCESS_START_MONOTONIC: float = time.monotonic()
PROCESS_START_EPOCH: float = time.time()

_LOCK = threading.Lock()
_STAGES: List[Dict[str, Any]] = []


def stage(name: str, *, detail: str = "") -> float:
    """Record one boot stage; returns milliseconds since process start."""
    elapsed_ms = (time.monotonic() - PROCESS_START_MONOTONIC) * 1000.0
    entry: Dict[str, Any] = {
        "stage": name,
        "ms_since_start": round(elapsed_ms, 1),
        "detail": detail,
    }
    with _LOCK:
        _STAGES.append(entry)
    try:
        logger.info(
            "boot: %-28s %9.1f ms %s", name, elapsed_ms, detail
        )
    except Exception:
        pass  # logging must never break boot
    return elapsed_ms


def stages() -> List[Dict[str, Any]]:
    """A copy of the recorded stages (safe to serialize)."""
    with _LOCK:
        return list(_STAGES)


def snapshot() -> Dict[str, Any]:
    """The full trace payload for ``GET /api/system/boot-trace``."""
    with _LOCK:
        stages_copy = list(_STAGES)
    total = stages_copy[-1]["ms_since_start"] if stages_copy else 0.0
    return {
        "process_start_epoch": PROCESS_START_EPOCH,
        "total_ms": total,
        "stages": stages_copy,
    }


def reset() -> None:
    """Clear the trace (tests only)."""
    with _LOCK:
        _STAGES.clear()

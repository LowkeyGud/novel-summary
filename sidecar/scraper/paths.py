"""Filesystem locations for scraper artifacts.

Mirrors ``sidecar/main.py``'s data-dir logic (env override, then %APPDATA%
on Windows, then ``~/.novel-summary``) WITHOUT importing ``main`` — the
scraper package must stay importable without the FastAPI app (and without
creating an import cycle through ``routers``).

Layout under ``data_dir()``::

    raw/{novel_id}/{chapter_index}.html   — raw chapter HTML (cache.py)
    scraper-profile/                       — Playwright persistent profile
"""

from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    """The sidecar's data directory (override with NOVEL_SUMMARY_DATA_DIR)."""
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def raw_chapter_path(novel_id: int, chapter_index: int) -> Path:
    """Absolute path for one chapter's raw HTML (parent dirs NOT created)."""
    return data_dir() / "raw" / str(novel_id) / f"{chapter_index}.html"


def scraper_profile_dir() -> Path:
    """Persistent Playwright profile dir (headless bot-checks are why this
    profile is kept warm across runs — see README dev notes)."""
    return data_dir() / "scraper-profile"

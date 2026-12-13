"""System self-check endpoint: GET /api/system/selfcheck."""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

from fastapi import APIRouter, Depends

from contracts.entities import SelfCheckItem, SelfCheckResponse
from routers.deps import verify_token
from tts.models import is_model_installed

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


def get_db_path() -> Path:
    data_dir = os.environ.get("NOVEL_SUMMARY_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "novelsummary.db"
    appdata = os.environ.get("APPDATA", "").strip()
    base = Path(appdata) / "NovelSummary" if appdata else Path.home() / ".novelsummary"
    return base / "novelsummary.db"


def _check_browser() -> SelfCheckItem:
    try:
        from browser_compat import DEFAULT_AI_BROWSER_MODE
        from browser_registry import detect_installed_browsers
        from summarizer.browser import get_ai_profile_dir
        import json

        browsers = detect_installed_browsers()
        if not browsers:
            return SelfCheckItem(
                id="browser",
                status="warn",
                detail="No supported system browser detected",
                fix="Install Microsoft Edge or Google Chrome",
            )
        active = browsers[0]
        mode = DEFAULT_AI_BROWSER_MODE
        prefs_path = get_ai_profile_dir() / "Default" / "Preferences"
        if prefs_path.is_file():
            try:
                prefs = json.loads(prefs_path.read_text(encoding="utf-8", errors="ignore"))
                sleeping = (
                    prefs.get("edge", {}).get("sleeping_tabs", {}).get("enabled")
                    or prefs.get("browser", {}).get("sleeping_tabs", {}).get("enabled")
                )
                mem_saver = prefs.get("performance_tuning", {}).get("high_efficiency_mode", {}).get("state")
                if sleeping is True or (isinstance(mem_saver, int) and mem_saver != 0):
                    return SelfCheckItem(
                        id="browser",
                        status="warn",
                        detail=f"Active: {active.label} ({mode} mode) — Sleeping Tabs / Memory Saver enabled",
                        fix="Disable Sleeping Tabs / Efficiency Mode (edge://settings/system) or Memory Saver (chrome://settings/performance) for the AI profile",
                    )
            except Exception:
                pass
        return SelfCheckItem(
            id="browser",
            status="ok",
            detail=f"Active: {active.label} ({mode} mode); Sleeping Tabs / Memory Saver off ({len(browsers)} browser(s) found)",
        )
    except Exception as exc:
        return SelfCheckItem(id="browser", status="warn", detail=f"Browser check failed: {exc}")


def _check_webview2() -> SelfCheckItem:
    if sys.platform != "win32":
        return SelfCheckItem(id="webview2", status="ok", detail="Non-Windows host")
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (
                r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
                r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
            ):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        ver, _ = winreg.QueryValueEx(k, "pv")
                        if ver:
                            return SelfCheckItem(id="webview2", status="ok", detail=f"WebView2 {ver}")
                except OSError:
                    continue
    except Exception:
        pass
    return SelfCheckItem(
        id="webview2",
        status="warn",
        detail="WebView2 runtime not found in registry",
        fix="Install Microsoft Edge WebView2 Runtime",
    )


def _check_providers() -> SelfCheckItem:
    profiles_dir = Path(__file__).resolve().parent.parent / "summarizer" / "profiles"
    count = len(list(profiles_dir.glob("*.json"))) if profiles_dir.is_dir() else 0
    if count > 0:
        return SelfCheckItem(id="providers", status="ok", detail=f"{count} provider profile(s) loaded")
    return SelfCheckItem(id="providers", status="error", detail="No provider profiles found", fix="Reinstall sidecar")


def _check_tts_model() -> SelfCheckItem:
    if is_model_installed("kokoro-82m") or is_model_installed("piper-lessac-medium"):
        return SelfCheckItem(id="tts_model", status="ok", detail="Local neural TTS model installed")
    return SelfCheckItem(
        id="tts_model",
        status="info",
        detail="No local neural TTS model installed (system voices active)",
        fix="Download a voice pack",
        fix_action="settings.voice",
    )


def _check_disk_space() -> SelfCheckItem:
    try:
        usage = shutil.disk_usage(get_db_path().parent)
        free_gb = usage.free / (1024**3)
        if free_gb >= 1.0:
            return SelfCheckItem(id="disk_space", status="ok", detail=f"{free_gb:.1f} GB free")
        return SelfCheckItem(
            id="disk_space",
            status="warn",
            detail=f"Low disk space ({free_gb:.2f} GB free)",
            fix="Free up at least 1 GB of disk space",
        )
    except Exception as exc:
        return SelfCheckItem(id="disk_space", status="warn", detail=f"Disk check failed: {exc}")


def _check_db_and_fts() -> tuple[SelfCheckItem, SelfCheckItem]:
    p = get_db_path()
    if not p.exists():
        return (
            SelfCheckItem(id="db_integrity", status="ok", detail="Database not yet initialized"),
            SelfCheckItem(id="fts_integrity", status="ok", detail="FTS not yet initialized"),
        )
    try:
        conn = sqlite3.connect(str(p))
        try:
            res = conn.execute("PRAGMA quick_check").fetchone()
            db_ok = res and res[0] == "ok"
            db_item = SelfCheckItem(
                id="db_integrity",
                status="ok" if db_ok else "error",
                detail="SQLite quick_check ok" if db_ok else f"SQLite check: {res}",
                fix=None if db_ok else "Restore from backup",
            )
            fts_rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '%fts%'"
            ).fetchall()
            fts_item = SelfCheckItem(
                id="fts_integrity",
                status="ok",
                detail=f"{len(fts_rows)} FTS table(s) present",
            )
            return db_item, fts_item
        finally:
            conn.close()
    except Exception as exc:
        return (
            SelfCheckItem(id="db_integrity", status="error", detail=f"DB error: {exc}"),
            SelfCheckItem(id="fts_integrity", status="warn", detail="Skipped due to DB error"),
        )


def _check_log_folder() -> SelfCheckItem:
    log_dir = get_db_path().parent / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        probe = log_dir / f".write_test_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return SelfCheckItem(id="log_folder_writable", status="ok", detail=str(log_dir))
    except Exception as exc:
        return SelfCheckItem(
            id="log_folder_writable",
            status="error",
            detail=f"Log folder not writable: {exc}",
            fix="Check folder permissions",
        )


@router.get("/system/selfcheck", response_model=SelfCheckResponse, tags=["system"])
async def get_system_selfcheck() -> SelfCheckResponse:
    """Run all system health checks and return structured results."""
    db_item, fts_item = _check_db_and_fts()
    checks = [
        _check_browser(),
        _check_webview2(),
        _check_providers(),
        _check_tts_model(),
        _check_disk_space(),
        db_item,
        fts_item,
        _check_log_folder(),
    ]
    return SelfCheckResponse(checks=checks)


__all__ = ["router"]

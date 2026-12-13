"""edge-tts engine wrapper: voices, synthesis, disk cache.

Everything here is best-effort and sidecar-local: a missing package, a dead
network, or a rate limit all surface as :class:`TtsError` (the frontend falls
back to the OS voices), never as a crash of the request loop.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from logging_config import get_logger

logger = get_logger("sidecar.tts.engine")

DEFAULT_VOICE = "en-US-AriaNeural"

#: Per-request upper bounds. A sentence is short by construction; the timeout
#: exists so a hung websocket cannot hold an HTTP request forever.
SYNTH_TIMEOUT_SECONDS = 15.0
VOICE_LIST_TIMEOUT_SECONDS = 6.0

#: Disk cache budget. Clips are ~10-60 KB each; 200 MB is months of chapters
#: for a normal reader, and pruning is O(files) once per process.
CACHE_BUDGET_BYTES = 200 * 1024 * 1024

#: A curated, stable subset used when the live list cannot be fetched. It
#: keeps the picker useful offline (edge-tts cannot synthesize offline, but
#: the reader should not show an empty voice dropdown).
STATIC_VOICES: List[Dict[str, str]] = [
    {"id": "en-US-AriaNeural", "name": "Aria (US, female)", "locale": "en-US", "gender": "Female"},
    {"id": "en-US-GuyNeural", "name": "Guy (US, male)", "locale": "en-US", "gender": "Male"},
    {"id": "en-US-JennyNeural", "name": "Jenny (US, female)", "locale": "en-US", "gender": "Female"},
    {"id": "en-US-EmmaMultilingualNeural", "name": "Emma (US, multilingual)", "locale": "en-US", "gender": "Female"},
    {"id": "en-GB-SoniaNeural", "name": "Sonia (UK, female)", "locale": "en-GB", "gender": "Female"},
    {"id": "en-GB-RyanNeural", "name": "Ryan (UK, male)", "locale": "en-GB", "gender": "Male"},
    {"id": "en-AU-NatashaNeural", "name": "Natasha (AU, female)", "locale": "en-AU", "gender": "Female"},
    {"id": "en-IN-NeerjaNeural", "name": "Neerja (IN, female)", "locale": "en-IN", "gender": "Female"},
    {"id": "hi-IN-SwaraNeural", "name": "Swara (Hindi, female)", "locale": "hi-IN", "gender": "Female"},
    {"id": "es-ES-ElviraNeural", "name": "Elvira (Spanish, female)", "locale": "es-ES", "gender": "Female"},
    {"id": "fr-FR-DeniseNeural", "name": "Denise (French, female)", "locale": "fr-FR", "gender": "Female"},
    {"id": "de-DE-KatjaNeural", "name": "Katja (German, female)", "locale": "de-DE", "gender": "Female"},
    {"id": "ja-JP-NanamiNeural", "name": "Nanami (Japanese, female)", "locale": "ja-JP", "gender": "Female"},
    {"id": "zh-CN-XiaoxiaoNeural", "name": "Xiaoxiao (Chinese, female)", "locale": "zh-CN", "gender": "Female"},
]


class TtsError(Exception):
    """Synthesis or voice enumeration failed (user-safe message)."""


def _data_dir() -> Path:
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def cache_root() -> Path:
    directory = _data_dir() / "tts-cache"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _import_edge_tts():
    """Import edge_tts lazily; raise TtsError with a readable reason."""
    try:
        import edge_tts  # type: ignore[import-not-found]
    except Exception as exc:  # ImportError, or a broken optional dependency
        raise TtsError(
            "the neural voice engine is not installed in this build "
            f"({type(exc).__name__}) — system voices still work"
        ) from exc
    return edge_tts


def available() -> bool:
    try:
        _import_edge_tts()
        return True
    except TtsError:
        return False


async def list_voices() -> tuple[List[Dict[str, Any]], bool]:
    """Return ``(voices, online)``.

    Tries the live catalogue first (so new voices appear without a release),
    then falls back to :data:`STATIC_VOICES`. ``online`` is False when the live
    fetch failed — the UI uses it for the "offline" hint, not an error.
    """
    edge_tts = _import_edge_tts()
    raw: Any = None
    try:
        result = edge_tts.list_voices()
        if inspect.isawaitable(result):
            result = await asyncio.wait_for(result, timeout=VOICE_LIST_TIMEOUT_SECONDS)
        raw = result
    except Exception as exc:
        logger.warning("voice list unavailable: %s: %s", type(exc).__name__, exc)
        raw = None

    voices: List[Dict[str, Any]] = []
    if isinstance(raw, list) and raw:
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            short = entry.get("ShortName") or entry.get("short_name")
            if not isinstance(short, str) or not short:
                continue
            locale = entry.get("Locale") or entry.get("locale") or ""
            friendly = entry.get("FriendlyName") or entry.get("friendly_name") or short
            gender = entry.get("Gender") or entry.get("gender")
            # FriendlyName is "Microsoft Aria Online (Natural) - English
            # (United States)"; the short name is more useful in a picker.
            name = str(friendly)
            name = re.sub(r"^Microsoft\s+", "", name)
            name = re.sub(r"\s+Online.*$", "", name).strip() or short
            voices.append(
                {
                    "id": short,
                    "name": name,
                    "locale": str(locale),
                    "gender": str(gender) if gender else None,
                }
            )
        voices.sort(key=lambda v: (v["locale"], v["name"]))
        return voices, True

    return [dict(voice) for voice in STATIC_VOICES], False


def _cache_key(text: str, voice: str, rate: float) -> str:
    digest = hashlib.sha1()
    digest.update(voice.encode("utf-8"))
    digest.update(b"\x00")
    digest.update(f"{rate:.2f}".encode("ascii"))
    digest.update(b"\x00")
    digest.update(text.encode("utf-8"))
    return digest.hexdigest()


def _cache_path(text: str, voice: str, rate: float) -> Path:
    safe_voice = re.sub(r"[^A-Za-z0-9_.-]+", "_", voice)[:80]
    return cache_root() / safe_voice / f"{_cache_key(text, voice, rate)}.mp3"


_pruned = False


def _prune_cache() -> None:
    """Trim the clip cache to :data:`CACHE_BUDGET_BYTES` (once per process)."""
    global _pruned
    if _pruned:
        return
    _pruned = True
    try:
        files = [p for p in cache_root().rglob("*.mp3") if p.is_file()]
        total = sum(p.stat().st_size for p in files)
        if total <= CACHE_BUDGET_BYTES:
            return
        files.sort(key=lambda p: p.stat().st_mtime)
        for path in files:
            if total <= CACHE_BUDGET_BYTES:
                break
            try:
                size = path.stat().st_size
                path.unlink()
                total -= size
            except OSError:
                continue
    except OSError as exc:  # cache housekeeping must never break a request
        logger.warning("cache prune skipped: %s", exc)


def _rate_percent(rate: float) -> str:
    """1.0 -> "+0%", 1.5 -> "+50%", 0.75 -> "-25%". Clamped to edge's range."""
    clamped = max(0.5, min(3.0, float(rate or 1.0)))
    percent = int(round((clamped - 1.0) * 100))
    return f"{percent:+d}%"


async def synthesize(text: str, voice: Optional[str], rate: float) -> bytes:
    """Synthesize one clip, using (and filling) the disk cache."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise TtsError("nothing to speak")
    if len(cleaned) > 5000:
        # The reader sends sentences; a >5k-char "sentence" is a bug upstream.
        cleaned = cleaned[:5000]

    chosen = (voice or "").strip() or DEFAULT_VOICE
    _prune_cache()
    cached = _cache_path(cleaned, chosen, rate)
    try:
        if cached.is_file() and cached.stat().st_size > 0:
            return cached.read_bytes()
    except OSError:
        pass  # unreadable cache -> synthesize again

    edge_tts = _import_edge_tts()
    audio = bytearray()
    try:
        communicate = edge_tts.Communicate(cleaned, chosen, rate=_rate_percent(rate))

        async def _collect() -> None:
            async for chunk in communicate.stream():
                if isinstance(chunk, dict) and chunk.get("type") == "audio":
                    audio.extend(chunk.get("data") or b"")

        await asyncio.wait_for(_collect(), timeout=SYNTH_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise TtsError("the neural voice service timed out") from exc
    except Exception as exc:
        raise TtsError(
            f"the neural voice service failed ({type(exc).__name__}: {exc})"[:200]
        ) from exc

    if not audio:
        raise TtsError("the neural voice service returned no audio")

    payload = bytes(audio)
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        temp = cached.with_suffix(".mp3.tmp")
        temp.write_bytes(payload)
        temp.replace(cached)
    except OSError:
        pass  # uncached but still playable
    return payload


def cache_stats() -> Dict[str, Any]:
    """Small diagnostics blob (used by tests / future Settings display)."""
    files = list(cache_root().rglob("*.mp3")) if cache_root().is_dir() else []
    total = 0
    for path in files:
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return {"files": len(files), "bytes": total, "checked_at": time.time()}

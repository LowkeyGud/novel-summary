"""Offline neural TTS model registry, storage, download (with resume + SHA256), and removal."""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import logging

logger = logging.getLogger("sidecar.tts.models")


@dataclass(frozen=True)
class ModelFileSpec:
    filename: str
    url: str
    sha256: str  # empty string skips strict hash check only for dev/test overrides
    size_bytes: int
    """True when `url` points at a .tar.bz2 voice-pack archive that must be
    extracted into the model dir (flattening its top-level directory).
    `filename` then names the PRIMARY extracted output."""
    extract: bool = False


@dataclass(frozen=True)
class TtsModelSpec:
    id: str
    engine: str
    name: str
    size_mb: float
    license: str
    sample_rate: int
    files: tuple[ModelFileSpec, ...]
    """Paths (relative to the model dir) that must exist for the pack to be
    usable; a path ending in a directory name is checked as a directory.
    Empty = derived from `files` (the pre-archive behavior)."""
    outputs: tuple[str, ...] = ()


# Official Kokoro-82M int8 (Apache 2.0) + Piper en_US-lessac-medium (MIT).
# Piper ships via sherpa-onnx's release archive, which bundles the onnx model
# plus the tokens.txt / espeak-ng-data the runtime needs.
MODEL_REGISTRY: dict[str, TtsModelSpec] = {
    "kokoro-82m": TtsModelSpec(
        id="kokoro-82m",
        engine="kokoro-82m",
        name="Kokoro-82M (int8)",
        size_mb=115.0,
        license="Apache-2.0",
        sample_rate=24000,
        files=(
            ModelFileSpec(
                filename="kokoro-v1.0.int8.onnx",
                url="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx",
                sha256="",
                size_bytes=88_000_000,
            ),
            ModelFileSpec(
                filename="voices-v1.0.bin",
                url="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
                sha256="",
                size_bytes=27_000_000,
            ),
        ),
    ),
    "piper-lessac-medium": TtsModelSpec(
        id="piper-lessac-medium",
        engine="piper",
        name="Piper Lessac Medium (en-US)",
        size_mb=80.0,
        license="MIT",
        sample_rate=22050,
        files=(
            ModelFileSpec(
                filename="en_US-lessac-medium.onnx",
                url="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-piper-en_US-lessac-medium.tar.bz2",
                sha256="",
                size_bytes=67_300_000,
                extract=True,
            ),
        ),
        outputs=(
            "en_US-lessac-medium.onnx",
            "tokens.txt",
            "espeak-ng-data",
        ),
    ),
}


def tts_models_dir() -> Path:
    """Return %APPDATA%\\NovelSummary\\tts-models (or NOVEL_SUMMARY_TTS_MODELS_DIR override)."""
    override = os.environ.get("NOVEL_SUMMARY_TTS_MODELS_DIR", "").strip()
    if override:
        base = Path(override)
    else:
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            base = Path(appdata) / "NovelSummary" / "tts-models"
        else:
            base = Path.home() / ".novelsummary" / "tts-models"
    base.mkdir(parents=True, exist_ok=True)
    return base


def model_dir(model_id: str) -> Path:
    return tts_models_dir() / model_id


def _model_outputs(spec: TtsModelSpec) -> tuple[str, ...]:
    """Paths that must exist for the pack to count as installed."""
    if spec.outputs:
        return spec.outputs
    return tuple(f.filename for f in spec.files)


def is_model_installed(model_id: str) -> bool:
    spec = MODEL_REGISTRY.get(model_id)
    if spec is None:
        return False
    mdir = model_dir(model_id)
    if not mdir.is_dir():
        return False
    for out in _model_outputs(spec):
        path = mdir / out
        if path.is_dir():
            continue
        if not path.is_file() or path.stat().st_size == 0:
            return False
    return True


def remove_model(model_id: str) -> bool:
    mdir = model_dir(model_id)
    if mdir.exists():
        shutil.rmtree(mdir, ignore_errors=True)
        return True
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def download_file_resumable(
    url: str,
    dest: Path,
    expected_sha256: str = "",
    on_progress: Callable[[int, int], None] | None = None,
    chunk_size: int = 65536,
) -> None:
    """Download a file with HTTP Range resume support and optional SHA-256 verification."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.is_file() else 0

    headers: dict[str, str] = {"User-Agent": "NovelSummary/1.0"}
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"

    req = urllib.request.Request(url, headers=headers)
    try:
        resp_ctx = urllib.request.urlopen(req, timeout=30)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and existing > 0:
            # Range Not Satisfiable: the part file already covers the whole
            # resource (a previous install downloaded fully but crashed
            # before the atomic replace). Finish it instead of failing.
            part.replace(dest)
            return
        raise
    with resp_ctx as resp:
        status = getattr(resp, "status", 200)
        if status == 200 and existing > 0:
            # Server ignored Range; restart from 0
            existing = 0
        content_len = resp.headers.get("Content-Length")
        total = existing + int(content_len) if content_len and content_len.isdigit() else 0

        mode = "ab" if (existing > 0 and status == 206) else "wb"
        downloaded = existing if mode == "ab" else 0
        with part.open(mode) as out:
            while True:
                buf = resp.read(chunk_size)
                if not buf:
                    break
                out.write(buf)
                downloaded += len(buf)
                if on_progress:
                    on_progress(downloaded, total)

    if expected_sha256:
        actual = _sha256_file(part)
        if actual.lower() != expected_sha256.lower():
            part.unlink(missing_ok=True)
            raise ValueError(f"SHA256 mismatch for {dest.name}: expected {expected_sha256}, got {actual}")

    part.replace(dest)


def _extract_voice_pack(archive: Path, dest_dir: Path) -> None:
    """Extract a .tar.bz2 voice-pack archive into dest_dir.

    sherpa-onnx packs wrap everything in a top-level directory
    (``vits-piper-en_US-lessac-medium/``); that prefix is flattened so the
    model files land directly in the model dir, matching the paths
    tts/neural.py expects. Unsafe members (absolute paths, ``..``) abort.
    """
    import tarfile

    with tarfile.open(archive, "r:bz2") as tf:
        for member in tf.getmembers():
            parts = [p for p in member.name.split("/") if p not in ("", ".")]
            if len(parts) <= 1:
                continue  # the wrapping top-level directory itself
            target = Path(*parts[1:])
            if target.is_absolute() or ".." in target.parts:
                raise ValueError(f"unsafe path in voice pack: {member.name}")
            dest = dest_dir / target
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                continue  # symlinks/devices have no place in a voice pack
            src = tf.extractfile(member)
            if src is None:
                raise ValueError(f"unreadable member in voice pack: {member.name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with src, dest.open("wb") as out:
                shutil.copyfileobj(src, out)
    archive.unlink(missing_ok=True)


async def install_model_async(
    model_id: str,
    emit_event: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Install a TTS model pack, emitting progress events."""
    spec = MODEL_REGISTRY.get(model_id)
    if spec is None:
        raise ValueError(f"Unknown TTS model: {model_id}")

    mdir = model_dir(model_id)
    mdir.mkdir(parents=True, exist_ok=True)
    total_expected = sum(f.size_bytes for f in spec.files)
    completed_bytes = 0

    for fspec in spec.files:
        if fspec.extract:
            # Archive pack: skip when the expected outputs are already there.
            if is_model_installed(model_id):
                continue
            archive = mdir / (fspec.filename + ".pack.tar.bz2")

            def _pack_prog(dl: int, _tot: int, base: int = completed_bytes) -> None:
                if emit_event:
                    pct = min(99, int(((base + dl) / max(1, total_expected)) * 100))
                    emit_event({
                        "type": "tts_model_progress",
                        "model_id": model_id,
                        "downloaded_bytes": base + dl,
                        "total_bytes": total_expected,
                        "percent": pct,
                    })

            await asyncio.to_thread(
                download_file_resumable,
                fspec.url,
                archive,
                fspec.sha256,
                _pack_prog,
            )
            await asyncio.to_thread(_extract_voice_pack, archive, mdir)
            completed_bytes += fspec.size_bytes
            continue

        dest = mdir / fspec.filename
        if dest.is_file() and dest.stat().st_size > 0:
            completed_bytes += dest.stat().st_size
            continue

        def _prog(dl: int, _tot: int, base: int = completed_bytes) -> None:
            if emit_event:
                pct = min(99, int(((base + dl) / max(1, total_expected)) * 100))
                emit_event({
                    "type": "tts_model_progress",
                    "model_id": model_id,
                    "downloaded_bytes": base + dl,
                    "total_bytes": total_expected,
                    "percent": pct,
                })

        await asyncio.to_thread(
            download_file_resumable,
            fspec.url,
            dest,
            fspec.sha256,
            _prog,
        )
        completed_bytes += dest.stat().st_size

    if emit_event:
        emit_event({
            "type": "tts_model_installed",
            "model_id": model_id,
            "percent": 100,
        })

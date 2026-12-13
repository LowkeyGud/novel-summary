"""Offline neural + system TTS routes (Round 2 frozen contract).

Endpoints:
- ``GET  /api/tts/engines``        -> ``[{id, kind, installed, size_mb, license}]``
- ``GET  /api/tts/voices``         -> ``[{id, engine, name, lang, gender, quality, sample_rate}]``
- ``POST /api/tts/models/install`` -> ``{job_id, model_id}`` (progress via SSE)
- ``POST /api/tts/models/remove``  -> ``{removed, model_id}``
- ``POST /api/tts/synthesize``     -> ``audio/wav`` with ``X-Duration-Ms`` header
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from contracts.entities import (
    TtsEngineInfo,
    TtsModelInstallRequest,
    TtsModelInstallResponse,
    TtsModelRemoveRequest,
    TtsSpeakRequest,
    TtsSynthesizeRequest,
    TtsVoiceEntry,
)
from routers.deps import verify_token
from tts import TtsError, list_voices as legacy_list_voices, synthesize as legacy_synthesize
from tts.engine import available as legacy_available
from tts.models import MODEL_REGISTRY, install_model_async, is_model_installed, remove_model
from tts.neural import KOKORO_VOICES, PIPER_VOICES, get_neural_manager
from tts.system_voices import list_windows_system_voices
import logging

_logger = logging.getLogger("sidecar.routers.tts")


def _emit_tts_event(event: dict[str, object]) -> None:
    _logger.info("TTS event: %s", event)

router = APIRouter(prefix="/api", dependencies=[Depends(verify_token)])


@router.get("/tts/engines", response_model=list[TtsEngineInfo], tags=["tts"])
async def get_tts_engines() -> list[TtsEngineInfo]:
    """List available TTS engines (Windows system + local neural packs)."""
    engines: list[TtsEngineInfo] = [
        TtsEngineInfo(
            id="system",
            kind="system",
            installed=True,
            size_mb=0.0,
            license="OS",
            name="Windows system voices",
        )
    ]
    for spec in MODEL_REGISTRY.values():
        engines.append(
            TtsEngineInfo(
                id=spec.id,
                kind="local-neural",
                installed=is_model_installed(spec.id),
                size_mb=spec.size_mb,
                license=spec.license,
                name=spec.name,
            )
        )
    return engines


@router.get("/tts/voices", response_model=list[TtsVoiceEntry], tags=["tts"])
async def get_tts_voices() -> list[TtsVoiceEntry]:
    """List installed neural voices, edge-tts voices, and Windows system voices."""
    voices: list[TtsVoiceEntry] = []
    seen_ids: set[str] = set()
    if is_model_installed("kokoro-82m"):
        for v in KOKORO_VOICES:
            voices.append(TtsVoiceEntry(**v))
            seen_ids.add(v["id"])
    if is_model_installed("piper-lessac-medium"):
        for v in PIPER_VOICES:
            voices.append(TtsVoiceEntry(**v))
            seen_ids.add(v["id"])
    if legacy_available():
        try:
            edge_voices, _online = await legacy_list_voices()
            for ev in edge_voices:
                vid = ev.get("id", "")
                if not vid or vid in seen_ids:
                    continue
                seen_ids.add(vid)
                voices.append(
                    TtsVoiceEntry(
                        id=vid,
                        engine="edge",
                        name=ev.get("name", vid),
                        lang=ev.get("locale", "en-US"),
                        gender=ev.get("gender", "Unknown"),
                        quality="neural",
                        sample_rate=24000,
                    )
                )
        except Exception as exc:
            _logger.warning("edge-tts voice listing failed: %s", exc)
    for sys_v in await asyncio.to_thread(list_windows_system_voices):
        voices.append(TtsVoiceEntry(**sys_v))
    return voices


@router.post("/tts/models/install", response_model=TtsModelInstallResponse, tags=["tts"])
async def post_tts_model_install(payload: TtsModelInstallRequest) -> TtsModelInstallResponse:
    """Start downloading a local neural TTS model pack; progress emits on SSE."""
    if payload.model_id not in MODEL_REGISTRY:
        raise HTTPException(status_code=404, detail=f"Unknown model_id: {payload.model_id}")
    job_id = f"tts-install-{uuid.uuid4().hex[:12]}"

    async def _run() -> None:
        try:
            await install_model_async(payload.model_id, emit_event=_emit_tts_event)
        except Exception as exc:
            _emit_tts_event({
                "type": "tts_model_error",
                "model_id": payload.model_id,
                "job_id": job_id,
                "error": str(exc),
            })

    asyncio.create_task(_run())
    return TtsModelInstallResponse(job_id=job_id, model_id=payload.model_id)


@router.post("/tts/models/remove", tags=["tts"])
async def post_tts_model_remove(payload: TtsModelRemoveRequest) -> dict[str, object]:
    """Remove an installed local neural TTS model pack."""
    if payload.model_id not in MODEL_REGISTRY:
        raise HTTPException(status_code=404, detail=f"Unknown model_id: {payload.model_id}")
    get_neural_manager().unload_now()
    removed = remove_model(payload.model_id)
    return {"removed": removed, "model_id": payload.model_id}


@router.post("/tts/synthesize", tags=["tts"])
async def post_tts_synthesize(payload: TtsSynthesizeRequest) -> Response:
    """Synthesize one sentence-sized chunk to audio/wav with X-Duration-Ms header."""
    if not payload.text or not payload.text.strip():
        raise HTTPException(status_code=422, detail="text must not be empty")
    try:
        wav_bytes, duration_ms = await get_neural_manager().synthesize(
            payload.text,
            payload.voice_id,
            payload.speed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"TTS synthesis failed: {exc}") from exc
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "X-Duration-Ms": str(duration_ms),
            "Cache-Control": "private, max-age=86400",
        },
    )


_LOCAL_NEURAL_IDS = {v["id"] for v in KOKORO_VOICES} | {v["id"] for v in PIPER_VOICES}


@router.post("/tts/speak", tags=["tts"])
async def post_tts_speak(payload: TtsSpeakRequest) -> Response:
    """Synthesize one sentence (routes local neural IDs to Kokoro/Piper, others to edge-tts)."""
    if not payload.text or not payload.text.strip():
        raise HTTPException(status_code=422, detail="text must not be empty")
    if payload.voice in _LOCAL_NEURAL_IDS:
        try:
            wav_bytes, duration_ms = await get_neural_manager().synthesize(
                payload.text, payload.voice, payload.rate
            )
        except RuntimeError as exc:
            # Model not installed / runtime missing — a recoverable setup
            # state, not a server fault (matches /tts/synthesize's 409).
            _logger.warning("local neural synthesis unavailable: %s", exc)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            _logger.warning("local neural synthesis rejected input: %s", exc)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            _logger.warning(
                "local neural synthesis failed: %s: %s", type(exc).__name__, exc
            )
            raise HTTPException(
                status_code=502, detail=f"neural synthesis failed ({type(exc).__name__})"
            ) from exc
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "X-Duration-Ms": str(duration_ms),
                "Cache-Control": "private, max-age=86400",
            },
        )
    try:
        audio = await legacy_synthesize(payload.text, payload.voice, payload.rate)
    except TtsError as exc:
        _logger.warning("edge-tts synthesis failed: %s", exc)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        _logger.warning(
            "edge-tts synthesis failed: %s: %s", type(exc).__name__, exc
        )
        raise HTTPException(
            status_code=502, detail=f"speech synthesis failed ({type(exc).__name__})"
        ) from exc
    return Response(
        content=audio,
        media_type="audio/mpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


__all__ = ["router"]

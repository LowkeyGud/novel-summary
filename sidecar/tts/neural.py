"""Lazy-loaded offline neural TTS synthesizer (Kokoro-82M / Piper) with idle unload."""

from __future__ import annotations

import asyncio
import io
import os
import struct
import threading
import time
import wave
from typing import Any

from tts.cache import TtsAudioCache
from tts.models import is_model_installed, model_dir
from tts.normalize import normalize_tts_text
import logging

logger = logging.getLogger("sidecar.tts.neural")

KOKORO_VOICES: list[dict[str, Any]] = [
    {"id": "af_heart", "engine": "kokoro-82m", "name": "Heart (Female, US)", "lang": "en-US", "gender": "female", "quality": "high", "sample_rate": 24000},
    {"id": "af_bella", "engine": "kokoro-82m", "name": "Bella (Female, US)", "lang": "en-US", "gender": "female", "quality": "high", "sample_rate": 24000},
    {"id": "am_adam", "engine": "kokoro-82m", "name": "Adam (Male, US)", "lang": "en-US", "gender": "male", "quality": "high", "sample_rate": 24000},
    {"id": "bf_emma", "engine": "kokoro-82m", "name": "Emma (Female, UK)", "lang": "en-GB", "gender": "female", "quality": "high", "sample_rate": 24000},
]

PIPER_VOICES: list[dict[str, Any]] = [
    {"id": "en_US-lessac-medium", "engine": "piper-lessac-medium", "name": "Lessac (Medium, US)", "lang": "en-US", "gender": "female", "quality": "medium", "sample_rate": 22050},
]


def _pcm_float_to_wav(samples: Any, sample_rate: int) -> tuple[bytes, int]:
    """Convert float32 [-1.0, 1.0] samples (or list/array) to 16-bit PCM WAV bytes + duration_ms."""
    buf = io.BytesIO()
    n_samples = len(samples)
    duration_ms = int(round((n_samples / max(1, sample_rate)) * 1000))
    # Fast conversion using struct if numpy is not available, or numpy if available
    try:
        import numpy as np  # type: ignore[import-not-found]
        arr = np.asarray(samples, dtype=np.float32)
        pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    except Exception:
        pcm = b"".join(
            struct.pack("<h", max(-32768, min(32767, int(float(s) * 32767.0))))
            for s in samples
        )
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue(), duration_ms


class NeuralTtsManager:
    """Manages lazy model loading, idle unloading, caching, and thread-pool synthesis."""

    def __init__(self, idle_unload_s: float = 120.0) -> None:
        self._lock = threading.Lock()
        self._kokoro: Any = None
        self._piper: Any = None
        self._last_used: float = 0.0
        self._idle_unload_s = idle_unload_s
        self._cache = TtsAudioCache(max_entries=128)

    def _cpu_threads(self) -> int:
        return min(4, max(1, (os.cpu_count() or 2) // 2))

    def unload_if_idle(self) -> None:
        with self._lock:
            if (self._kokoro is not None or self._piper is not None) and (
                time.monotonic() - self._last_used > self._idle_unload_s
            ):
                self._kokoro = None
                self._piper = None
                logger.info("Unloaded idle neural TTS model from memory")

    def unload_now(self) -> None:
        with self._lock:
            self._kokoro = None
            self._piper = None

    def _load_kokoro(self) -> Any:
        if self._kokoro is not None:
            return self._kokoro
        from kokoro_onnx import Kokoro  # type: ignore[import-not-found]

        mdir = model_dir("kokoro-82m")
        model_path = str(mdir / "kokoro-v1.0.int8.onnx")
        voices_path = str(mdir / "voices-v1.0.bin")
        self._kokoro = Kokoro(model_path, voices_path)
        return self._kokoro

    def _synthesize_sync(self, text: str, voice_id: str, speed: float) -> tuple[bytes, int]:
        cleaned = normalize_tts_text(text)
        if not cleaned:
            raise ValueError("text must not be empty after normalization")

        cached = self._cache.get(voice_id, speed, cleaned)
        if cached is not None:
            return cached.wav_bytes, cached.duration_ms

        # Fixture mode for fast deterministic tests
        if os.environ.get("NOVEL_SUMMARY_TTS_FIXTURE") == "1":
            sr = 24000
            samples = [0.0] * int(sr * 0.25)
            wav_bytes, dur = _pcm_float_to_wav(samples, sr)
            self._cache.put(voice_id, speed, cleaned, wav_bytes, dur)
            return wav_bytes, dur

        with self._lock:
            self._last_used = time.monotonic()
            if voice_id.startswith("en_US-lessac"):
                if not is_model_installed("piper-lessac-medium"):
                    raise RuntimeError("Model 'piper-lessac-medium' is not installed")
                import sherpa_onnx  # type: ignore[import-not-found]

                if self._piper is None:
                    mdir = model_dir("piper-lessac-medium")
                    # sherpa-onnx 1.13 exposes piper through the generic VITS
                    # config (OfflineTtsPiperModelConfig was removed); the
                    # espeak-ng-data dir from the voice pack is the frontend.
                    vits = sherpa_onnx.OfflineTtsVitsModelConfig(
                        model=str(mdir / "en_US-lessac-medium.onnx"),
                        tokens=str(mdir / "tokens.txt") if (mdir / "tokens.txt").exists() else "",
                        data_dir=str(mdir / "espeak-ng-data") if (mdir / "espeak-ng-data").exists() else "",
                    )
                    cfg = sherpa_onnx.OfflineTtsConfig(
                        model=sherpa_onnx.OfflineTtsModelConfig(
                            vits=vits,
                            provider="cpu",
                            num_threads=self._cpu_threads(),
                        )
                    )
                    self._piper = sherpa_onnx.OfflineTts(cfg)
                audio = self._piper.generate(cleaned, sid=0, speed=max(0.5, min(2.5, speed)))
                wav_bytes, dur = _pcm_float_to_wav(audio.samples, audio.sample_rate)
            else:
                if not is_model_installed("kokoro-82m"):
                    raise RuntimeError("Model 'kokoro-82m' is not installed")
                kokoro = self._load_kokoro()
                samples, sr = kokoro.create(cleaned, voice=voice_id, speed=max(0.5, min(2.5, speed)), lang="en-us")
                wav_bytes, dur = _pcm_float_to_wav(samples, sr)

        self._cache.put(voice_id, speed, cleaned, wav_bytes, dur)
        return wav_bytes, dur

    async def synthesize(self, text: str, voice_id: str, speed: float = 1.0) -> tuple[bytes, int]:
        return await asyncio.to_thread(self._synthesize_sync, text, voice_id, speed)


_MANAGER = NeuralTtsManager()


def get_neural_manager() -> NeuralTtsManager:
    return _MANAGER

"""LRU audio cache keyed by (voice_id, speed, text_hash)."""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from dataclasses import dataclass


@dataclass(frozen=True)
class CachedAudio:
    wav_bytes: bytes
    duration_ms: int


class TtsAudioCache:
    """Thread-safe in-memory LRU cache for synthesized WAV chunks."""

    def __init__(self, max_entries: int = 128) -> None:
        self._max_entries = max(1, max_entries)
        self._lock = threading.Lock()
        self._store: OrderedDict[tuple[str, float, str], CachedAudio] = OrderedDict()

    @staticmethod
    def make_key(voice_id: str, speed: float, text: str) -> tuple[str, float, str]:
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        return (voice_id, round(float(speed), 2), text_hash)

    def get(self, voice_id: str, speed: float, text: str) -> CachedAudio | None:
        key = self.make_key(voice_id, speed, text)
        with self._lock:
            item = self._store.get(key)
            if item is not None:
                self._store.move_to_end(key)
            return item

    def put(self, voice_id: str, speed: float, text: str, wav_bytes: bytes, duration_ms: int) -> None:
        key = self.make_key(voice_id, speed, text)
        with self._lock:
            self._store[key] = CachedAudio(wav_bytes=wav_bytes, duration_ms=duration_ms)
            self._store.move_to_end(key)
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

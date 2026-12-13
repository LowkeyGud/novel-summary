"""Tests for POST /api/tts/speak — the reader's per-sentence synthesis endpoint.

Covers the edge-tts path (the only neural path reachable from the reader UI
until a local model pack is installed) and the local-neural routing errors,
so the frontend's fallback logic can rely on a stable error contract.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from main import app
from tts.engine import TtsError


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("NOVEL_SUMMARY_AUTH_TOKEN", "test-token")
    # The fixture mode bypasses model checks; these tests exercise real routing.
    monkeypatch.delenv("NOVEL_SUMMARY_TTS_FIXTURE", raising=False)

    from routers.deps import verify_token

    app.dependency_overrides[verify_token] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.pop(verify_token, None)


def test_speak_edge_success_returns_mpeg(client, monkeypatch):
    async def fake_synthesize(text: str, voice: str | None, rate: float) -> bytes:
        assert text == "Hello there."
        assert voice == "en-US-AriaNeural"
        assert rate == 1.0
        return b"mp3-bytes"

    monkeypatch.setattr("routers.tts.legacy_synthesize", fake_synthesize)
    r = client.post(
        "/api/tts/speak",
        json={"text": "Hello there.", "voice": "en-US-AriaNeural", "rate": 1.0},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("audio/mpeg")
    assert r.content == b"mp3-bytes"


def test_speak_edge_failure_maps_to_502_with_detail(client, monkeypatch):
    async def failing(text: str, voice: str | None, rate: float) -> bytes:
        raise TtsError("the neural voice service timed out")

    monkeypatch.setattr("routers.tts.legacy_synthesize", failing)
    r = client.post("/api/tts/speak", json={"text": "Hello there.", "voice": None})
    assert r.status_code == 502
    assert "timed out" in r.json()["detail"]


def test_speak_empty_text_rejected(client):
    r = client.post("/api/tts/speak", json={"text": "   "})
    assert r.status_code == 422


def test_speak_local_neural_missing_model_maps_to_409(client, monkeypatch, tmp_path):
    # Empty models dir: kokoro-82m is not installed -> RuntimeError -> 409
    # (recoverable setup state, consistent with /tts/synthesize).
    monkeypatch.setenv("NOVEL_SUMMARY_TTS_MODELS_DIR", str(tmp_path))
    r = client.post(
        "/api/tts/speak",
        json={"text": "Unique sentence for the 409 contract check.", "voice": "af_heart"},
    )
    assert r.status_code == 409
    assert "not installed" in r.json()["detail"]


def test_speak_local_neural_success_returns_wav(client, monkeypatch, tmp_path):
    # With the fixture active, a local neural voice synthesizes without the
    # model files and answers audio/wav like the real path would.
    monkeypatch.setenv("NOVEL_SUMMARY_TTS_MODELS_DIR", str(tmp_path))
    monkeypatch.setenv("NOVEL_SUMMARY_TTS_FIXTURE", "1")
    r = client.post(
        "/api/tts/speak",
        json={"text": "Fixture sentence for the wav contract.", "voice": "af_heart"},
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("audio/wav")
    assert int(r.headers["x-duration-ms"]) > 0

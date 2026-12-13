"""Tests for Round 2 offline neural TTS contract, normalization, cache, and model manager."""

from __future__ import annotations

import hashlib
import http.server
import threading
import wave
import io
from pathlib import Path

from fastapi.testclient import TestClient

from main import app
from tts.cache import TtsAudioCache
from tts.models import download_file_resumable, is_model_installed, remove_model
from tts.normalize import chunk_sentences, normalize_tts_text


def test_normalize_and_chunk_sentences():
    raw = "Mr. Smith said, \u201cHello\u2014world!\u201d\n***\nDr. Jones arrived at 3 p.m. etc."
    norm = normalize_tts_text(raw)
    assert "Mister Smith" in norm
    assert "Doctor Jones" in norm
    assert "et cetera" in norm
    assert "***" not in norm
    assert "\u2014" not in norm
    chunks = chunk_sentences(raw)
    assert len(chunks) >= 2


def test_lru_cache_eviction():
    cache = TtsAudioCache(max_entries=2)
    cache.put("v1", 1.0, "one", b"1", 100)
    cache.put("v1", 1.0, "two", b"2", 200)
    assert cache.get("v1", 1.0, "one") is not None
    cache.put("v1", 1.0, "three", b"3", 300)
    assert cache.get("v1", 1.0, "two") is None
    assert cache.get("v1", 1.0, "one") is not None
    assert cache.get("v1", 1.0, "three") is not None


def test_download_file_resumable_and_sha256(tmp_path: Path):
    payload = b"0123456789abcdef" * 1024
    expected_hash = hashlib.sha256(payload).hexdigest()

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                start = int(rng.split("=")[1].split("-")[0])
                self.send_response(206)
                self.send_header("Content-Length", str(len(payload) - start))
                self.end_headers()
                self.wfile.write(payload[start:])
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), RangeHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        dest = tmp_path / "model.onnx"
        part = dest.with_suffix(".onnx.part")
        part.write_bytes(payload[:512])  # simulate interrupted download
        download_file_resumable(f"http://127.0.0.1:{port}/model.onnx", dest, expected_sha256=expected_hash)
        assert dest.read_bytes() == payload
        assert not part.exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_tts_frozen_contract_endpoints(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("NOVEL_SUMMARY_TTS_MODELS_DIR", str(tmp_path))
    monkeypatch.setenv("NOVEL_SUMMARY_TTS_FIXTURE", "1")
    monkeypatch.setenv("NOVEL_SUMMARY_AUTH_TOKEN", "test-token")

    from routers.deps import verify_token

    app.dependency_overrides[verify_token] = lambda: None
    client = TestClient(app)
    headers = {}

    r_eng = client.get("/api/tts/engines", headers=headers)
    assert r_eng.status_code == 200
    engines = r_eng.json()
    assert any(e["id"] == "system" and e["kind"] == "system" for e in engines)
    assert any(e["id"] == "kokoro-82m" and e["kind"] == "local-neural" for e in engines)

    r_voices = client.get("/api/tts/voices", headers=headers)
    assert r_voices.status_code == 200
    assert isinstance(r_voices.json(), list)

    r_synth = client.post(
        "/api/tts/synthesize",
        json={"text": "Hello world.", "voice_id": "af_heart", "speed": 1.0},
        headers=headers,
    )
    assert r_synth.status_code == 200
    assert r_synth.headers["content-type"].startswith("audio/wav")
    assert int(r_synth.headers["x-duration-ms"]) > 0
    with wave.open(io.BytesIO(r_synth.content), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == 24000

    # Test model removal
    assert not is_model_installed("kokoro-82m")
    r_rem = client.post("/api/tts/models/remove", json={"model_id": "kokoro-82m"}, headers=headers)
    assert r_rem.status_code == 200
    remove_model("kokoro-82m")
    app.dependency_overrides.pop(verify_token, None)

"""Tests for unlimited custom presets & per-provider preset resolution (Task 5)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from routers.deps import verify_token


def test_custom_presets_crud_and_resolve(auth_client: TestClient, auth_headers: dict[str, str]) -> None:
    app = auth_client.app
    app.dependency_overrides[verify_token] = lambda: None
    try:
        # 1. List seeds built-ins
        resp = auth_client.get("/api/prompts/custom-presets", headers=auth_headers)
        assert resp.status_code == 200
        builtins = resp.json()
        assert len(builtins) >= 1

        # 2. Create custom preset
        resp = auth_client.post(
            "/api/prompts/custom-presets",
            json={
                "name": "My Custom Preset",
                "description": "Test",
                "template": "Summarize {title}: {text}",
                "output_contract": "JSON",
                "default_language": "en",
                "default_length": "brief",
            },
            headers=auth_headers,
        )
        assert resp.status_code == 201
        created = resp.json()
        pid = created["id"]

        # 3. Duplicate
        dup = auth_client.post(f"/api/prompts/custom-presets/{pid}/duplicate", headers=auth_headers)
        assert dup.status_code == 201
        assert "(Copy)" in dup.json()["name"]

        # 4. Provider preset mapping & resolve
        put_prov = auth_client.put(
            "/api/prompts/provider-preset/chatgpt",
            json={"preset_id": pid, "response_parser": {"strip_prefix": "^Summary:"}},
            headers=auth_headers,
        )
        assert put_prov.status_code == 200

        res = auth_client.get("/api/prompts/resolve?provider_id=chatgpt", headers=auth_headers)
        assert res.status_code == 200
        assert res.json()["preset_id"] == pid
        assert res.json()["source"] == "provider"

        # 4b. Partial PUT via plural alias preserves existing response_parser
        put_alias = auth_client.put(
            "/api/prompts/provider-presets/chatgpt",
            json={"preset_id": pid},
            headers=auth_headers,
        )
        assert put_alias.status_code == 200
        assert put_alias.json()["response_parser"] == {"strip_prefix": "^Summary:"}

        # 4c. Non-existent preset_id returns 404
        put_bad = auth_client.put(
            "/api/prompts/provider-preset/chatgpt",
            json={"preset_id": "nonexistent_preset_id"},
            headers=auth_headers,
        )
        assert put_bad.status_code == 404

        # 5. Delete mapped preset -> resolve falls back to global_default
        dele = auth_client.delete(f"/api/prompts/custom-presets/{pid}", headers=auth_headers)
        assert dele.status_code == 200

        res_fallback = auth_client.get("/api/prompts/resolve?provider_id=chatgpt", headers=auth_headers)
        assert res_fallback.status_code == 200
        assert res_fallback.json()["source"] == "global_default"
        assert res_fallback.json()["preset"] is not None

        # 5b. Unknown provider_id is rejected (no orphan mappings)
        put_unknown = auth_client.put(
            "/api/prompts/provider-preset/no-such-provider",
            json={"preset_id": pid},
            headers=auth_headers,
        )
        assert put_unknown.status_code == 422

        # 6. Empty string preset_id normalizes to None
        put_clear = auth_client.put(
            "/api/prompts/provider-preset/chatgpt",
            json={"preset_id": ""},
            headers=auth_headers,
        )
        assert put_clear.status_code == 200
        assert put_clear.json()["preset_id"] is None
    finally:
        app.dependency_overrides.pop(verify_token, None)

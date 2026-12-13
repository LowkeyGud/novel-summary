"""Phase 4 API surface: presets, preview, quality settings, versions, feedback."""

from __future__ import annotations

from contracts.entities import ScrapeStatus, SummarySections


def _novel(repo):
    novel = repo.create_novel("https://fake.test/presets", title="Preset Novel")
    chapter = repo.upsert_chapter(
        novel.id,
        1,
        title="Chapter 1: Dawn",
        source_url="https://fake.test/presets/1",
        cleaned_text="The mist hung low over the stone bridge at dawn.",
    )
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    return novel, repo.get_chapter(novel.id, 1)


def test_presets_endpoint_lists_named_presets(auth_client):
    response = auth_client.get("/api/prompts/presets")
    assert response.status_code == 200
    body = response.json()
    ids = [row["id"] for row in body["presets"]]
    assert {"brief", "standard", "detailed", "plot_beats", "recap_returning",
            "character_focused", "spoiler_light"} <= set(ids)
    assert body["default_id"] == "standard"
    assert set(body["variables"]) == {
        "title", "index", "text", "novel", "language", "length_target"
    }
    assert "<summary>" in body["output_contract"]


def test_preset_can_be_customized_and_reset(auth_client):
    response = auth_client.put(
        "/api/prompts/presets/brief",
        json={"template": "Say what happens in chapter {index} in one sentence."},
    )
    assert response.status_code == 200
    assert response.json()["customized"] is True
    listed = auth_client.get("/api/prompts/presets").json()
    brief = next(row for row in listed["presets"] if row["id"] == "brief")
    assert brief["template"].startswith("Say what happens")

    # Empty template resets to the built-in text.
    reset = auth_client.put("/api/prompts/presets/brief", json={"template": ""})
    assert reset.status_code == 200
    assert reset.json()["customized"] is False
    assert "3 to 5 sentences" in reset.json()["template"]


def test_unknown_template_variable_is_rejected(auth_client):
    response = auth_client.put(
        "/api/prompts/presets/brief", json={"template": "Summarize {chapter_no}."}
    )
    assert response.status_code == 422
    assert "unknown template variable" in response.json()["detail"]


def test_preview_renders_the_prompt_without_the_ai(auth_client):
    response = auth_client.post(
        "/api/prompts/preview",
        json={
            "preset_id": "plot_beats",
            "chapter_index": 4,
            "chapter_title": "The Ferryman",
            "chapter_text": "The ferryman named his price in silver.",
            "language": "en",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["preset_id"] == "plot_beats"
    assert "chapter 4" in body["prompt"].lower()
    assert "The ferryman named his price" in body["prompt"]
    assert body["prompt_chars"] == len(body["prompt"])


def test_preview_rejects_unknown_preset(auth_client):
    response = auth_client.post(
        "/api/prompts/preview",
        json={"preset_id": "nope", "chapter_text": "text"},
    )
    assert response.status_code == 422


def test_novel_quality_settings_roundtrip(auth_client, repo):
    novel, _ = _novel(repo)
    default = auth_client.get(f"/api/novels/{novel.id}/quality")
    assert default.status_code == 200
    assert default.json()["preset_id"] == "standard"
    assert default.json()["glossary_enabled"] is False
    assert default.json()["batching_enabled"] is False

    updated = auth_client.put(
        f"/api/novels/{novel.id}/quality",
        json={
            "preset_id": "detailed",
            "output_language": "zh",
            "summary_length": "detailed",
            "glossary_enabled": True,
            "batching_enabled": True,
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["preset_id"] == "detailed"
    assert body["output_language"] == "zh"
    assert body["glossary_enabled"] is True
    assert body["batching_enabled"] is True

    invalid = auth_client.put(
        f"/api/novels/{novel.id}/quality", json={"preset_id": "nope"}
    )
    assert invalid.status_code == 422
    missing = auth_client.get("/api/novels/999999/quality")
    assert missing.status_code == 404


def test_versions_feedback_and_restore(auth_client, repo):
    novel, chapter = _novel(repo)
    repo.add_summary_version(
        chapter.id, novel.id, 1, "standard", "Older summary text.",
        sections=SummarySections(key_events=["bridge"]),
    )
    repo.add_summary_version(chapter.id, novel.id, 1, "brief", "Newer summary text.")

    history = auth_client.get(f"/api/summaries/chapters/{chapter.id}/versions")
    assert history.status_code == 200, history.text
    assert [row["version"] for row in history.json()["versions"]] == [2, 1]

    rated = auth_client.post(f"/api/summaries/chapters/{chapter.id}/feedback", json={"rating": 1})
    assert rated.status_code == 200
    assert rated.json()["rating"] == 1

    stats = auth_client.get("/api/prompts/stats").json()["stats"]
    brief = next(row for row in stats if row["preset_id"] == "brief")
    assert brief["up"] == 1
    assert brief["chapters"] == 1

    restored = auth_client.post(
        f"/api/summaries/chapters/{chapter.id}/regenerate", json={"restore_version": 1}
    )
    assert restored.status_code == 200
    body = restored.json()
    assert body["restored"] is True
    assert body["chapter"]["summary_text"] == "Older summary text."
    assert repo.get_chapter(novel.id, 1).summary_text == "Older summary text."

    missing = auth_client.post(
        f"/api/summaries/chapters/{chapter.id}/regenerate", json={"restore_version": 99}
    )
    assert missing.status_code == 404


def test_regenerate_queues_a_reader_job_with_the_preset(auth_client, repo):
    """Settings is the only preset control: a preset_id in the regenerate
    request is accepted but ignored (job carries no per-job preset)."""
    novel, chapter = _novel(repo)
    response = auth_client.post(
        f"/api/summaries/chapters/{chapter.id}/regenerate", json={"preset_id": "detailed"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["restored"] is False
    assert body["job"]["prompt_preset"] is None
    assert body["job"]["origin"] == "reader"
    assert "preset from settings" in body["detail"]


def test_quality_update_ignores_preset_id(auth_client, repo):
    """Per-novel preset removed: preset_id is accepted but never stored."""
    novel, _chapter = _novel(repo)
    res = auth_client.put(
        f"/api/novels/{novel.id}/quality",
        json={"preset_id": "brief", "output_language": "ja"},
    )
    assert res.status_code == 200
    assert res.json()["preset_id"] == "default"
    assert res.json()["output_language"] == "ja"
    stored = repo.get_novel_quality(novel.id)
    assert stored["prompt_preset"] is None


def test_quality_settings_keys_are_allowed(auth_client):
    ok = auth_client.put(
        "/api/settings", json={"key": "summarizer.quality_retries", "value": "1"}
    )
    assert ok.status_code == 200
    bad = auth_client.put(
        "/api/settings", json={"key": "summarizer.quality_retries", "value": "99"}
    )
    assert bad.status_code == 422
    ratio = auth_client.put(
        "/api/settings", json={"key": "summarizer.length_ratio_max", "value": "0.8"}
    )
    assert ratio.status_code == 200


def test_glossary_terms_are_user_editable(auth_client, repo):
    novel, _ = _novel(repo)
    empty = auth_client.get(f"/api/novels/{novel.id}/glossary")
    assert empty.status_code == 200 and empty.json()["terms"] == []

    added = auth_client.put(
        f"/api/novels/{novel.id}/glossary",
        json={"term": "Lin Feng", "definition": "the courier", "term_type": "character"},
    )
    assert added.status_code == 200
    assert added.json()["user_defined"] is True
    assert added.json()["term"] == "Lin Feng"

    listed = auth_client.get(f"/api/novels/{novel.id}/glossary").json()["terms"]
    assert [row["term"] for row in listed] == ["Lin Feng"]

    bad = auth_client.put(
        f"/api/novels/{novel.id}/glossary", json={"term": "", "term_type": "character"}
    )
    assert bad.status_code == 422

    removed = auth_client.delete(f"/api/novels/{novel.id}/glossary/Lin Feng")
    assert removed.status_code == 200
    missing = auth_client.delete(f"/api/novels/{novel.id}/glossary/Lin Feng")
    assert missing.status_code == 404

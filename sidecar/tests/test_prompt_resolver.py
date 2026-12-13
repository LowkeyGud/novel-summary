"""Prompt resolver precedence: Settings (provider) is the only control.

Regression coverage for the installed-app failure where a per-novel
``prompt_preset='default'`` (and legacy global settings) silently shadowed
the per-provider mapping picked in Settings → Providers.
"""

from __future__ import annotations

import json

from db.connection import connect
from summarizer.prompt_presets import DEFAULT_PROMPT_TEXT
from summarizer.prompt_resolver import resolve_prompt


def _seed_preset(repo, preset_id: str, template: str) -> None:
    with connect(repo.db_path) as conn:
        conn.execute(
            """
            INSERT INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (preset_id, preset_id, "", template, "", "en", "standard", 0, 0),
        )
        conn.commit()


def _seed_mapping(repo, provider_id: str, preset_id: str) -> None:
    with connect(repo.db_path) as conn:
        conn.execute(
            "INSERT INTO provider_preset_mappings (provider_id, preset_id) VALUES (?, ?)",
            (provider_id, preset_id),
        )
        conn.commit()


def _apply_gemini(repo) -> None:
    repo.set_setting(
        "summarizer.provider",
        json.dumps(
            {
                "id": "gemini",
                "name": "Google Gemini",
                "url": "https://gemini.google.com/app",
                "selectors": {
                    "input": "textarea",
                    "send_button": "#send",
                    "response_container": ".reply",
                },
                "timing": {
                    "min_interval_seconds": 15,
                    "cooldown_calls": 5,
                    "cooldown_seconds": 120,
                    "daily_quota": 30,
                    "response_stability_polls": 3,
                },
            }
        ),
    )
    repo.set_setting("summarizer.provider_id", json.dumps("gemini"))


def test_provider_mapping_wins_over_legacy_globals_and_novel_values(repo):
    _apply_gemini(repo)
    _seed_preset(repo, "custom_prov", "PROVIDER TEMPLATE: {text}")
    _seed_mapping(repo, "gemini", "custom_prov")
    repo.set_setting("summarizer.prompt_template", json.dumps("custom"))
    repo.set_setting("summarizer.custom_prompt", json.dumps("LEGACY GLOBAL"))

    resolved = resolve_prompt(repo, provider_id="gemini")
    assert resolved.source == "provider"
    assert resolved.preset_id == "custom_prov"
    assert resolved.template == "PROVIDER TEMPLATE: {text}"


def test_active_provider_resolved_when_provider_id_omitted(repo):
    _apply_gemini(repo)
    _seed_preset(repo, "custom_prov", "PROVIDER TEMPLATE: {text}")
    _seed_mapping(repo, "gemini", "custom_prov")

    resolved = resolve_prompt(repo)
    assert resolved.source == "provider"
    assert resolved.preset_id == "custom_prov"


def test_mapping_to_default_falls_through_to_default_stage(repo):
    _apply_gemini(repo)
    _seed_preset(repo, "default", DEFAULT_PROMPT_TEXT)
    _seed_mapping(repo, "gemini", "default")

    resolved = resolve_prompt(repo, provider_id="gemini")
    assert resolved.source == "default"
    assert resolved.preset_id is None
    assert resolved.template is None


def test_edited_builtin_default_row_is_honored(repo):
    _seed_preset(repo, "default", "EDITED DEFAULT TEMPLATE: {text}")

    resolved = resolve_prompt(repo, provider_id="gemini")
    assert resolved.source == "default"
    assert resolved.preset_id == "default"
    assert resolved.template == "EDITED DEFAULT TEMPLATE: {text}"


def test_legacy_global_below_provider_but_above_default(repo):
    repo.set_setting("summarizer.prompt_template", json.dumps("custom"))
    repo.set_setting("summarizer.custom_prompt", json.dumps("LEGACY GLOBAL TEMPLATE"))

    resolved = resolve_prompt(repo, provider_id="gemini")
    assert resolved.source == "global"
    assert resolved.template == "LEGACY GLOBAL TEMPLATE"


def test_legacy_global_template_name_still_resolves(repo):
    # bullet_points is both a legacy template name and an alias collapsing
    # to "default" in normalize_preset_id; as a global setting it keeps its
    # historical rendering instead of being skipped.
    repo.set_setting("summarizer.prompt_template", json.dumps("bullet_points"))

    resolved = resolve_prompt(repo, provider_id="gemini")
    assert resolved.source == "global"
    assert resolved.preset_id == "bullet_points"
    assert resolved.template is None


def test_explicit_text_wins_verbatim(repo):
    resolved = resolve_prompt(repo, explicit_custom_prompt="ONE OFF: {text}")
    assert resolved.source == "job"
    assert resolved.template == "ONE OFF: {text}"


def test_migration_0066_guard_clears_novel_preset_columns(repo):
    from db.connection import _clear_novel_preset_columns_guarded

    novel = repo.create_novel("https://example.com/novel/m66", title="Legacy Novel")
    repo.update_novel_quality(novel.id, prompt_preset="default")
    with connect(repo.db_path) as conn:
        conn.execute("UPDATE novels SET default_preset_id = 'custom_x' WHERE id = ?", (novel.id,))
        conn.commit()
        _clear_novel_preset_columns_guarded(conn)
        conn.commit()
    stored = repo.get_novel_quality(novel.id)
    assert stored["prompt_preset"] is None
    novel_after = repo.get_novel(novel.id)
    assert novel_after.default_preset_id is None

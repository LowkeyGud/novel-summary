"""Tests for per-job prompt, preset, and provider overrides (CreateJobDialog)."""

from __future__ import annotations

import json

from contracts.entities import CreateJobRequest, OutputMode, ScrapeStatus
from db.connection import connect
from jobs.snapshot import resolve_job_snapshot
from summarizer.batcher import summarize_chapters
from summarizer.config import load_provider_config
from summarizer.guard import AntiAbuseGuard
from tests.fake_browser import FakeProvider, VirtualClock


def test_load_provider_config_respects_provider_id_override(repo):
    # Global active provider is chatgpt
    repo.set_setting(
        "summarizer.provider",
        json.dumps({"id": "chatgpt", "name": "ChatGPT", "url": "https://chatgpt.com"}),
    )
    active = load_provider_config(repo)
    assert active.id == "chatgpt"

    # Requesting gemini resolves gemini preset without mutating global setting
    override = load_provider_config(repo, provider_id="gemini")
    assert override.id == "gemini"
    assert "gemini.google.com" in override.url
    assert load_provider_config(repo).id == "chatgpt"


def test_resolve_job_snapshot_preserves_settings_preset_and_provider(repo):
    novel = repo.create_novel("https://example.com/novel/ov1", title="Override Novel")
    with connect(repo.db_path) as conn:
        conn.execute(
            """
            INSERT INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            ("custom_my_style", "My Style", "", "Focus on magic system in {title}: {text}", "", "ja", "detailed", 0),
        )
        conn.commit()

    req = CreateJobRequest(
        novel_id=novel.id,
        start_chapter_index=1,
        end_chapter_index=2,
        output_mode=OutputMode.SUMMARY,
        preset_id="custom_my_style",
        provider_id="deepseek",
        language="ja",
    )
    # Settings is the only preset control: a per-job preset_id in the
    # request is ignored (no provider mapping for deepseek -> default),
    # while per-job provider/language overrides still apply.
    snap = resolve_job_snapshot(repo, req)
    assert snap.preset_id == "detailed_prose"
    assert snap.custom_prompt is None
    assert snap.provider_id == "deepseek"
    assert snap.language == "ja"


async def test_summarize_chapters_uses_custom_directive_and_placeholders(repo):
    novel = repo.create_novel("https://example.com/novel/ov2", title="Jade Seal")
    ch = repo.upsert_chapter(
        novel.id,
        1,
        title="The Courtyard",
        cleaned_text=(
            "The hero walked north through the valley of stone markers, crossed the river "
            "at the old ford, and traded bread for gossip about the mountain pass."
        ),
    )
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)

    cfg = load_provider_config(repo)
    vclock = VirtualClock()
    guard = AntiAbuseGuard(
        cfg,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )
    summary_reply = (
        "In Jade Seal chapter 1, the protagonist travels north across the old ford "
        "and gathers crucial intelligence about the mountain pass."
    )
    provider = FakeProvider(responses=[summary_reply])

    result = await summarize_chapters(
        [ch],
        repo=repo,
        novel_id=novel.id,
        config=cfg,
        provider=provider,
        guard=guard,
        prompt_template="custom_my_style",
        custom_directive="CUSTOM_DIRECTIVE {{novel_title}} #{{chapter_index}} ({{chapter_title}}): {{chapter_text}}",
    )

    assert result.saved == 1
    sent_prompt = provider.sent[0][1]
    assert sent_prompt.startswith("CUSTOM_DIRECTIVE Jade Seal #1 (The Courtyard): The hero walked north")


# ---------------------------------------------------------------------------
# Per-provider prompt presets (regression: provider mapping was ignored)
# ---------------------------------------------------------------------------

_PROVIDER_CFG = {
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


def _seed_preset_and_mapping(repo, preset_id: str, template: str, provider_id: str = "gemini") -> None:
    with connect(repo.db_path) as conn:
        conn.execute(
            """
            INSERT INTO prompt_presets
            (id, name, description, template, output_contract, default_language, default_length, sort_order, is_builtin)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (preset_id, preset_id, "", template, "", "en", "standard", 0),
        )
        conn.execute(
            "INSERT INTO provider_preset_mappings (provider_id, preset_id) VALUES (?, ?)",
            (provider_id, preset_id),
        )
        conn.commit()


def test_snapshot_provider_mapping_beats_legacy_global_settings(repo):
    """Regression (installed-app shape): legacy summarizer.prompt_template=
    "custom" + summarizer.custom_prompt in the DB must NOT shadow the
    per-provider mapping the user picked in Settings -> Providers."""
    novel = repo.create_novel("https://example.com/novel/ov3", title="Provider Prompt Novel")
    repo.set_setting("summarizer.provider", json.dumps(_PROVIDER_CFG))
    repo.set_setting("summarizer.provider_id", json.dumps("gemini"))
    repo.set_setting("summarizer.prompt_template", json.dumps("custom"))
    repo.set_setting(
        "summarizer.custom_prompt",
        json.dumps("LEGACY GLOBAL TEMPLATE in detailed chronological bullet points:"),
    )
    _seed_preset_and_mapping(repo, "custom_lines", "PROVIDER TEMPLATE MARKER fifteen lines: {text}")

    snap = resolve_job_snapshot(
        repo,
        CreateJobRequest(
            novel_id=novel.id, start_chapter_index=1, end_chapter_index=2,
            output_mode=OutputMode.SUMMARY,
        ),
    )
    assert snap.provider_id == "gemini"
    assert snap.custom_prompt == "PROVIDER TEMPLATE MARKER fifteen lines: {text}"
    assert snap.preset_id == "custom_lines"


def test_snapshot_provider_mapping_survives_wiped_provider_id(repo):
    """Settings Save rewrites summarizer.provider without an "id" key; the
    provenance row (summarizer.provider_id) must still resolve the mapping."""
    novel = repo.create_novel("https://example.com/novel/ov4", title="Wiped Id Novel")
    wiped = {k: v for k, v in _PROVIDER_CFG.items() if k != "id"}
    repo.set_setting("summarizer.provider", json.dumps(wiped))
    repo.set_setting("summarizer.provider_id", json.dumps("gemini"))
    _seed_preset_and_mapping(repo, "custom_lines2", "WIPED ID TEMPLATE: {text}")

    snap = resolve_job_snapshot(
        repo,
        CreateJobRequest(
            novel_id=novel.id, start_chapter_index=1, end_chapter_index=2,
            output_mode=OutputMode.SUMMARY,
        ),
    )
    assert snap.provider_id == "gemini"
    assert snap.custom_prompt == "WIPED ID TEMPLATE: {text}"
    assert snap.preset_id == "custom_lines2"


def test_snapshot_novel_preset_ignored_provider_wins(repo):
    """Per-novel presets were removed (Settings is the only control): even a
    stored custom novel preset — and the installed-app shape where the novel
    carries prompt_preset='default' — must not shadow the provider mapping."""
    repo.set_setting("summarizer.provider", json.dumps(_PROVIDER_CFG))
    repo.set_setting("summarizer.provider_id", json.dumps("gemini"))
    _seed_preset_and_mapping(repo, "custom_prov", "PROVIDER TEMPLATE: {text}")
    _seed_preset_and_mapping(repo, "custom_nov", "NOVEL TEMPLATE: {text}", provider_id="chatgpt")

    for slug, stored in (("ov5", "custom_nov"), ("ov5b", "default")):
        novel = repo.create_novel(f"https://example.com/novel/{slug}", title=f"Novel {slug}")
        repo.update_novel_quality(novel.id, prompt_preset=stored)
        snap = resolve_job_snapshot(
            repo,
            CreateJobRequest(
                novel_id=novel.id, start_chapter_index=1, end_chapter_index=2,
                output_mode=OutputMode.SUMMARY,
            ),
        )
        assert snap.custom_prompt == "PROVIDER TEMPLATE: {text}", stored
        assert snap.preset_id == "custom_prov", stored


def _guard_for(repo, cfg):
    vclock = VirtualClock()
    return AntiAbuseGuard(
        cfg,
        repo,
        clock=vclock,
        wall_clock=vclock,
        sleeper=vclock.virtual_sleeper(),
        jitter_sampler=lambda: 0.0,
    )


async def test_batched_chapters_use_custom_directive(repo):
    """Batching packs short chapters into one message; the custom directive
    must still reach the chat instead of the fixed batch style."""
    novel = repo.create_novel("https://example.com/novel/ov6", title="Batch Marker Novel")
    text1 = (
        "The hero walked north through the valley of stone markers, crossed the river "
        "at the old ford, and traded bread for gossip about the mountain pass."
    )
    text2 = (
        "At dusk the hero reached the shrine above the river and read the wall markings "
        "that pointed him toward the grain magistrate estate beyond the hills."
    )
    ch1 = repo.upsert_chapter(novel.id, 1, title="The Courtyard", cleaned_text=text1)
    ch2 = repo.upsert_chapter(novel.id, 2, title="The Shrine", cleaned_text=text2)
    for ch in (ch1, ch2):
        repo.update_chapter_scrape_status(novel.id, ch.chapter_index, ScrapeStatus.SCRAPED)
    repo.update_novel_quality(novel.id, batching_enabled=1)

    cfg = load_provider_config(repo)
    raw = (
        '<chapter index="1">\n<summary>The hero crosses the ford in chapter 1, '
        'trades bread for gossip and follows the shrine markings north toward '
        'the magistrate estate.</summary></chapter>'
        '<chapter index="2">\n<summary>The hero reaches the shrine in chapter 2, '
        'reads the wall markings and learns who watches the mountain pass '
        'this season.</summary></chapter>'
    )
    provider = FakeProvider(responses=[raw])

    result = await summarize_chapters(
        [ch1, ch2],
        repo=repo,
        novel_id=novel.id,
        config=cfg,
        provider=provider,
        guard=_guard_for(repo, cfg),
        prompt_template="custom",
        custom_directive="BATCH MARKER DIRECTIVE: always fifteen lines",
    )

    assert result.saved == 2
    assert "BATCH MARKER DIRECTIVE" in provider.sent[0][1]


async def test_long_chapter_parts_use_custom_directive(repo):
    """Split long chapters: every part prompt (and the merge) must carry the
    custom directive, not the built-in default template."""
    from summarizer.chunking import split_chapter_parts

    novel = repo.create_novel("https://example.com/novel/ov7", title="Long Marker Novel")
    text = (
        "The hero walked north through the valley of stone markers and traded bread "
        "for gossip about the mountain pass at the old ford. "
    ) * 30
    ch = repo.upsert_chapter(novel.id, 1, title="The Long Road", cleaned_text=text)
    repo.update_chapter_scrape_status(novel.id, 1, ScrapeStatus.SCRAPED)
    repo.set_setting("summarizer.long_chapter_chars", "2000")
    repo.set_setting("summarizer.part_chars", "1000")

    parts = split_chapter_parts(text, 1000)
    merged = (
        "The hero walks north through the valley of stone markers, crosses the river "
        "at the old ford, and trades bread for gossip about the mountain pass while "
        "following the shrine markings toward the grain magistrate estate."
    )
    responses = [
        f"Part {i} summary: the hero crosses the valley and trades bread for gossip "
        "at the old ford while following the shrine markings north."
        for i in range(len(parts))
    ] + [merged]
    cfg = load_provider_config(repo)
    provider = FakeProvider(responses=responses)

    result = await summarize_chapters(
        [ch],
        repo=repo,
        novel_id=novel.id,
        config=cfg,
        provider=provider,
        guard=_guard_for(repo, cfg),
        prompt_template="custom",
        custom_directive="LONG MARKER DIRECTIVE: fifteen lines only",
    )

    assert result.saved == 1
    assert len(provider.sent) == len(parts) + 1
    for _page, prompt in provider.sent[:-1]:
        assert "LONG MARKER DIRECTIVE" in prompt
    assert "LONG MARKER DIRECTIVE" in provider.sent[-1][1]
    assert "Merge them into a single summary" in provider.sent[-1][1]

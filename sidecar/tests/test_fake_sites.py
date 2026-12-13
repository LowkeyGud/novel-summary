"""Tests for the local HTTP fake AI chat site and fake novel site."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from contracts.entities import ScrapeStatus
from scraper.runner import scrape_range
from scraper.toc import guess_novel_title, parse_toc_html
from summarizer.config import parse_provider_config, split_selector_list


def _jsdom_node_modules() -> Path | None:
    candidate = Path(__file__).resolve().parents[2] / "frontend" / "node_modules"
    return candidate if (candidate / "jsdom" / "package.json").is_file() else None


def _run_js(script: str) -> dict:
    node_modules = _jsdom_node_modules()
    assert shutil.which("node") is not None and node_modules is not None
    env = os.environ.copy()
    env["NODE_PATH"] = str(node_modules)
    proc = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=20,
        check=True,
    )
    return json.loads(proc.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------------------
# Fake AI chat site (HTTP + DOM/JS interactions)
# ---------------------------------------------------------------------------


def test_fake_ai_chat_served_over_http(fake_sites_server) -> None:
    resp = httpx.get(fake_sites_server.ai_url(mode="normal"), timeout=5.0)
    assert resp.status_code == 200
    assert "Fake AI Chat" in resp.text
    assert "Regenerate" in resp.text
    assert "Copy response" in resp.text
    assert 'aria-label="Stop"' in resp.text


@pytest.mark.skipif(
    shutil.which("node") is None or _jsdom_node_modules() is None,
    reason="node + jsdom not available",
)
def test_fake_ai_chat_streaming_stop_regenerate_copy_and_modes(fake_sites_server) -> None:
    cfg = parse_provider_config(None)
    input_sel = split_selector_list(cfg.selectors.input)[0]
    send_sel = split_selector_list(cfg.selectors.send_button)[0]
    resp_sel = split_selector_list(cfg.selectors.response_container)[0]
    stop_sel = split_selector_list(cfg.selectors.stop_button)[0]

    normal_html = httpx.get(fake_sites_server.ai_url(mode="normal", chunk_ms=10), timeout=5.0).text
    script = f"""
    const {{ JSDOM }} = require('jsdom');
    (async () => {{
      const dom = new JSDOM({json.dumps(normal_html)}, {{
        url: {json.dumps(fake_sites_server.ai_url(mode="normal", chunk_ms=10))},
        runScripts: 'dangerously'
      }});
      const doc = dom.window.document;
      const input = doc.querySelector({json.dumps(input_sel)});
      const send = doc.querySelector({json.dumps(send_sel)});
      input.value = 'Summarize chapter one about the river crossing.';
      send.click();

      const streamingStopVisible = !doc.querySelector({json.dumps(stop_sel)}).classList.contains('hidden');
      await new Promise((r) => setTimeout(r, 150));

      const replyEl = doc.querySelector({json.dumps(resp_sel)});
      const firstText = replyEl.textContent;
      const completeAttr = replyEl.getAttribute('data-complete');

      doc.querySelector('button[aria-label="Copy response"]').click();
      const copied = dom.window.__fakeChat.copiedText;

      doc.querySelector('button[aria-label="Regenerate"]').click();
      // Click stop immediately to verify stop button aborts mid-stream.
      doc.querySelector({json.dumps(stop_sel)}).click();
      const stoppedStreaming = dom.window.__fakeChat.streaming;
      const regenCount = dom.window.__fakeChat.regenerations;

      console.log(JSON.stringify({{
        streamingStopVisible,
        firstText,
        completeAttr,
        copied,
        stoppedStreaming,
        regenCount
      }}));
    }})();
    """
    out = _run_js(script)
    assert out["streamingStopVisible"] is True
    assert out["completeAttr"] == "true"
    assert "Summary (v1):" in out["firstText"]
    assert out["copied"] == out["firstText"]
    assert out["stoppedStreaming"] is False
    assert out["regenCount"] == 1


@pytest.mark.skipif(
    shutil.which("node") is None or _jsdom_node_modules() is None,
    reason="node + jsdom not available",
)
@pytest.mark.parametrize("mode", ["quota_exceeded", "login_wall", "selector_break"])
def test_fake_ai_chat_failure_modes(fake_sites_server, mode: str) -> None:
    cfg = parse_provider_config(None)
    input_sels = split_selector_list(cfg.selectors.input)
    resp_sels = split_selector_list(cfg.selectors.response_container)
    html = httpx.get(fake_sites_server.ai_url(mode=mode), timeout=5.0).text

    script = f"""
    const {{ JSDOM }} = require('jsdom');
    const dom = new JSDOM({json.dumps(html)}, {{
      url: {json.dumps(fake_sites_server.ai_url(mode=mode))},
      runScripts: 'dangerously'
    }});
    const doc = dom.window.document;
    const inputCount = {json.dumps(input_sels)}.reduce((n, s) => n + doc.querySelectorAll(s).length, 0);
    const respCount = {json.dumps(resp_sels)}.reduce((n, s) => n + doc.querySelectorAll(s).length, 0);
    const bodyText = doc.body.textContent;
    const loginVisible = !doc.getElementById('login-wall').classList.contains('hidden');
    const quotaVisible = !doc.getElementById('quota-wall').classList.contains('hidden');
    console.log(JSON.stringify({{ inputCount, respCount, bodyText, loginVisible, quotaVisible }}));
    """
    out = _run_js(script)
    if mode == "quota_exceeded":
        assert out["quotaVisible"] is True
        assert "quota exceeded" in out["bodyText"].lower()
    elif mode == "login_wall":
        assert out["loginVisible"] is True
        assert "log in" in out["bodyText"].lower()
    elif mode == "selector_break":
        assert out["inputCount"] == 0
        assert out["respCount"] == 0


# ---------------------------------------------------------------------------
# Fake novel site (paginated TOC, ads, broken chapters via real HTTP)
# ---------------------------------------------------------------------------


async def test_fake_novel_site_paginated_toc_ads_and_broken_chapters(
    fake_sites_server, repo, temp_data_dir, monkeypatch
) -> None:
    from scraper import rate_limiter as rl_mod

    monkeypatch.setattr(rl_mod, "_default_limiter", rl_mod.RateLimiter(min_interval=0, jitter=0))

    # Fetch all 3 TOC pages over local HTTP
    all_entries = []
    title = None
    for page in (1, 2, 3):
        resp = httpx.get(fake_sites_server.novel_url(page=page), timeout=5.0)
        assert resp.status_code == 200
        if title is None:
            title = guess_novel_title(resp.text)
        entries = parse_toc_html(resp.text, fake_sites_server.novel_url(page=page))
        all_entries.extend(entries)

    assert title == "Chronicles of the Test Harness"
    assert len(all_entries) == 6

    novel = repo.create_novel(fake_sites_server.novel_url(), title=title, author="Test Author")
    for idx, entry in enumerate(all_entries, start=1):
        repo.upsert_chapter(novel.id, idx, title=entry.title, source_url=entry.url)

    # Scrape all 6 chapters via the real scraper pipeline against local HTTP
    result = await scrape_range(repo, novel.id, 1, 6)
    assert result.requested == 6
    assert result.scraped == 4
    assert result.failed == 2

    failures = {f.chapter_index: f.error_code for f in result.failures}
    assert failures == {5: "HTTP_404", 6: "EMPTY_CONTENT"}

    chapters = repo.get_chapters(novel.id)
    for ch in chapters[:4]:
        assert ch.scrape_status == ScrapeStatus.SCRAPED
        assert ch.cleaned_text is not None
        assert "Advertisement:" not in ch.cleaned_text
        assert "Translator's Note" not in ch.cleaned_text
        assert "Previous Chapter" not in ch.cleaned_text
        assert len(ch.cleaned_text) > 100

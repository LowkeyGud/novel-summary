"""Tests for editable JSON ProviderProfiles and resilient semantic locators."""

from __future__ import annotations

import json
from pathlib import Path

from summarizer.config import ProviderProfile, parse_provider_config
from summarizer.locators import (
    css_only_alternatives,
    is_css_selector,
    locate_first,
    resolve_locator,
)
from summarizer.presets import (
    BUILTIN_PRESETS,
    all_presets,
    builtin_profiles_dir,
    export_preset_payload,
    preset_config,
)
from tests.fake_browser import FakePage


def test_starter_json_profiles_exist_and_parse_as_provider_profile() -> None:
    folder = builtin_profiles_dir()
    files = sorted(folder.glob("*.json"))
    assert len(files) >= 4
    for file in files:
        raw = json.loads(file.read_text(encoding="utf-8"))
        assert raw.get("may_need_selector_updates") is True
        assert "selector updates" in (raw.get("note") or "").lower()
        profile = ProviderProfile.model_validate(raw)
        assert profile.url.startswith("http")
        assert profile.selectors.input
        assert profile.selectors.send_button
        assert profile.selectors.response_container

    assert {"chatgpt", "duck-ai", "gemini", "claude", "deepseek"} <= set(BUILTIN_PRESETS)


def test_user_disk_profiles_add_and_override(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_PROFILES_DIR", str(tmp_path))
    custom = {
        "id": "my-local-chat",
        "name": "My Local Chat",
        "url": "http://127.0.0.1:9999/ai",
        "selectors": {
            "input": "textarea",
            "send_button": "button[type='submit']",
            "response_container": ".assistant-message",
        },
        "input_strategy": "cdp_paste",
        "new_chat_every_n": 5,
    }
    (tmp_path / "my-local-chat.json").write_text(json.dumps(custom), encoding="utf-8")

    presets = all_presets([])
    found = next((p for p in presets if p["id"] == "my-local-chat"), None)
    assert found is not None
    assert found["builtin"] is False
    exported = export_preset_payload(found)
    assert exported["input_strategy"] == "cdp_paste"
    assert exported["new_chat_every_n"] == 5

    cfg = parse_provider_config(json.dumps(preset_config(found, include_profile=True)))
    assert cfg.input_strategy == "cdp_paste"
    assert cfg.new_chat_every_n == 5


def test_is_css_selector_filters_playwright_semantic_locators() -> None:
    assert is_css_selector("#prompt-textarea") is True
    assert is_css_selector("[data-testid='send-button']") is True
    assert is_css_selector("role=button[name='Send']") is False
    assert is_css_selector("label=Chat input") is False
    assert is_css_selector("placeholder=Ask anything") is False
    assert is_css_selector("text=New chat") is False
    assert is_css_selector("button:has-text('New Chat')") is False
    assert css_only_alternatives(
        ["role=button[name='Send']", "button[type='submit']", "text=Send"]
    ) == ["button[type='submit']"]


def test_resolve_locator_uses_playwright_semantic_methods_when_available() -> None:
    calls: list[tuple[str, tuple, dict]] = []

    class SemanticPage:
        def get_by_role(self, role: str, **kwargs):
            calls.append(("role", (role,), kwargs))
            return f"loc:role:{role}:{kwargs}"

        def get_by_label(self, label: str):
            calls.append(("label", (label,), {}))
            return f"loc:label:{label}"

        def get_by_placeholder(self, text: str):
            calls.append(("placeholder", (text,), {}))
            return f"loc:placeholder:{text}"

        def get_by_text(self, text: str):
            calls.append(("text", (text,), {}))
            return f"loc:text:{text}"

        def locator(self, sel: str):
            calls.append(("css", (sel,), {}))
            return f"loc:css:{sel}"

    page = SemanticPage()
    assert resolve_locator(page, 'role=button[name="Send"]') == "loc:role:button:{'name': 'Send'}"
    assert resolve_locator(page, "label=Message box") == "loc:label:Message box"
    assert resolve_locator(page, "placeholder=Ask anything") == "loc:placeholder:Ask anything"
    assert resolve_locator(page, "text=New chat") == "loc:text:New chat"
    assert resolve_locator(page, "textarea#chat") == "loc:css:textarea#chat"


async def test_locate_first_fallback_and_prefer_visible() -> None:
    page = FakePage(
        selector_counts={"#hidden": 1, "#visible": 1},
        visible={"#hidden": False, "#visible": True},
    )
    match = await locate_first(page, ["#missing", "#hidden", "#visible"], prefer_visible=True)
    assert match.ok is True
    assert match.matched == "#visible"
    assert match.visible is True

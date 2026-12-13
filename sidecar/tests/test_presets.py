"""Provider preset tests: Duck.ai selectors + the guarded built-in refresh."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, Optional

from summarizer.presets import (
    BUILTIN_PRESETS,
    _PREVIOUS_BUILTINS,
    preset_config,
    refresh_applied_builtin,
)


class FakeRepo:
    """Minimal settings store (get_setting/set_setting only)."""

    def __init__(self, values: Optional[Dict[str, str]] = None) -> None:
        self.values: Dict[str, str] = dict(values or {})
        self.writes: list[tuple[str, str]] = []

    def get_setting(self, key: str) -> Any:
        if key not in self.values:
            return None
        return SimpleNamespace(key=key, value=self.values[key])

    def set_setting(self, key: str, value: str) -> Any:
        self.values[key] = value
        self.writes.append((key, value))
        return SimpleNamespace(key=key, value=value)


def _stored(config: Dict[str, Any]) -> str:
    return json.dumps(config, indent=2)


def test_duck_ai_preset_matches_the_live_dom():
    selectors = BUILTIN_PRESETS["duck-ai"]["selectors"]
    assert "textarea[name='user-prompt']" in selectors["input"]
    assert "button[aria-label='Send']" in selectors["send_button"]
    assert "button[aria-label='Ask']" in selectors["send_button"]
    assert "[data-activeresponse]" in selectors["response_container"]
    assert "Stop generating" in selectors["stop_button"]
    assert selectors["login_indicator"] == ""  # guest mode


def test_refresh_upgrades_an_untouched_old_duck_ai_config():
    repo = FakeRepo({"summarizer.provider": _stored(_PREVIOUS_BUILTINS["duck-ai"])})
    assert refresh_applied_builtin(repo) is True
    written = json.loads(repo.values["summarizer.provider"])
    assert written == preset_config(BUILTIN_PRESETS["duck-ai"])
    # Idempotent: a second startup does nothing.
    assert refresh_applied_builtin(repo) is False


def test_refresh_upgrades_when_the_settings_ui_dropped_a_timing_key():
    """The real install shape: old selectors, provider_id custom, no
    stall_grace_seconds. Selectors are upgraded; timing edits are preserved."""
    stored = json.loads(json.dumps(_PREVIOUS_BUILTINS["duck-ai"]))
    stored["timing"].pop("stall_grace_seconds", None)
    repo = FakeRepo({
        "summarizer.provider": _stored(stored),
        "summarizer.provider_id": json.dumps("custom"),
    })
    assert refresh_applied_builtin(repo) is True
    written = json.loads(repo.values["summarizer.provider"])
    assert written["selectors"] == preset_config(BUILTIN_PRESETS["duck-ai"])["selectors"]
    assert "stall_grace_seconds" not in written["timing"]  # user's row kept
    assert written["timing"]["min_interval_seconds"] == 25


def test_refresh_does_not_touch_a_foreign_url_with_old_selectors():
    stored = json.loads(json.dumps(_PREVIOUS_BUILTINS["duck-ai"]))
    stored["url"] = "https://my-other-chat.example/"
    repo = FakeRepo({"summarizer.provider": _stored(stored)})
    assert refresh_applied_builtin(repo) is False
    assert repo.writes == []


def test_refresh_works_when_the_settings_ui_marked_it_custom():
    """Saving in Settings flips provider_id to custom; the config is the proof."""
    repo = FakeRepo({
        "summarizer.provider": _stored(_PREVIOUS_BUILTINS["duck-ai"]),
        "summarizer.provider_id": json.dumps("custom"),
    })
    assert refresh_applied_builtin(repo) is True
    assert json.loads(repo.values["summarizer.provider"])["selectors"]["input"].startswith(
        "textarea[name='user-prompt']"
    )


def test_refresh_never_clobbers_a_hand_edited_config():
    edited = json.loads(json.dumps(_PREVIOUS_BUILTINS["duck-ai"]))
    edited["selectors"]["input"] = "textarea#my-own"
    repo = FakeRepo({"summarizer.provider": _stored(edited)})
    assert refresh_applied_builtin(repo) is False
    assert json.loads(repo.values["summarizer.provider"])["selectors"]["input"] == "textarea#my-own"
    assert repo.writes == []


def test_refresh_is_a_noop_for_other_or_missing_configs():
    assert refresh_applied_builtin(FakeRepo()) is False
    assert refresh_applied_builtin(None) is False
    current = preset_config(BUILTIN_PRESETS["duck-ai"])
    repo = FakeRepo({"summarizer.provider": _stored(current)})
    assert refresh_applied_builtin(repo) is False
    assert repo.writes == []


def test_refresh_survives_corrupt_rows():
    repo = FakeRepo({"summarizer.provider": "{not json"})
    assert refresh_applied_builtin(repo) is False
    assert repo.writes == []

"""Browser selection (Round 1 Task 2): detection, choice resolution, validation.

The app drives the USER'S installed browsers — detection must find real
installs on this machine (Edge ships with Windows), choices resolve into
Playwright launch args, and validation must actually LAUNCH (a file that
exists can still fail to start).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import browser_registry as br
from browser_registry import (
    BrowserInstall,
    ResolvedBrowser,
    choice_from_payload,
    detect_installed_browsers,
    read_choice,
    resolve_browser,
    validate_browser,
)


# ---------------------------------------------------------------------------
# Detection (real machine — Edge ships with Windows 10/11)
# ---------------------------------------------------------------------------


def test_detect_finds_a_real_install() -> None:
    installs = detect_installed_browsers()
    assert installs, "no Chromium browser detected on this machine"
    assert all(i.path and Path(i.path).is_file() for i in installs)
    ids = [i.id for i in installs]
    assert len(ids) == len(set(ids)), "duplicate install ids"
    # Edge ships with Windows: it should be present somewhere.
    assert any(i.browser == "msedge" for i in installs)


def test_detected_version_is_plausible() -> None:
    installs = detect_installed_browsers()
    with_version = [i for i in installs if i.version]
    assert with_version, "no install reported an exe version"
    version = with_version[0].version
    assert version[0].isdigit() and "." in version


def test_detection_is_stable_and_sorted() -> None:
    installs = detect_installed_browsers()
    again = detect_installed_browsers()
    assert [i.id for i in installs] == [i.id for i in again]
    stables = [i for i in installs if i.channel == "stable"]
    prereleases = [i for i in installs if i.channel != "stable"]
    if stables and prereleases:
        assert installs.index(stables[0]) < installs.index(prereleases[0])


def test_file_version_handles_non_exe(tmp_path: Path) -> None:
    junk = tmp_path / "not-an-exe.txt"
    junk.write_text("hello", encoding="utf-8")
    assert br._file_version(str(junk)) is None
    assert br._file_version(str(tmp_path / "missing.exe")) is None


# ---------------------------------------------------------------------------
# Choice payload normalization
# ---------------------------------------------------------------------------


def test_choice_from_payload_variants() -> None:
    assert choice_from_payload({"mode": "auto"}) == {"mode": "auto"}
    assert choice_from_payload({"mode": "browser", "id": "chrome-stable"}) == {
        "mode": "browser",
        "id": "chrome-stable",
    }
    assert choice_from_payload({"mode": "custom", "path": " C:\\b\\x.exe "}) == {
        "mode": "custom",
        "path": "C:\\b\\x.exe",
    }


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "auto",
        {},
        {"mode": "nope"},
        {"mode": "browser"},
        {"mode": "browser", "id": "  "},
        {"mode": "custom"},
        {"mode": "custom", "path": ""},
    ],
)
def test_choice_from_payload_rejects_garbage(payload) -> None:
    with pytest.raises(ValueError):
        choice_from_payload(payload)


# ---------------------------------------------------------------------------
# Resolution (choice read from the settings table)
# ---------------------------------------------------------------------------


def test_resolve_auto_without_settings(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))  # no db file
    resolved = resolve_browser("ai_automation")
    assert resolved.channel is None and resolved.executable_path is None
    assert resolved.profile_suffix == "" and resolved.source == "auto"


def test_resolve_explicit_browser(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    # Fake the settings row: a direct sqlite db with the settings table.
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO settings VALUES ('browser.ai_choice', ?)",
        (json.dumps({"mode": "browser", "id": "chrome-canary"}),),
    )
    conn.commit()
    conn.close()
    resolved = resolve_browser("ai_automation")
    if any(i.id == "chrome-canary" for i in detect_installed_browsers()):
        assert resolved.channel == "chrome-canary"  # no Playwright 'chrome-canary'? it exists
        assert resolved.profile_suffix == "chrome-canary"
        assert resolved.source == "browser"
    else:
        # Missing install falls back to auto.
        assert resolved.source == "auto"


def test_resolve_brave_uses_executable_path(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    fake_exe = tmp_path / "brave.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(
        br,
        "detect_installed_browsers",
        lambda: [
            BrowserInstall(
                id="brave-stable",
                browser="brave",
                channel="stable",
                path=str(fake_exe),
                version="1.70.0",
                label="Brave",
            )
        ],
    )
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO settings VALUES ('browser.scraper_choice', ?)",
        (json.dumps({"mode": "browser", "id": "brave-stable"}),),
    )
    conn.commit()
    conn.close()
    resolved = resolve_browser("scraper")
    assert resolved.channel is None  # Brave has no Playwright channel
    assert resolved.executable_path == str(fake_exe)
    assert resolved.profile_suffix == "brave-stable"


def test_resolve_custom_path(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    fake_exe = tmp_path / "custom-chromium.exe"
    fake_exe.write_bytes(b"MZ")
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO settings VALUES ('browser.ai_choice', ?)",
        (json.dumps({"mode": "custom", "path": str(fake_exe)}),),
    )
    conn.commit()
    conn.close()
    resolved = resolve_browser("ai_automation")
    assert resolved.channel is None
    assert resolved.executable_path == str(fake_exe)
    assert resolved.profile_suffix == "custom"
    assert resolved.source == "custom"


def test_resolve_falls_back_when_choice_broken(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO settings VALUES ('browser.ai_choice', ?)",
        (json.dumps({"mode": "custom", "path": str(tmp_path / "gone.exe")}),),
    )
    conn.commit()
    conn.close()
    resolved = resolve_browser("ai_automation")
    assert resolved.source == "auto"  # missing custom path → auto


def test_read_choice_survives_corrupt_row(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute("INSERT INTO settings VALUES ('browser.ai_choice', 'not-json{')")
    conn.commit()
    conn.close()
    assert read_choice("ai_automation") == {"mode": "auto"}


# ---------------------------------------------------------------------------
# Validation — must actually launch (injected factory, never a real one here)
# ---------------------------------------------------------------------------


async def test_validate_browser_launches_and_reports_version(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    calls: list[ResolvedBrowser] = []

    def fake_factory(resolved: ResolvedBrowser, profile_dir: Path):
        calls.append(resolved)

        async def launch():
            return (
                "Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
                None,
            )

        return launch

    result = await validate_browser("ai_automation", browser_id="msedge-stable", launch_factory=fake_factory)
    # Detection on this machine may or may not include a specific install,
    # but the validation contract holds either way.
    if any(i.id == "msedge-stable" for i in detect_installed_browsers()):
        assert result["ok"] is True
        assert result["version"] == "131.0.0.0"
        assert calls and calls[0].channel == "msedge"
    else:
        assert result["ok"] is False
        assert "not detected" in result["message"]


async def test_validate_browser_reports_launch_failure(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    fake_exe = tmp_path / "brave.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(
        br,
        "detect_installed_browsers",
        lambda: [
            BrowserInstall(
                id="brave-stable", browser="brave", channel="stable",
                path=str(fake_exe), version="1.70", label="Brave",
            )
        ],
    )

    def failing_factory(resolved: ResolvedBrowser, profile_dir: Path):
        async def launch():
            raise RuntimeError("browser exploded at launch")

        return launch

    result = await validate_browser("ai_automation", browser_id="brave-stable", launch_factory=failing_factory)
    assert result["ok"] is False
    assert "exploded" in result["message"]
    assert result["label"] == "Brave"


def test_version_from_user_agent_prefers_chrome_token() -> None:
    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.2903.86"
    )
    assert br._version_from_user_agent(ua) == "131.0.0.0"
    assert br._version_from_user_agent("") is None


# ---------------------------------------------------------------------------
# Settings API surface
# ---------------------------------------------------------------------------


def test_browser_choice_settings_accepted_and_rejected(auth_client, auth_headers) -> None:
    ok = auth_client.put(
        "/api/settings",
        headers=auth_headers,
        json={"key": "browser.ai_choice", "value": json.dumps({"mode": "auto"})},
    )
    assert ok.status_code == 200

    bad = auth_client.put(
        "/api/settings",
        headers=auth_headers,
        json={"key": "browser.ai_choice", "value": json.dumps({"mode": "nope"})},
    )
    assert bad.status_code == 422

    unknown = auth_client.put(
        "/api/settings",
        headers=auth_headers,
        json={"key": "browser.unknown_choice", "value": json.dumps({"mode": "auto"})},
    )
    assert unknown.status_code == 422


def test_browser_installations_endpoint(auth_client, auth_headers) -> None:
    response = auth_client.get("/api/browser/installations", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["browsers"], list)
    assert body["scraper_choice"]["mode"] in ("auto", "browser", "custom")
    assert body["ai_choice"]["mode"] in ("auto", "browser", "custom")
    for install in body["browsers"]:
        assert install["id"] and install["browser"] and install["path"]


def test_browser_validate_endpoint_rejects_bad_scope(auth_client, auth_headers) -> None:
    response = auth_client.post(
        "/api/browser/validate",
        headers=auth_headers,
        json={"scope": "printer"},
    )
    assert response.status_code == 422
    both = auth_client.post(
        "/api/browser/validate",
        headers=auth_headers,
        json={"scope": "scraper", "browser_id": "msedge-stable", "custom_path": "C:\\x.exe"},
    )
    assert both.status_code == 422


def test_prerequisites_report_active_ai_browser(auth_client, auth_headers, monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    response = auth_client.get("/api/system/prerequisites", headers=auth_headers)
    assert response.status_code == 200
    body = response.json()
    assert "active_ai_browser" in body["browser"]
    assert body["browser"]["active_ai_browser"]  # auto → "Auto (Edge or Chrome)"


# ---------------------------------------------------------------------------
# Session wiring: explicit choice isolates the profile dir
# ---------------------------------------------------------------------------


async def test_summarizer_session_uses_explicit_choice_profile(monkeypatch, tmp_path: Path) -> None:
    """An explicit browser gets a per-browser profile dir; auto keeps legacy."""
    from summarizer.browser import BrowserManager, get_data_dir

    monkeypatch.setenv("NOVEL_SUMMARY_DATA_DIR", str(tmp_path))
    fake_exe = tmp_path / "brave.exe"
    fake_exe.write_bytes(b"MZ")
    monkeypatch.setattr(
        br,
        "detect_installed_browsers",
        lambda: [
            BrowserInstall(
                id="brave-stable", browser="brave", channel="stable",
                path=str(fake_exe), version="1.70", label="Brave",
            )
        ],
    )
    import sqlite3

    db = tmp_path / "novel-summary.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    conn.execute(
        "INSERT INTO settings VALUES ('browser.ai_choice', ?)",
        (json.dumps({"mode": "browser", "id": "brave-stable"}),),
    )
    conn.commit()
    conn.close()

    launched: list[dict] = []

    class FakeChromium:
        async def launch_persistent_context(self, user_data_dir, **kwargs):
            launched.append({"user_data_dir": user_data_dir, **kwargs})

            class Ctx:
                on = None

                async def close(self):
                    return None

            return Ctx()

    class FakePw:
        chromium = FakeChromium()

        async def stop(self):
            return None

    manager = BrowserManager()
    session = await manager.get_session(
        playwright_factory=lambda: FakePw(), profile_id="duck-ai"
    )
    assert session.profile_dir.endswith("brave-stable")
    assert launched[0].get("executable_path") == str(fake_exe)
    assert "channel" not in launched[0]  # brave: exe path, no channel
    assert str(get_data_dir()) in session.profile_dir

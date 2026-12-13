"""Enumerate installed Windows SAPI / system voices."""

from __future__ import annotations

import sys
from typing import Any


def list_windows_system_voices() -> list[dict[str, Any]]:
    """Return installed Windows system voices in the frozen /api/tts/voices shape."""
    if sys.platform != "win32":
        return []
    try:
        import win32com.client  # type: ignore[import-not-found]

        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        tokens = speaker.GetVoices()
        voices: list[dict[str, Any]] = []
        for i in range(tokens.Count):
            tok = tokens.Item(i)
            name = tok.GetDescription()
            lang = "en-US"
            gender = "neutral"
            try:
                attrs = tok.GetAttribute("Language")
                if attrs:
                    # SAPI Language is hex LCID e.g. 409 -> en-US
                    lcid = int(attrs, 16)
                    if lcid == 0x0409:
                        lang = "en-US"
                    elif lcid == 0x0809:
                        lang = "en-GB"
                g = tok.GetAttribute("Gender")
                if g:
                    gender = g.lower()
            except Exception:
                pass
            voices.append({
                "id": f"system:{name}",
                "engine": "system",
                "name": name,
                "lang": lang,
                "gender": gender,
                "quality": "system",
                "sample_rate": 22050,
            })
        return voices
    except Exception:
        return []

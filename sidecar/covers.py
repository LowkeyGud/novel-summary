"""Novel cover images — download, validate, store (reader v4, additive).

Covers come from a URL the user pastes in the novel-edit dialog. The image is
fetched SIDECAR-SIDE (never by the WebView) so:

* the bearer token stays out of ``<img src>`` (covers are bytes served by an
  authenticated route), and
* hotlink/CORS rules that apply to a browser fetch do not silently break the
  save path.

Safety rules (a personal-use app, but the URL is still untrusted input):

* ``http``/``https`` only — ``data:``, ``file:`` and relative URLs are refused
  (``file:`` would read arbitrary local files into the app data dir).
* ``Content-Type`` must be one of PNG/JPEG/WebP/GIF. SVG is refused on purpose:
  it can carry script and is rendered by a WebView.
* The body is capped at :data:`MAX_BYTES` (8 MB) while streaming.
* Timeout 8 s, at most 3 redirects (httpx default-enforced).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import httpx

MAX_BYTES = 8 * 1024 * 1024
TIMEOUT_SECONDS = 8.0
MAX_REDIRECTS = 3

#: content-type -> stored extension. Only raster formats; SVG is rejected.
ALLOWED_TYPES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

#: extension -> content-type used when serving a stored cover.
CONTENT_TYPES: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class CoverError(Exception):
    """A rejected/failed cover download; the message is user-facing."""


def _data_dir() -> Path:
    """``%APPDATA%/NovelSummary`` (honours ``NOVEL_SUMMARY_DATA_DIR``)."""
    override = os.environ.get("NOVEL_SUMMARY_DATA_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / ".novel-summary"
    return base / "NovelSummary"


def covers_dir() -> Path:
    directory = _data_dir() / "covers"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def validate_cover_url(url: str) -> str:
    """Normalise and validate a user-supplied cover URL.

    Returns the URL unchanged (trimmed). Empty string is NOT handled here —
    the route treats it as "clear the cover" before calling this.
    """
    candidate = (url or "").strip()
    if not candidate:
        raise CoverError("cover URL is empty")
    parts = urlsplit(candidate)
    if parts.scheme.lower() not in ("http", "https"):
        raise CoverError("cover URL must start with http:// or https://")
    if not parts.netloc:
        raise CoverError("cover URL has no host")
    return candidate


def save_cover(url: str, novel_id: int) -> Path:
    """Download ``url`` and store it as ``covers/{novel_id}.{ext}``.

    Raises :class:`CoverError` for every rejection (bad URL, non-image,
    oversized, network failure). The previous file for this novel is removed
    only after the new bytes are safely written, so a failed save never
    destroys the existing cover.
    """
    target_url = validate_cover_url(url)
    destination_dir = covers_dir()
    buffer = bytearray()
    extension: Optional[str] = None

    try:
        with httpx.Client(
            timeout=TIMEOUT_SECONDS,
            follow_redirects=True,
            max_redirects=MAX_REDIRECTS,
        ) as client:
            with client.stream("GET", target_url) as response:
                if response.status_code >= 400:
                    raise CoverError(
                        f"the image URL answered HTTP {response.status_code}"
                    )
                content_type = (response.headers.get("content-type") or "").split(";")[0]
                extension = ALLOWED_TYPES.get(content_type.strip().lower())
                if extension is None:
                    raise CoverError(
                        "the URL did not return a supported image "
                        f"(got {content_type or 'no content-type'}; "
                        "PNG, JPEG, WebP or GIF expected)"
                    )
                declared = response.headers.get("content-length")
                if declared is not None:
                    try:
                        if int(declared) > MAX_BYTES:
                            raise CoverError("the image is larger than 8 MB")
                    except ValueError:
                        pass  # bogus header — the streaming cap still applies
                for chunk in response.iter_bytes():
                    buffer.extend(chunk)
                    if len(buffer) > MAX_BYTES:
                        raise CoverError("the image is larger than 8 MB")
    except CoverError:
        raise
    except httpx.HTTPError as exc:
        raise CoverError(f"could not download the image: {type(exc).__name__}") from exc

    if not buffer:
        raise CoverError("the image URL returned an empty body")

    path = destination_dir / f"{novel_id}{extension}"
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        temp.write_bytes(bytes(buffer))
        temp.replace(path)
    except OSError as exc:
        raise CoverError(f"could not store the image: {exc}") from exc

    # Remove stale variants of OTHER extensions (png -> jpg swap).
    for other in destination_dir.glob(f"{novel_id}.*"):
        if other != path and other.suffix in CONTENT_TYPES:
            try:
                other.unlink()
            except OSError:
                pass
    return path


def delete_cover_file(cover_path: Optional[str]) -> None:
    """Best-effort removal of a stored cover file (never raises)."""
    if not cover_path:
        return
    try:
        Path(cover_path).unlink()
    except OSError:
        pass


def content_type_for(path: Path) -> str:
    return CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")



def save_cover_bytes(data: bytes, filename: str, novel_id: int) -> Path:
    """Save user-uploaded raw cover bytes. Validates extension and image structure."""
    if not data:
        raise CoverError("uploaded cover file is empty")
    if len(data) > MAX_BYTES:
        raise CoverError("the image is larger than 8 MB")

    ext = Path(filename).suffix.lower() if filename else ".jpg"
    if ext not in CONTENT_TYPES:
        ext = ".jpg"

    # Validate image bytes with Pillow
    try:
        import io
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.verify()
    except Exception as exc:
        raise CoverError(f"invalid image file format: {exc}") from exc

    destination_dir = covers_dir()
    path = destination_dir / f"{novel_id}{ext}"
    temp = path.with_suffix(path.suffix + ".tmp")
    try:
        temp.write_bytes(data)
        temp.replace(path)
    except OSError as exc:
        raise CoverError(f"could not store the image: {exc}") from exc

    # Remove stale variants of other extensions
    for other in destination_dir.glob(f"{novel_id}.*"):
        if other != path and other.suffix in CONTENT_TYPES:
            try:
                other.unlink()
            except OSError:
                pass
    return path

"""Tests for voice-pack archive extraction in tts/models.py."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from tts.models import _extract_voice_pack


def _make_archive(path: Path, members: dict[str, bytes]) -> None:
    with tarfile.open(path, "w:bz2") as tf:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def test_extract_voice_pack_flattens_top_level_dir(tmp_path: Path):
    archive = tmp_path / "pack.tar.bz2"
    _make_archive(archive, {
        "vits-piper-en_US-lessac-medium/en_US-lessac-medium.onnx": b"model-bytes",
        "vits-piper-en_US-lessac-medium/tokens.txt": b"token\n",
        "vits-piper-en_US-lessac-medium/espeak-ng-data/en_dict": b"d",
    })

    out = tmp_path / "out"
    out.mkdir()
    _extract_voice_pack(archive, out)

    assert (out / "en_US-lessac-medium.onnx").read_bytes() == b"model-bytes"
    assert (out / "tokens.txt").read_bytes() == b"token\n"
    assert (out / "espeak-ng-data" / "en_dict").read_bytes() == b"d"
    assert not archive.exists()  # archive is consumed after extraction


def test_extract_voice_pack_rejects_unsafe_members(tmp_path: Path):
    archive = tmp_path / "evil.tar.bz2"
    _make_archive(archive, {"evil/../../escape.txt": b"nope"})

    out = tmp_path / "out"
    out.mkdir()
    with pytest.raises(ValueError):
        _extract_voice_pack(archive, out)

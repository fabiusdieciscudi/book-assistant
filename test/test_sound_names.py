# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for the names of the sounds: dots and colons (e.g. porta.legno, porta:ferro). No voice is loaded."""

import numpy as np
import pytest
import soundfile as sf

from book_assistant.Commons import read_dict
from book_assistant.tts.Sounds import SoundLibrary, parse_sound_tag


def _write(path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("line, expected", [
    ("porta:ferro: porta.wav",                  {"porta:ferro": "porta.wav"}),
    ("porta:ferro:   porta.wav   # commento",   {"porta:ferro": "porta.wav"}),
    ("a:b:c: porta.wav",                        {"a:b:c": "porta.wav"}),
    ("porta.legno: porta.wav",                  {"porta.legno": "porta.wav"}),
    ("frenata:frenata.wav",                     {"frenata": "frenata.wav"}),        # no space: the first colon
    ("chiusura:piano: porta:ferro;l=-6",        {"chiusura:piano": "porta:ferro;l=-6"}),
    ("vuota:",                                  {"vuota": ""}),
    ("# porta: commento",                       {}),
    ("senza separatore",                        {}),
])
def test_colons_in_keys(tmp_path, line, expected):
    assert read_dict(_write(tmp_path / "x.conf", line + "\n"), colons_in_keys=True) == expected


def test_other_configs_are_unchanged(tmp_path):
    """Without colons_in_keys the key ends at the first colon, as before (e.g. for the voices config)."""
    path = _write(tmp_path / "x.conf", "Claire: Qwen3:151F;l=-3\nporta:ferro: porta.wav\n")
    assert read_dict(path) == {"Claire": "Qwen3:151F;l=-3", "porta": "ferro: porta.wav"}


def test_sound_library(tmp_path):
    sf.write(tmp_path / "porta.wav", np.zeros(2205, dtype=np.float32), 22050)
    files = _write(tmp_path / "files.conf", "porta:ferro: porta.wav\nporta.legno: porta.wav\n")
    sounds = _write(tmp_path / "sounds.conf", "chiusura:piano: porta:ferro;l=-6\nchiusura.forte: porta.legno\n")
    library = SoundLibrary(files, sounds)
    for name in ("porta:ferro", "porta.legno", "chiusura:piano", "chiusura.forte"):
        assert name in library
        assert library.duration(name) == pytest.approx(0.1)
    assert "porta" not in library and "ferro" not in library


@pytest.mark.parametrize("kind, body, name", [
    ("sfx", "porta:ferro;overlay", "porta:ferro"), ("ambient", "porta:ferro;l=-3", "porta:ferro"),
    ("sfx", "porta.legno", "porta.legno"),
])
def test_names_in_tags(kind, body, name):
    assert parse_sound_tag(body, kind)[0] == name

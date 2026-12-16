# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for [speaker-positions:…], the positions of the voices in a dialogue. No voice is loaded."""

import math

import numpy as np
import pytest

import book_assistant.tts.AbstractTTS as abstract_tts
from book_assistant.tts.TTSCommand import TTSCommand, _parse_positions

_SAMPLE_RATE = 22050
_TONE_LENGTH = _SAMPLE_RATE // 2


@pytest.mark.parametrize("body, expected", [
    ("Claire",                          {"Claire": 0.0}),
    ("Claire, Roberto",                 {"Claire": -0.5, "Roberto": 0.5}),
    ("Claire, Honorat, Roberto",        {"Claire": -0.5, "Honorat": 0.0, "Roberto": 0.5}),
    ("A, B, C, D",                      {"A": -0.5, "B": -0.5 / 3, "C": 0.5 / 3, "D": 0.5}),
    ("Claire, Roberto=0.2",             {"Claire": -0.5, "Roberto": 0.2}),      # an explicit pan wins
    (" Claire = -1 , Roberto ",         {"Claire": -1.0, "Roberto": 0.5}),
    ("",                                {}),
    ("  ",                              {}),
])
def test_parse_positions(body, expected):
    assert _parse_positions(body, "test") == pytest.approx(expected)


@pytest.mark.parametrize("body, message", [
    ("Claire, Claire",                  "listed twice"),
    ("Claire, , Roberto",               "without a name"),
    ("Claire=2",                        "pan must be"),
    ("Claire=sinistra",                 "pan must be"),
])
def test_invalid_positions(body, message):
    with pytest.raises(ValueError, match=message):
        _parse_positions(body, "test")


@pytest.fixture
def render(monkeypatch, tmp_path):
    """Renders a text with a fake voice; returns the position of each spoken line (0 for the centre, also mono)."""
    monkeypatch.setattr(abstract_tts, "device", "cpu")             # don't import torch just to find the device

    def tone(self, tts, text, instruct, params):
        t = np.arange(_TONE_LENGTH) / _SAMPLE_RATE
        return (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    monkeypatch.setattr(TTSCommand, "_render_segment", tone)

    def render(text: str) -> list[float]:
        voices = tmp_path / "voices.conf"
        voices.write_text("default: MacOS:Siri\nClaire: MacOS:Federica\nRoberto: MacOS:Luca\n"
                          "Honorat: MacOS:Luca;pan=0.8\n", encoding="utf-8")
        chapter = tmp_path / "chapter.txt"
        chapter.write_text("Titolo\n" + text, encoding="utf-8")
        command = TTSCommand()
        command._setup(voice_config=[str(voices)])
        waveforms = command._generate_wav_from_file(str(chapter), dry_run=False)
        positions = []
        for w in waveforms:
            if len(w) != _TONE_LENGTH:
                continue                                            # pauses
            if w.ndim == 1:
                positions.append(0.0)
            else:
                left, right = (float(np.sum(w[:, c] ** 2)) for c in (0, 1))
                positions.append(round(4 * math.atan2(math.sqrt(right), math.sqrt(left)) / math.pi - 1, 3))
        return positions[1:]                                        # not the title

    return render


def test_positions_until_a_new_order(render):
    assert render("[speaker-positions: Claire, Roberto]\n"
                  "[Claire]: Uno.\n"
                  "[Roberto]: Due.\n"
                  "Il narratore.\n"
                  "[Honorat]: Tre.\n"                               # not listed: as in the voices config
                  "[speaker-positions: Roberto=-0.2]\n"                     # in the same scene: only Roberto moves
                  "[Roberto]: Quattro.\n"
                  "[Claire]: Cinque.\n") == [-0.5, 0.5, 0.0, 0.8, -0.2, -0.5]


def test_positions_win_over_the_voices_config(render):
    assert render("[speaker-positions: Honorat, Claire]\n[Honorat]: Uno.\n") == [-0.5]
    assert render("[speaker-positions: Honorat]\n[Honorat]: Uno.\n") == [0.0]           # alone: in the centre


def test_the_line_wins_over_positions(render):
    assert render("[speaker-positions: Claire, Roberto]\n[Claire, destra3]: Uno.\n[Claire, centro]: Due.\n") == [1.0, 0.0]


def test_empty_positions_reset(render):
    assert render("[speaker-positions: Claire, Honorat]\n[speaker-positions:]\n[Claire]: Uno.\n[Honorat]: Due.\n") == [0.0, 0.8]


def test_scenes_dont_reset_positions(render):
    assert render("[scene:Uno]\n[speaker-positions: Claire, Roberto]\n[scene:Due]\n[Claire]: Uno.\n") == [-0.5]


def test_variants_use_the_position_of_the_speaker(render, tmp_path):
    assert render("[speaker-positions: Claire, Roberto]\n[Claire, telefono]: Uno.\n") == [-0.5]


@pytest.mark.parametrize("text, message", [
    ("[speaker-positions: Nessuno]\n",                      "unknown speaker 'Nessuno'"),
    ("Disse: [speaker-positions: Claire] ciao.\n",          "must be alone on its line"),
])
def test_invalid_positions_in_text(render, text, message):
    with pytest.raises(ValueError, match=message):
        render(text)

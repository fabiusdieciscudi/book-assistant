# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for the direction of the voices: the left/right/center effects and the pan parameter. No voice is loaded."""

import math

import numpy as np
import pytest

import book_assistant.tts.AbstractTTS as abstract_tts
from book_assistant.tts.AudioEffects import apply_effects, pan_of, panned, parse_effects
from book_assistant.tts.TTSCommand import TTSCommand, _parse_voice_spec

_SAMPLE_RATE = 22050


def _tone(seconds: float = 0.5) -> np.ndarray:
    t = np.arange(int(seconds * _SAMPLE_RATE)) / _SAMPLE_RATE
    return (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)


@pytest.mark.parametrize("name, expected", [
    ("left", [("left", 2)]), ("sinistra", [("left", 2)]), ("Gauche", [("left", 2)]), ("sinistra3", [("left", 3)]),
    ("right", [("right", 2)]), ("destra1", [("right", 1)]), ("droite", [("right", 2)]),
    ("center", [("center", 0)]), ("centro", [("center", 0)]), ("centre", [("center", 0)]),
    ("altra stanza+sinistra", [("otherroom", 1), ("left", 2)]),
])
def test_names(name, expected):
    assert parse_effects(name) == expected


def test_center_has_no_levels():
    with pytest.raises(ValueError, match="has no levels"):
        parse_effects("centro2")


@pytest.mark.parametrize("spec, expected", [
    ("telefono", None), ("sinistra1", -0.3), ("sinistra", -0.6), ("sinistra3", -1.0), ("destra", 0.6),
    ("centro", 0.0), ("sinistra+eco+destra3", 1.0),                  # the last direction wins
])
def test_pan_of(spec, expected):
    assert pan_of(parse_effects(spec)) == (None if expected is None else pytest.approx(expected))


def test_directions_are_not_processed_with_the_effects():
    """apply_effects leaves the audio mono and as it is: the direction is applied at the end, by panned."""
    x = _tone()
    assert np.array_equal(apply_effects(x, _SAMPLE_RATE, parse_effects("sinistra")), x)
    assert np.array_equal(apply_effects(x, _SAMPLE_RATE, parse_effects("eco+sinistra")),
                          apply_effects(x, _SAMPLE_RATE, parse_effects("eco")))


def test_panned():
    x = _tone()
    centre = panned(x, 0.0)
    assert centre.shape == (len(x), 2)
    assert np.allclose(centre[:, 0], x, atol=1e-6) and np.allclose(centre[:, 1], x, atol=1e-6)   # as a mono voice
    left = panned(x, -1.0)
    assert np.allclose(left[:, 1], 0, atol=1e-6) and np.max(np.abs(left[:, 0])) > np.max(np.abs(x))
    right = panned(x, 0.6)
    assert np.sum(right[:, 1] ** 2) > np.sum(right[:, 0] ** 2)


@pytest.mark.parametrize("pan", [-1.0, -0.6, -0.3, 0.3, 1.0])
def test_constant_power(pan):
    """Moving a voice doesn't change its power (as long as the peaks aren't limited)."""
    x = _tone()
    assert np.sum(panned(x, pan) ** 2) == pytest.approx(np.sum(panned(x, 0.0) ** 2), rel=1e-4)


def test_peaks_are_limited():
    loud = np.full(100, 0.9, dtype=np.float32)
    assert np.max(np.abs(panned(loud, -1.0))) <= 0.99


@pytest.mark.parametrize("spec, pan", [("MacOS:Luca;pan=-0.5", -0.5), ("MacOS:Luca;pan=1", 1.0), ("MacOS:Luca", None)])
def test_pan_parameter(spec, pan):
    _, params = _parse_voice_spec("Claire", spec)
    assert params.get("pan") == pan


@pytest.mark.parametrize("value", ["1.5", "-2", "left"])
def test_invalid_pan_parameter(value):
    with pytest.raises(ValueError, match="pan must be"):
        _parse_voice_spec("Claire", f"MacOS:Luca;pan={value}")


class _FakeTTS:
    def prefix(self) -> str:
        return "Fake"

    def pause_after_new_line(self) -> float:
        return 0.0


@pytest.fixture
def command(monkeypatch):
    monkeypatch.setattr(abstract_tts, "device", "cpu")             # don't import torch just to find the device
    monkeypatch.setattr(TTSCommand, "_render_segment", lambda self, tts, text, instruct, params: _tone())
    command = TTSCommand()
    command._setup()
    return command


@pytest.mark.parametrize("params, expected", [
    ({}, None),                                                           # mono, as before
    ({"pan": -0.5}, -0.5),                                                # the voice's position
    ({"pan": -0.5, "fx": parse_effects("destra3")}, 1.0),                 # the line wins over the voice
    ({"pan": -0.5, "fx": parse_effects("centro")}, None),                 # back to the centre: mono
    ({"fx": parse_effects("telefono+sinistra")}, -0.6),
])
def test_process_text(command, params, expected):
    waveforms = []
    command._process_text(_FakeTTS(), "Ciao.", "default", waveforms, params)
    voice = waveforms[0]
    if expected is None:
        assert voice.ndim == 1
    else:
        assert voice.shape[1] == 2
        left, right = (float(np.sum(voice[:, c] ** 2)) for c in (0, 1))
        angle = (expected + 1) * math.pi / 4
        assert right / (left + right) == pytest.approx(math.sin(angle) ** 2, abs=1e-3)

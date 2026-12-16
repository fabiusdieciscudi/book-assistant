# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for the audio effects. No voice is loaded: the input is white noise, which has energy at every frequency."""

import numpy as np
import pytest

from book_assistant.tts.AudioEffects import apply_effects, parse_effects

_SAMPLE_RATE = 22050


def _noise(seconds: float = 2.0) -> np.ndarray:
    return (0.1 * np.random.default_rng(1).standard_normal(int(seconds * _SAMPLE_RATE))).astype(np.float32)


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))


def _band_energy(x: np.ndarray, low: float, high: float) -> float:
    frequencies = np.fft.rfftfreq(len(x), 1 / _SAMPLE_RATE)
    power = np.abs(np.fft.rfft(x)) ** 2
    return float(power[(frequencies >= low) & (frequencies < high)].sum())


@pytest.mark.parametrize("name", ["otherroom", "Other Room", "next-room", "altra stanza", "Stanza accanto",
                                  "autre pièce", "Pièce voisine"])
def test_other_room_names(name):
    """English, Italian and French names; case, accents, spaces and dashes don't matter. Without a number, level 1."""
    assert parse_effects(name) == [("otherroom", 1)]


@pytest.mark.parametrize("name, level", [("altra stanza1", 1), ("altra stanza 2", 2), ("Pièce voisine 3", 3)])
def test_other_room_levels(name, level):
    assert parse_effects(name) == [("otherroom", level)]


def test_other_room_level_4_does_not_exist():
    with pytest.raises(ValueError, match="unknown effect"):
        parse_effects("altrastanza4")


def test_echo_and_reverb_still_default_to_level_2():
    assert parse_effects("eco+riverbero") == [("echo", 2), ("reverb", 2)]


@pytest.mark.parametrize("level, gain_db", [(1, -4.0), (2, -7.0), (3, -10.0)])
def test_other_room_sound(level, gain_db):
    """Quieter by the level's gain; the attenuation grows steadily with the frequency, with no band edges; no tail."""
    x = _noise()
    y = apply_effects(x, _SAMPLE_RATE, [("otherroom", level)])

    assert len(y) == len(x)                                                 # no tail
    assert 20 * np.log10(_rms(y) / _rms(x)) == pytest.approx(gain_db, abs=0.1)
    # Wide bands: the reflections add small ripples (a comb filter) that a narrow band would see
    bands = [(100, 500), (1000, 2000), (4000, 8000)]
    change = [10 * np.log10(_band_energy(y, low, high) / _band_energy(x, low, high)) for low, high in bands]
    assert change[0] > change[1] > change[2]                                # a slope, from the low frequencies
    assert change[0] - change[2] > 8                                        # muffled


def test_other_room_is_not_a_phone():
    """A phone cuts the low frequencies and keeps the middle ones; a voice from another room keeps the low ones."""
    x = _noise()
    phone = apply_effects(x, _SAMPLE_RATE, parse_effects("telefono"))
    other_room = apply_effects(x, _SAMPLE_RATE, parse_effects("altra stanza"))

    def low_vs_middle(y):
        return 10 * np.log10(_band_energy(y, 60, 150) / _band_energy(y, 1000, 2000))
    assert low_vs_middle(other_room) - low_vs_middle(x) > 0                 # the low end stays
    assert low_vs_middle(phone) - low_vs_middle(x) < -15                    # the low end goes


def test_other_room_levels_get_stronger():
    """From level 1 to 3: quieter and more muffled."""
    x = _noise()
    levels, muffling = [], []
    for level in (1, 2, 3):
        voice = apply_effects(x, _SAMPLE_RATE, [("otherroom", level)])[:len(x)]
        levels.append(_rms(voice))
        muffling.append(_band_energy(voice, 100, 1000) / _band_energy(voice, 4000, 8000))
    assert levels[0] > levels[1] > levels[2]
    assert muffling[0] < muffling[1] < muffling[2]


def test_other_room_in_a_chain():
    """It can be chained like the other effects, e.g. a phone call heard from another room."""
    assert parse_effects("telefono+altra stanza") == [("phone", 0), ("otherroom", 1)]
    x = _noise(1.0)
    y = apply_effects(x, _SAMPLE_RATE, parse_effects("telefono+altra stanza"))
    assert len(y) == len(x) and np.max(np.abs(y)) <= 0.99

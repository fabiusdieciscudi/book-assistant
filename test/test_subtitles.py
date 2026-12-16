# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for the text of the subtitles. No voice is loaded."""

import pytest

import book_assistant.tts.AbstractTTS as abstract_tts
from book_assistant.tts.TTSCommand import TTSCommand, _normalized_pauses, _subtitle_text


@pytest.mark.parametrize("line, expected", [
    ("Si sentì una frenata. [sfx:frenata;overlay] Poi il silenzio.", "Si sentì una frenata. Poi il silenzio."),
    ("[sfx:frenata;overlay] Poi il silenzio.",                       "Poi il silenzio."),
    ("Ciao! [sfx:frenata;overlay]",                                  "Ciao!"),
    ("Ciao[sfx:porta]!",                                             "Ciao!"),
    ("Aspetta. [pause:2] Ecco, ora sì. [pause] Andiamo.",            "Aspetta. Ecco, ora sì. Andiamo."),
    ("Bonjour [sfx:porta] !",                                        "Bonjour !"),     # the French space is kept
])
def test_tags_are_removed(line, expected):
    assert _subtitle_text(line) == expected


@pytest.mark.parametrize("line", ["Si sentì una frenata. [sfx:frenata ;overlay] Poi il silenzio.",
                                  "[sfx: frenata ; overlay] Poi il silenzio.",
                                  "[ SFX : frenata ; overlay ] Poi il silenzio."])
def test_tags_with_spaces_are_removed(line):
    """Also with spaces in the tag, both as written and as normalised before rendering."""
    for text in (line, _normalized_pauses(line)):
        assert "sfx" not in _subtitle_text(text).lower() and "]" not in _subtitle_text(text)


@pytest.mark.parametrize("line, expected", [
    (", disse Roberto.",                "… disse Roberto."),
    (",disse Roberto.",                 "… disse Roberto."),
    ("  , e se ne andò.",               "… e se ne andò."),
    (", Roberto disse.",                "… Roberto disse."),             # a capital after a comma: still a continuation
    ("[sfx:porta] , Roberto disse.",    "… Roberto disse."),
    ("le domandò, ancor prima di darle il buongiorno.", "… le domandò, ancor prima di darle il buongiorno."),
    ("replicò la Kouassi con un sorriso.", "… replicò la Kouassi con un sorriso."),
    ("[sfx:porta] e se ne andò.",       "… e se ne andò."),
    ("«Ciao!», disse Roberto.",         "«Ciao!», disse Roberto."),      # a comma inside the line is kept
    ("Roberto disse.",                  "Roberto disse."),               # a capital, no comma: a sentence of its own
    ("«Allora?»",                       "«Allora?»"),
    ("1492: la scoperta.",              "1492: la scoperta."),           # not a letter
    (",",                               ""),
])
def test_continuation(line, expected):
    assert _subtitle_text(line) == expected


def test_subtitle_lines(monkeypatch):
    """The cleaned text, with the speaker's name before it."""
    monkeypatch.setattr(abstract_tts, "device", "cpu")             # don't import torch just to find the device
    command = TTSCommand()
    command._setup(format="FLAC", subtitles=True, subtitle_speakers=True)
    command._labels = [(0.0, 1.0, "[sfx:frenata;overlay] Attento!"), (1.0, 2.0, ", disse Roberto.")]
    command._label_speakers = ["Roberto", None]
    assert command._subtitle_lines() == [(0.0, 1.0, "(Roberto) Attento!"), (1.0, 2.0, "… disse Roberto.")]

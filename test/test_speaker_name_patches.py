# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for --speaker-name-patches: the speaker names in the subtitles. No voice is loaded."""

import pytest

import book_assistant.tts.AbstractTTS as abstract_tts
from book_assistant.tts.TTSCommand import TTSCommand

_LABELS = [(0.0, 1.5, "Buongiorno."), (1.5, 3.0, "Bonjour."), (3.0, 4.0, "Disse."), (4.0, 5.0, "Ciao.")]
_SPEAKERS = ["Padre John", "Suor Marie de la Croix", None, "Claire"]


@pytest.fixture
def setup_command(monkeypatch, tmp_path):
    """Returns a function that sets up a TTSCommand with the given patch files (their contents) and the labels above."""
    monkeypatch.setattr(abstract_tts, "device", "cpu")             # don't import torch just to find the device

    def setup(*patches: str, subtitle_speakers: bool = True) -> TTSCommand:
        files = []
        for i, content in enumerate(patches):
            path = tmp_path / f"patches-{i}.conf"
            path.write_text(content, encoding="utf-8")
            files.append(str(path))
        command = TTSCommand()
        command._setup(format="FLAC", subtitles=True, subtitle_speakers=subtitle_speakers,
                       speaker_name_patches=files or None)
        command._labels = list(_LABELS)
        command._label_speakers = list(_SPEAKERS)
        return command

    return setup


def test_names_are_patched(setup_command):
    """A patched name is replaced; a name without a patch is shown as it is; the narrator has no name."""
    command = setup_command("Padre John:               Père John\n"
                            "Suor Marie de la Croix:   Sœur Marie de la Croix\n"
                            "Uomo di Entrepierres:     Homme d'Entrepierres\n")
    assert command._subtitle_lines() == [(0.0, 1.5, "(Père John) Buongiorno."),
                                         (1.5, 3.0, "(Sœur Marie de la Croix) Bonjour."),
                                         (3.0, 4.0, "Disse."),
                                         (4.0, 5.0, "(Claire) Ciao.")]


def test_several_files_are_merged(setup_command):
    """As for the other repeatable options, the files are merged, and the last one (in name order) wins."""
    command = setup_command("Padre John:   Father John\n"
                            "Claire:       Claire Dupont\n",
                            "Padre John:   Père John\n")
    assert [text for _, _, text in command._subtitle_lines()] == \
           ["(Père John) Buongiorno.", "(Suor Marie de la Croix) Bonjour.", "Disse.", "(Claire Dupont) Ciao."]


def test_without_patches_the_names_are_unchanged(setup_command):
    command = setup_command()
    assert [text for _, _, text in command._subtitle_lines()] == \
           ["(Padre John) Buongiorno.", "(Suor Marie de la Croix) Bonjour.", "Disse.", "(Claire) Ciao."]


def test_requires_subtitle_speakers(setup_command):
    with pytest.raises(ValueError, match="--speaker-name-patches requires --subtitle-speakers"):
        setup_command("Padre John: Père John\n", subtitle_speakers=False)

# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""--end-pause: a silence at the end of the output (the chapter). No voice is loaded."""

import io

import numpy as np
import pytest
import soundfile as sf

import book_assistant.tts.AbstractTTS as abstract_tts
from book_assistant.tts.TTSCommand import TTSCommand

_SAMPLE_RATE = 22050


@pytest.fixture
def make_command(monkeypatch):
    monkeypatch.setattr(abstract_tts, "device", "cpu")             # don't import torch just to find the device

    def make(**options):
        command = TTSCommand()
        command._setup(**options)
        return command
    return make


def written(command, waveforms) -> np.ndarray:
    buffer = io.BytesIO()
    command._write_output(buffer, waveforms)
    audio, rate = sf.read(io.BytesIO(buffer.getvalue()), dtype="float32")
    assert rate == _SAMPLE_RATE
    return audio


@pytest.mark.parametrize("shape", [(1000,), (1000, 2)])
def test_the_pause_is_added_at_the_end(make_command, shape):
    voice = np.full(shape, 0.5, dtype=np.float32)
    audio = written(make_command(end_pause=2.0), [voice])
    assert audio.shape == (1000 + 2 * _SAMPLE_RATE,) + shape[1:]
    assert np.all(audio[:1000] > 0.4) and not np.any(audio[1000:])


def test_no_pause_by_default(make_command):
    audio = written(make_command(), [np.full(1000, 0.5, dtype=np.float32)])
    assert len(audio) == 1000


def test_the_pause_cant_be_negative(make_command):
    with pytest.raises(ValueError, match="--end-pause can't be negative"):
        make_command(end_pause=-1)

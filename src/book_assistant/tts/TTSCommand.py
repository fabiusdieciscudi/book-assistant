#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

import io
import os
import re
import string
import sys
from argparse import ArgumentParser
from pathlib import Path
from typing import Any, BinaryIO
import librosa
import numpy as np
import soundfile as sf
from book_assistant.CommandBase import CommandBase
from book_assistant.Commons import count_words, log, read_dict, orange, cyan, debug, single_channel, measure_time, warning
from .AbstractTTS import AbstractTTS
from .AzzurraVoiceTTS import AzzurraVoiceTTS
from .MacOSTTS import MacOSTTS
from .PiperTTS import PiperTTS
from .SibiliaTTS import SibiliaTTS
from .Qwen3TTS import Qwen3TTS
from .AudioEffects import parse_effects, apply_effects, pan_of, panned
from .Id3Chapters import chapters_tag
from .FlacChapters import with_chapters, with_lyrics
from .Sounds import SoundLibrary, Sfx, Ambient, parse_sound_tag, mix_ambience, faded, trimmed, delayed, check_sound, is_stereo, as_stereo, DEFAULT_FADE
from .Qwen3TTSbase import Qwen3Params, AUDIOBOOK_PARAMS, register_custom_voice_model, _Qwen3TTSBase, CLONE_PROMPT
from .VoxtralTTS import VoxtralTTS
from .LRUModelCache import LRUModelCache
from .SegmentCheck import SegmentChecker, CheckParams

_TTS_COMMAND = "tts"
_SPEAKER_PATTERN = re.compile(r'^\s*\[\s*([^,\]]+?)\s*(?:,\s*([^,\]]+?)\s*)?\]\s*:\s*')
# Scene and beat tags, alone on a line: [scene:<name>], [beat:<name>]. Each starts a chapter in the MP3 output.
_MARK_LINE_PATTERN = re.compile(r'^\[\s*(scene|beat)\s*:([^\]]*)\]$', re.IGNORECASE)
_MARK_ANY_PATTERN  = re.compile(r'\[\s*(scene|beat)\b', re.IGNORECASE)
# Inline pause tag: [pause] or [pause:<seconds>], e.g. [pause:1.5].
_PAUSE_TAG_PATTERN = re.compile(r'\[\s*(pause|sfx)\b([^\]]*)\]', re.IGNORECASE)
# Ambience tag, alone on a line: [ambient:<name>;loudness=…;fade=…] or [ambient:off].
_AMBIENT_LINE_PATTERN = re.compile(r'^\[\s*ambient\s*:([^\]]*)\]$', re.IGNORECASE)
_POSITIONS_LINE_PATTERN = re.compile(r'^\[\s*speaker-positions\s*:([^\]]*)\]$', re.IGNORECASE)
_POSITIONS_ANY_PATTERN  = re.compile(r'\[\s*speaker-positions\b', re.IGNORECASE)
_POSITIONS_SPREAD = 0.5     # the voices listed without a pan are spread evenly from -0.5 (left) to +0.5 (right)
_AMBIENT_ANY_PATTERN  = re.compile(r'\[\s*ambient\b', re.IGNORECASE)
_PAUSE_ARG_PATTERN = re.compile(r'^\s*:\s*(\d+(?:\.\d+)?)\s*s?\s*$')
_CHAR_TRANSLATIONS = str.maketrans({"’": "'", "…": "...", '“': '"', '”': '"'})
_DEFAULT_PAUSE_LINES: set[str] = {"", "***"}

# Formats where --compression sets the quality (libsndfile also supports it for FLAC, where it trades size for
# speed: the default of libsndfile is used there).
_LOSSY_FORMATS = {"MP3", "OGG"}


# The languages of the Qwen3 models, as passed to them. The other engines speak the language of their voice.
LANGUAGES = ("chinese", "english", "french", "german", "italian", "japanese", "korean", "portuguese", "russian",
             "spanish")
DEFAULT_LANGUAGE = "english"


def _dump_config(name: str, config: dict) -> None:
    if config:
        debug(f"{name}:")
        for key in sorted(config.keys()):
            debug(f"    {key: >30} -> {config[key]}")


def _parse_qwen3_params(raw: list[str] | None) -> Qwen3Params:
    """Parses ``--qwen3-params`` CLI values into a :class:`Qwen3Params`.

    Each item in *raw* is a ``key:value`` string, e.g. ``temperature:0.9``.
    The special value ``audiobook`` expands to :data:`AUDIOBOOK_PARAMS`.
    Unknown keys raise :class:`ValueError`.

    Examples::

        --qwen3-params audiobook
        --qwen3-params temperature:0.9 --qwen3-params repetition_penalty:1.05
    """
    if not raw:
        return Qwen3Params()

    # Flatten in case multiple --qwen3-params flags each carry a list
    items = []
    for entry in raw:
        items.extend(entry.split())

    if "audiobook" in items:
        return AUDIOBOOK_PARAMS

    kwargs = {}
    for item in items:
        if ":" not in item:
            raise ValueError(f"--qwen3-params: expected 'key:value', got '{item}'")
        key, _, val = item.partition(":")
        kwargs[key] = _convert_param(key, val, "--qwen3-params")

    return Qwen3Params(**kwargs)


_INT_PARAMS   = {"top_k", "subtalker_top_k", "max_tokens"}
_FLOAT_PARAMS = {"temperature", "top_p", "repetition_penalty",
                 "subtalker_temperature", "subtalker_top_p", "speed"}
_ALL_PARAMS   = _INT_PARAMS | _FLOAT_PARAMS
# Parameters that any voice accepts, because they are applied by BookAssistant itself
# after generation. All the others are Qwen3 sampling parameters.
_UNIVERSAL_PARAMS = {"speed", "fx", "loudness", "pan"}
_PARAM_ALIASES = {"temp": "temperature"}
_LOUDNESS_KEYS = {"loudness", "l"}
_LOUDNESS_RANGE = (-40.0, 20.0)
_FX_KEYS = {"fx", "effect", "effects", "effetto", "effetti", "effet", "effets"}
_PAN_KEYS = {"pan"}
_VOICE_PARAMS_SEPARATOR = ";"


def _parse_loudness(val: str, context: str) -> float:
    """Parses a loudness correction in dB, e.g. ``-4.5`` or ``+3dB``.

    :param val:                     the raw value
    :param context:                 where the parameter comes from, for error messages
    :return:                        the gain in dB
    """
    text = val.strip()
    if text.lower().endswith("db"):
        text = text[:-2].strip()
    try:
        gain = float(text)
    except ValueError:
        raise ValueError(f"{context}: invalid loudness '{val}': expected a value in dB, e.g. -4.5 or +3") from None
    low, high = _LOUDNESS_RANGE
    if not low <= gain <= high:
        raise ValueError(f"{context}: loudness {gain} dB out of range [{low}, {high}]")
    return gain


def _convert_param(key: str, val: str, context: str) -> int | float:
    """Validates *key* and converts *val* to the parameter's type.

    :param key:                     the parameter name
    :param val:                     the raw value
    :param context:                 where the parameter comes from, for error messages
    :return:                        the converted value
    """
    if key not in _ALL_PARAMS:
        raise ValueError(f"{context}: unknown parameter '{key}'. Valid: {sorted(_ALL_PARAMS)}")
    try:
        value = int(val) if key in _INT_PARAMS else float(val)
    except ValueError:
        raise ValueError(f"{context}: invalid value '{val}' for parameter '{key}'") from None
    if key == "speed" and value <= 0:
        raise ValueError(f"{context}: speed must be greater than zero, got {value}")
    return value


class _Tail:
    """The tail of an echo or reverb, to be mixed over the waveforms that follow it."""

    def __init__(self, samples: np.ndarray):
        self.samples = samples


_EXCERPT_LENGTH = 60      # longer texts are cut in the warnings about segments


def _same_channels(waveforms: list[Any]) -> list[Any]:
    """If any waveform (or effect tail) is stereo, returns all of them as stereo; otherwise returns them unchanged."""
    if not any(is_stereo(w.samples if isinstance(w, _Tail) else w) for w in waveforms):
        return waveforms
    return [_Tail(as_stereo(w.samples)) if isinstance(w, _Tail) else as_stereo(w) for w in waveforms]


def _mix_tails(waveforms: list[Any]) -> list[Any]:
    """Mixes each effect tail over the following waveforms (usually the pause after the line),
    so that echo and reverb don't make the output longer.

    :param waveforms:               the waveforms, possibly containing :class:`_Tail` markers
    :return:                        the waveforms with the tails mixed in
    """
    waveforms = _same_channels(waveforms)
    result = []
    pending: np.ndarray | None = None
    for item in waveforms:
        if isinstance(item, _Tail):
            if pending is None or pending.size == 0:
                pending = item.samples.copy()
            else:
                longer = np.zeros((max(len(pending), len(item.samples)),) + pending.shape[1:], dtype=np.float32)
                longer[:len(pending)] += pending
                longer[:len(item.samples)] += item.samples
                pending = longer
            continue
        if pending is not None and pending.size and item.size:
            n = min(len(pending), len(item))
            item = item.astype(np.float32, copy=True)
            item[:n] = np.clip(item[:n] + pending[:n], -1.0, 1.0)
            pending = pending[n:]
        result.append(item)
    if pending is not None and pending.size:
        result.append(pending)
    return result


# Sentence ends: '.', '!' or '?' followed by a space; ellipses ('...') don't end a sentence.
_SENTENCE_END = re.compile(r'(?<=[!?])\s+|(?<=[^.]\.)\s+')
# Clause ends, used only for sentences longer than the limit.
_CLAUSE_END = re.compile(r'(?<=[;:])\s+')


def _chunks(line: str, max_words: int) -> tuple[list[str], list[str]]:
    """Splits a line longer than *max_words* into chunks of consecutive sentences, each within *max_words*.

    A sentence longer than the limit is split at ';' and ':' too; a part still longer than the limit becomes a chunk
    on its own.

    :param line:                    the line
    :param max_words:               the maximum number of words of a chunk
    :return:                        the chunks, and the parts longer than the limit
    """
    pieces, too_long = [], []
    for sentence in _SENTENCE_END.split(line.strip()):
        if count_words(sentence) <= max_words:
            pieces.append(sentence)
        else:
            for clause in _CLAUSE_END.split(sentence):
                pieces.append(clause)
                if count_words(clause) > max_words:
                    too_long.append(clause)
    chunks, current, words = [], [], 0
    for piece in pieces:
        n = count_words(piece)
        if current and words + n > max_words:
            chunks.append(" ".join(current))
            current, words = [], 0
        current.append(piece)
        words += n
    if current:
        chunks.append(" ".join(current))
    return chunks, too_long


def _split_pauses(text: str) -> list[str | float | None | Sfx]:
    """Splits *text* at the inline pause and sound effect tags.

    :param text:                    the text, possibly containing ``[pause]``, ``[pause:<seconds>]`` or ``[sfx:<name>…]``
    :return:                        the text segments (``str``) interleaved with the pauses (``None`` for the
                                    default duration, a ``float`` for an explicit one) and the effects (``Sfx``)
    """
    parts: list[str | float | None | Sfx] = []
    position = 0
    for match in _PAUSE_TAG_PATTERN.finditer(text):
        parts.append(text[position:match.start()])
        kind, argument = match.group(1).lower(), match.group(2)
        if kind == "sfx":
            body = argument.strip()
            if not body.startswith(":"):
                raise ValueError(f"Invalid sound effect tag '{match.group(0)}': expected [sfx:<name>]")
            name, options = parse_sound_tag(body[1:], "sfx")
            parts.append(Sfx(name, options.get("overlay", False), options.get("loudness", 0.0), options.get("fade", 0.0),
                             options.get("skip", 0.0), options.get("cut", 0.0), options.get("duration"),
                             options.get("delay", 0.0), options.get("pan")))
        elif not argument.strip():
            parts.append(None)
        else:
            duration = _PAUSE_ARG_PATTERN.match(argument)
            if not duration:
                raise ValueError(f"Invalid pause tag '{match.group(0)}': expected [pause] or [pause:<seconds>], e.g. [pause:1.5]")
            parts.append(float(duration.group(1)))
        position = match.end()
    parts.append(text[position:])
    # Drops empty segments and leftovers made only of punctuation (e.g. the '.' in "Ciao. [pause].").
    return [part for part in parts if not isinstance(part, str) or any(c.isalnum() for c in part)]


_SUBTITLE_TAG_PATTERN = re.compile(r'\s*' + _PAUSE_TAG_PATTERN.pattern, re.IGNORECASE)
_SUBTITLE_CONTINUATION = "…"


def _subtitle_text(text: str) -> str:
    """The text of a line as a subtitle.

    The pause and sound effect tags are removed, with the spaces before them. A sentence split between dialogue and
    narration leaves a line that continues it, which is marked with an ellipsis: a leading comma is removed
    (``«Ciao!», disse Roberto.`` -> ``… disse Roberto.``), and a line starting with a lowercase letter is a continuation
    too (``«Allora?» le domandò.`` -> ``… le domandò.``). A capital after a leading comma is a continuation as well
    (``, Roberto disse.`` -> ``… Roberto disse.``).
    """
    text = _SUBTITLE_TAG_PATTERN.sub("", text).strip()
    continuation = text.startswith(",")
    if continuation:
        text = text[1:].strip()
    if text and (continuation or text[0].islower()):
        text = f"{_SUBTITLE_CONTINUATION} {text}"
    return text


def _normalized_pauses(text: str) -> str:
    """Rewrites the pause and sound effect tags in a compact form (e.g. ``[ pause : 1.5 ]`` -> ``[pause:1.5]``,
    ``[sfx: germani reali ; overlay]`` -> ``[sfx:germani reali;overlay]``), so that sentence splitting never cuts through a tag."""
    def compact(m: re.Match) -> str:
        kind, argument = m.group(1).lower(), m.group(2)
        if kind == "sfx":
            # Spaces around ':', ';' and '=' are dropped; those inside a field (e.g. a sound name such as
            # 'germani reali') are kept, as a single space.
            return "[sfx" + re.sub(r'\s*([:;=])\s*', r'\1', " ".join(argument.split())) + "]"
        return f"[pause:{_PAUSE_ARG_PATTERN.match(argument).group(1)}]" if argument.strip() else "[pause]"
    return _PAUSE_TAG_PATTERN.sub(compact, text)


def _time_stretch(chunk: np.ndarray, sample_rate: int, speed: float) -> np.ndarray:
    """Changes the speed of a mono chunk without changing its pitch, using Sonic.

    Sonic is a pitch-synchronous algorithm designed for speech.

    :param chunk:                   the mono audio
    :param sample_rate:             the sample rate of the audio
    :param speed:                   the speed multiplier (> 1 faster, < 1 slower)
    :return:                        the stretched audio
    """
    from libsonic import SonicStream

    stream = SonicStream(sample_rate, 1)
    stream.set_speed(speed)
    stream.write(np.clip(chunk, -1.0, 1.0).astype(np.float32))
    stream.flush()
    return np.asarray(stream.read(stream.available_frames()), dtype=np.float32)


def _read_clone_config(file_paths: str | list[str]) -> dict[str, str]:
    """Reads one or more Qwen3 clone configs, resolving relative audio paths against the folder
    of the config file that defines them (the ``@ref`` entries are texts and are left as they are).

    :param file_paths:              the config file(s); as with ``read_dict``, they are read in sorted order
                                    and a later definition of the same key wins
    :return:                        the merged clone map
    """
    result = {}
    for file_path in [file_paths] if isinstance(file_paths, str) else sorted(file_paths):
        base = os.path.dirname(os.path.abspath(file_path))
        for key, value in read_dict(file_path).items():
            if not key.endswith("@ref") and value and value != CLONE_PROMPT and not os.path.isabs(value):
                value = os.path.normpath(os.path.join(base, value))
            result[key] = value
    return result


def _format_time(seconds: float) -> str:
    """Formats seconds as hh:mm:ss.mmm."""
    return f"{int(seconds // 3600):02d}:{int(seconds % 3600 // 60):02d}:{seconds % 60:06.3f}"


def _samples(waveforms: list[Any]) -> int:
    """Returns the number of samples in *waveforms*, ignoring the effect tails (they don't add length)."""
    return sum(len(w) for w in waveforms if not isinstance(w, _Tail))


def _effects_or_none(name: str) -> list[tuple[str, int]] | None:
    """Returns the effects named by *name* (e.g. ``telefono`` or ``radio+eco1``), or None if it isn't an effect chain."""
    if name == "default":
        return None
    try:
        return parse_effects(name)
    except ValueError:
        return None


def _format_voice_params(params: dict[str, Any]) -> str:
    """Formats per-voice parameters for the log, e.g. ``temperature=0.9, fx=phone+echo1``."""
    def value(key, val):
        if key == "fx":
            return "+".join(f"{effect}{level or ''}" for effect, level in val)
        if key == "loudness":
            return f"{val:+g} dB"
        return str(val)
    return ", ".join(f"{key}={value(key, val)}" for key, val in params.items())


def _parse_pan(val: str, context: str) -> float:
    """Parses a position, from -1 (left) to +1 (right), e.g. ``-0.5``."""
    try:
        pan = float(val.strip())
    except ValueError:
        raise ValueError(f"{context}: pan must be a number from -1 (left) to +1 (right), not '{val.strip()}'") from None
    if not -1.0 <= pan <= 1.0:
        raise ValueError(f"{context}: pan must be from -1 (left) to +1 (right), not {pan:g}")
    return pan


def _parse_positions(body: str, context: str) -> dict[str, float]:
    """Parses the body of a speaker-positions tag, e.g. ``Claire, Roberto=0.3, Honorat``.

    The voices are spread evenly from left to right, in the order written (a single voice goes in the centre); an
    explicit pan wins over the place the voice would get.

    :param body:                    what follows ``speaker-positions:``
    :param context:                 where the tag is, for error messages
    :return:                        the position of each voice, from -1 (left) to +1 (right); empty for none
    """
    items = [item.strip() for item in body.split(",")]
    if items == [""]:
        return {}
    names, explicit = [], {}
    for item in items:
        name, sep, value = (part.strip() for part in item.partition("="))
        if not name:
            raise ValueError(f"{context}: a voice without a name in the speaker-positions tag")
        if name in names:
            raise ValueError(f"{context}: voice '{name}' listed twice in the speaker-positions tag")
        names.append(name)
        if sep:
            explicit[name] = _parse_pan(value, f"{context}, voice '{name}'")
    count = len(names)
    spread = {name: (0.0 if count == 1 else -_POSITIONS_SPREAD + 2 * _POSITIONS_SPREAD * i / (count - 1))
              for i, name in enumerate(names)}
    return {**spread, **explicit}


def _parse_voice_spec(speaker: str, spec: str) -> tuple[str, dict[str, Any]]:
    """Splits a voices config value into the voice name and its per-voice parameters.

    The value is the voice name, optionally followed by ``;key=value`` items, e.g.
    ``Qwen3:F-eA-pN-tG-vN-008;temperature=0.9;speed=0.9``. ``temp`` is accepted as
    an alias for ``temperature``.

    :param speaker:                 the speaker the value belongs to, for error messages
    :param spec:                    the raw value
    :return:                        the voice name and the parameters
    """
    tts_name, *items = [part.strip() for part in spec.split(_VOICE_PARAMS_SEPARATOR)]
    context = f"Voices config, speaker '{speaker}'"
    params = {}
    for item in items:
        if not item:
            continue
        key, sep, val = item.partition("=")
        if not sep:
            raise ValueError(f"{context}: expected 'key=value', got '{item}'")
        key = key.strip()
        if key.lower() in _LOUDNESS_KEYS:
            params["loudness"] = _parse_loudness(val, context)
            continue
        if key.lower() in _FX_KEYS:
            try:
                params["fx"] = parse_effects(val)
            except ValueError as e:
                raise ValueError(f"{context}: {e}") from None
            continue
        if key.lower() in _PAN_KEYS:
            params["pan"] = _parse_pan(val, context)
            continue
        key = _PARAM_ALIASES.get(key, key)
        params[key] = _convert_param(key, val.strip(), context)
    return tts_name, params


class TTSCommand(CommandBase):

    def __init__(self):
        super().__init__(_TTS_COMMAND)
        self._word_count = 0

    def process_args(self, parser: ArgumentParser) -> None:
        parser.add_argument("--voices-config",                default=None, action="append", help="Multi voice configuration")
        parser.add_argument("--instruct-config",              default=None, action="append", help="Voice instruct configuration")
        parser.add_argument("--qwen3-clone-config",           default=None, action="append", help="Configuration for Qwen3 cloned voices")
        parser.add_argument("--qwen3-model-config",           default=None, action="append", help="Extra CustomVoice-compatible Qwen3 checkpoints (name: HF repo_id)")
        parser.add_argument("--sounds-config",                default=None, action="append", help="Sounds used by [ambient:…] and [sfx:…] (name: mnemonic;loudness=…)")
        parser.add_argument("--sound-files-config",           default=None, action="append", help="Sound files (mnemonic: audio file)")
        parser.add_argument("--word-patches",                 default=None, action="append", help="Word patches")
        parser.add_argument("--qwen3-params",                 default=None, action="append", help="Qwen3 generation parameters (key:value, e.g. temperature:0.9)")
        parser.add_argument("--qwen3-end-mark",               default="",                    help="Dummy symbol appended to every chunk for Qwen3, e.g. ^ (default: none)")
        parser.add_argument("--max-lines",          type=int, default=99999,                 help="Max. number of lines to process")
        parser.add_argument("--max-loaded-models",  type=int, default=5,                     help="Max. number of models to keep in memory")
        parser.add_argument("--format",                       default="WAV",
                            help=f"Output file format: {', '.join(sorted(sf.available_formats()))} (default: WAV)")
        parser.add_argument("--compression",                  default=0,                     help="Output file compression level ([0...100) - default: 0)")
        parser.add_argument("--output",                       default=None,                  help="Output file (default: stdout)")
        parser.add_argument("--timestamps",                   default=None,                  help="Write the position of each line in the audio to this file (Audacity label format)")
        parser.add_argument("--subtitles",          action="store_true", default=False,     help="Embed the lines as LRC subtitles in the LYRICS tag (FLAC output only)")
        parser.add_argument("--subtitle-speakers",  action="store_true", default=False,     help="Prepend the speaker's name, as (name), to the subtitles (requires --subtitles)")
        parser.add_argument("--speaker-name-patches",         default=None, action="append",
                            help="Speaker names in the subtitles (name: name to show), e.g. translated (requires --subtitle-speakers)")
        parser.add_argument("--paragraph-pause",    type=float, default=0.1,
                            help="Silence in seconds between a paragraph (a line) and the next one (default: 0.1)")
        parser.add_argument("--end-pause",          type=float, default=0.0,
                            help="Silence in seconds at the end of the chapter, i.e. of the output (default: 0)")
        parser.add_argument("--retries",            type=int,   default=CheckParams.retries,
                            help="Qwen3: times a segment with skipped text or a different speaker is generated again; 0 disables the checks"
                                 f" (default: {CheckParams.retries})")
        parser.add_argument("--min-seconds-per-word", type=float, default=CheckParams.min_seconds_per_word,
                            help=f"Qwen3: shorter segments have skipped text (default: {CheckParams.min_seconds_per_word})")
        parser.add_argument("--max-pitch-ratio",    type=float, default=CheckParams.max_pitch_ratio,
                            help=f"Qwen3 clones: max ratio between the pitch of a segment and of the reference (default: {CheckParams.max_pitch_ratio})")
        parser.add_argument("--min-speaker-similarity", type=float, default=CheckParams.min_speaker_similarity,
                            help=f"Qwen3 clones: min speaker similarity between a segment and the reference (default: {CheckParams.min_speaker_similarity})")
        parser.add_argument("--min-similarity-seconds", type=float, default=CheckParams.min_similarity_seconds,
                            help=f"Qwen3 clones: shorter segments aren't checked for speaker similarity (default: {CheckParams.min_similarity_seconds})")
        parser.add_argument("--list-unused",  action="store_true", default=False,            help="List the available voices not assigned in the voices config, without rendering")

    def run(self, args) -> None:
        if args.language is not None and args.language not in LANGUAGES:     # validated now, before any file
            raise ValueError(f"Unsupported language: {args.language} - valid values: {', '.join(LANGUAGES)}")
        if getattr(args, "list_unused", False):
            self._setup_from_args(args)
            self._list_unused()
        else:
            super().run(args)

    def _run(self, args, path: Path) -> None:
        self._setup_from_args(args)
        self.generate_wav_from_file(str(path))

    def _setup_from_args(self, args) -> None:
        _Qwen3TTSBase.end_mark = args.qwen3_end_mark
        self._setup(voice_config=args.voices_config,
                    instruct_config=args.instruct_config,
                    qwen3_clone_config=args.qwen3_clone_config,
                    qwen3_model_config=args.qwen3_model_config,
                    qwen3_params=args.qwen3_params,
                    word_patches=args.word_patches,
                    sounds_config=args.sounds_config,
                    sound_files_config=args.sound_files_config,
                    output=args.output,
                    format=args.format,
                    compression_level=args.compression / 100,
                    max_lines=args.max_lines,
                    max_loaded_models=args.max_loaded_models,
                    timestamps=args.timestamps,
                    subtitles=args.subtitles,
                    subtitle_speakers=args.subtitle_speakers,
                    speaker_name_patches=args.speaker_name_patches,
                    paragraph_pause=args.paragraph_pause,
                    end_pause=args.end_pause,
                    language=args.language or DEFAULT_LANGUAGE,
                    check_params=CheckParams(retries=args.retries,
                                             min_seconds_per_word=args.min_seconds_per_word,
                                             max_pitch_ratio=args.max_pitch_ratio,
                                             min_speaker_similarity=args.min_speaker_similarity,
                                             min_similarity_seconds=args.min_similarity_seconds),
                    dry_run=args.dry_run)

    def _list_unused(self) -> None:
        """Prints, on stdout, the available voices that no speaker uses in the voices config,
        grouped by engine, and the assigned voices that don't exist."""
        available = set(self._tts_by_name.keys())
        assigned = set(self._tts_name_by_speaker.values())
        def engine_of(name: str) -> str:
            return name.split(":", 1)[0] if ":" in name else ""
        # Grouped by engine (standalone voices last), then by name
        unused = sorted(available - assigned, key=lambda n: (engine_of(n) == "", engine_of(n).casefold(), n.casefold()))
        unknown = sorted(assigned - available, key=str.casefold)

        print(f"Unused voices ({len(unused)} of {len(available)} available):")
        engine = None
        for name in unused:
            current = engine_of(name)
            if current != engine:
                engine = current
                print(f"  {engine or '(standalone)'}:")
            print(f"    {name}")

        if unknown:
            print(f"Assigned but not available ({len(unknown)}):")
            for name in unknown:
                speakers = sorted(s for s, v in self._tts_name_by_speaker.items() if v == name)
                print(f"    {name}  <- {', '.join(speakers)}")

    def _finish(self) -> None:
        super()._finish()
        log(f"Generated text from {self._word_count} words, {self._word_count / (self._duration / 1_000_000_000):.1f} words/sec")

    def _setup(self,
               voice_config=None,
               instruct_config=None,
               qwen3_clone_config=None,
               qwen3_model_config=None,
               qwen3_params=None,
               word_patches=None,
               sounds_config=None,
               sound_files_config=None,
               output=None,
               format="WAV",
               compression_level=0,
               max_lines=99999,
               max_loaded_models=5,
               timestamps=None,
               subtitles=False,
               subtitle_speakers=False,
               speaker_name_patches=None,
               paragraph_pause=0.1,
               end_pause=0.0,
               language=DEFAULT_LANGUAGE,
               check_params: CheckParams = CheckParams(),
               dry_run=False) -> None:
        if check_params.retries < 0:
            raise ValueError(f"--retries can't be negative: {check_params.retries}")
        if language not in LANGUAGES:
            raise ValueError(f"Unsupported language: {language} - valid values: {', '.join(LANGUAGES)}")
        log(f"Language of the Qwen3 voices: {language}")
        self._checker = SegmentChecker(check_params)
        self._labels_file_name    = timestamps
        self._marks: list[tuple[int, str, str]] = []      # (position in samples, "scene" or "beat", numbered title)
        self._scene_number        = 0
        self._beat_number         = 0
        self._toc_title           = ""
        self._labels: list[tuple[float, float, str]] = []
        self._label_speakers: list[str | None] = []        # the speaker of each label, None for the narrator
        self._speech_end_samples  = 0
        self._sounds              = SoundLibrary(sound_files_config, sounds_config)
        self._ambience: list[Ambient] = []
        self._stereo = False
        raw_voice_map             = read_dict(voice_config) if voice_config else {}
        self._tts_name_by_speaker = {}
        self._voice_params_by_speaker: dict[str, dict[str, Any]] = {}
        for speaker, spec in raw_voice_map.items():
            tts_name, voice_params = _parse_voice_spec(speaker, spec)
            self._tts_name_by_speaker[speaker] = tts_name
            if voice_params:
                self._voice_params_by_speaker[speaker] = voice_params
        self._instruct_map        = read_dict(instruct_config) if instruct_config else {}
        self._warned_instructs: set[tuple[str, str]] = set()
        self._loudness_clip_warned: set[float] = set()
        self._word_patches_map    = read_dict(word_patches) if word_patches else {}
        self._output_file_name    = output
        self._max_lines           = max_lines
        self._sample_rate         = 22050
        if paragraph_pause < 0:
            raise ValueError(f"--paragraph-pause can't be negative: {paragraph_pause}")
        self._new_line_silence_duration = paragraph_pause
        if end_pause < 0:
            raise ValueError(f"--end-pause can't be negative: {end_pause}")
        self._end_pause_duration = end_pause
        self._pause_silence_duration    = 1
        self._pause_lines         = _DEFAULT_PAUSE_LINES
        self._format              = format.upper()
        if self._format not in sf.available_formats():
            raise ValueError(f"Unsupported format: {format} - valid values: {','.join(sorted(sf.available_formats()))}")
        if subtitles and self._format != "FLAC":
            raise ValueError(f"--subtitles requires --format FLAC, not {self._format}")
        if subtitle_speakers and not subtitles:
            raise ValueError("--subtitle-speakers requires --subtitles")
        if speaker_name_patches and not subtitle_speakers:
            raise ValueError("--speaker-name-patches requires --subtitle-speakers")
        self._subtitles           = subtitles
        self._subtitle_speakers   = subtitle_speakers
        self._speaker_name_patches_map = read_dict(speaker_name_patches) if speaker_name_patches else {}
        self._compression_level   = compression_level
        self._dry_run             = dry_run

        qwen3_clone_map = _read_clone_config(qwen3_clone_config) if qwen3_clone_config else {}
        qwen3_model_map = read_dict(qwen3_model_config) if qwen3_model_config else {}
        q3params = _parse_qwen3_params(qwen3_params)
        _dump_config("Voice config",       raw_voice_map)
        _dump_config("Instruct config",    self._instruct_map)
        _dump_config("Word patches",       self._word_patches_map)
        _dump_config("Speaker name patches", self._speaker_name_patches_map)
        _dump_config("Qwen3 clone map",    qwen3_clone_map)
        _dump_config("Qwen3 model map",    qwen3_model_map)
        _dump_config("Sound files",        self._sounds.files_as_dict())
        _dump_config("Sounds",             self._sounds.sounds_as_dict())

        tts_by_name = {
            "MacOS:Federica": MacOSTTS("Federica (Premium)", "italian"),
            "MacOS:Siri":     MacOSTTS("", "italian"),
            "MacOS:Luca":     MacOSTTS("Luca (Enhanced)", "italian"),
            "MacOS:Paola":    MacOSTTS("Paola (Enhanced)", "italian"),
            "MacOS:Emma":     MacOSTTS("Emma (Premium)", "italian"),
            "MacOS:Alice":    MacOSTTS("Alice (Enhanced)", "italian"),

            "Piper:Riccardo": PiperTTS("it_IT-riccardo-x_low", "italian", "rhasspy/piper-voices", "it/it_IT/riccardo/x_low", 16000, "v1.0.0"),
            "Piper:Paola":    PiperTTS("it_IT-paola-medium",   "italian", "rhasspy/piper-voices", "it/it_IT/paola/medium",   22050, "v1.0.0"),
            "Piper:Aurora":   PiperTTS("it_IT-aurora-medium",  "italian", "kirys79/piper_italiano", "Aurora", 22050),

            "Qwen3":          Qwen3TTS("",         language, params=q3params),
            "Qwen3:Aiden":    Qwen3TTS("aiden",    language, params=q3params),
            "Qwen3:Dylan":    Qwen3TTS("dylan",    language, params=q3params),
            "Qwen3:Eric":     Qwen3TTS("eric",     language, params=q3params),
            "Qwen3:Ono Anna": Qwen3TTS("ono_anna", language, params=q3params),
            "Qwen3:Ryan":     Qwen3TTS("ryan",     language, params=q3params),
            "Qwen3:Serena":   Qwen3TTS("serena",   language, params=q3params),
            "Qwen3:Sohee":    Qwen3TTS("sohee",    language, params=q3params),
            "Qwen3:Uncle Fu": Qwen3TTS("uncle_fu", language, params=q3params),
            "Qwen3:Vivian":   Qwen3TTS("vivian",   language, params=q3params),
            "Qwen3:Design":   Qwen3TTS("design",   language, params=q3params),

            "AzzurraVoice":   AzzurraVoiceTTS(),

            "Sibilia":        SibiliaTTS(),

            # Voxtral-4B-TTS-2603 (Mistral, CC BY-NC 4.0 — personal use only)
            # Italian preset voices
            "Voxtral:Male":           VoxtralTTS("it_male",   "italian"),
            "Voxtral:Female":         VoxtralTTS("it_female", "italian"),
            # French preset voices — useful for cross-lingual generation:
            "Voxtral:FrMale":         VoxtralTTS("fr_male",   "french"),
            "Voxtral:FrFemale":       VoxtralTTS("fr_female", "french"),
            # English presets
            "Voxtral:CasualMale":     VoxtralTTS("casual_male",     "english"),
            "Voxtral:CasualFemale":   VoxtralTTS("casual_female",   "english"),
            "Voxtral:NeutralMale":    VoxtralTTS("neutral_male",    "english"),
            "Voxtral:NeutralFemale":  VoxtralTTS("neutral_female",  "english"),
            "Voxtral:Cheerful":       VoxtralTTS("cheerful_female", "english"),
        }

        for key, value in qwen3_clone_map.items():
            if "@" not in key:
                tts_by_name[f"Qwen3:{key}"] = Qwen3TTS(value, language, ref_text=qwen3_clone_map.get(f"{key}@ref", ""), params=q3params)

        for key, repo_id in qwen3_model_map.items():
            # Registers a fine-tuned, CustomVoice-API-compatible checkpoint
            # (e.g. an Italian-expressive fine-tune) under a new model_size
            # key, and exposes it as "Qwen3:<key>" using the default speaker.
            register_custom_voice_model(key, pt_repo=repo_id, mlx_repo=repo_id)
            tts_by_name[f"Qwen3:{key}"] = Qwen3TTS("", language, model_size=key, params=q3params)

        for speaker, voice_params in self._voice_params_by_speaker.items():
            tts_name = self._tts_name_by_speaker[speaker]
            sampling_keys = sorted(set(voice_params) - _UNIVERSAL_PARAMS)
            if sampling_keys and tts_name in tts_by_name and not isinstance(tts_by_name[tts_name], _Qwen3TTSBase):
                raise ValueError(f"Voices config, speaker '{speaker}': parameters {sampling_keys} "
                                 f"are only supported by Qwen3 voices, not by '{tts_name}'")

        _dump_config("Per-voice params",   self._voice_params_by_speaker)
        self._tts_by_name = LRUModelCache(tts_by_name, capacity=max_loaded_models)

    def _chapters(self, total_samples: int) -> list[tuple[float, float, str]]:
        """Returns the scenes and beats as a single, flat list of chapters (start and end in seconds, title).

        A scene lasts until the next scene, so it spans its beats; a beat lasts until the next scene or beat.
        """
        result = []
        for i, (start, kind, title) in enumerate(self._marks):
            following = [p for p, k, _ in self._marks[i + 1:] if kind == "beat" or k == "scene"]
            end = following[0] if following else total_samples
            if end > start:
                result.append((start / self._sample_rate, end / self._sample_rate, title))
        return result

    def _timestamp(self, samples: int) -> str:
        """Formats a position in the output for the log, only when labels are being written."""
        if not self._labels_file_name:
            return ""
        return f"@{_format_time(samples / self._sample_rate)} "

    def _write_labels(self) -> None:
        """Writes the position of each rendered line, in the Audacity label format:
        start and end in seconds, then the text, separated by tabs."""
        with open(self._labels_file_name, "w", encoding="utf-8") as f:
            for start, end, text in self._labels:
                clean = " ".join(text.split())          # no tabs or newlines inside the label
                f.write(f"{start:.6f}\t{end:.6f}\t{clean}\n")
        log(f"Labels written to '{self._labels_file_name}' ({len(self._labels)} lines)")

    def _write_output(self, output: BinaryIO, waveforms: list[Any]) -> None:
        """Writes the waveforms to a file.

        :param waveforms:               the list of weveforms to write
        """
        full_waveform = np.concatenate(_same_channels(waveforms))
        if self._ambience:
            full_waveform = mix_ambience(full_waveform, self._ambience, self._sounds, self._sample_rate)
            log(f"Ambience: {sum(1 for e in self._ambience if e.name)} sounds mixed")
        if self._end_pause_duration:            # after the ambience: a true silence
            pause = np.zeros((int(self._end_pause_duration * self._sample_rate),) + full_waveform.shape[1:],
                             dtype=full_waveform.dtype)
            full_waveform = np.concatenate([full_waveform, pause])
            log(f"End pause: {self._end_pause_duration:g} seconds")
        log(f"Total generated samples: {len(full_waveform)}, {len(full_waveform) / self._sample_rate:.1f} seconds, "
            f"{'stereo' if is_stereo(full_waveform) else 'mono'}")
        buffer = io.BytesIO()
        options = {}
        if self._format in _LOSSY_FORMATS:
            options["compression_level"] = self._compression_level
        if self._format == "MP3":
            options["bitrate_mode"] = "VARIABLE"
        sf.write(buffer, full_waveform, samplerate=self._sample_rate, format=self._format,
                 subtype=sf.default_subtype(self._format) or "PCM_16", **options)
        data = buffer.getvalue()
        chapters = self._chapters(len(full_waveform))
        if chapters:
            match self._format:
                case "MP3":
                    output.write(chapters_tag(chapters, self._toc_title))
                    log(f"Chapters: {len(chapters)} scenes and beats written to the MP3 tag")
                case "FLAC":
                    data = with_chapters(data, chapters)
                    log(f"Chapters: {len(chapters)} scenes and beats written to the FLAC Vorbis comments")
                case _:
                    warning(f"{len(chapters)} scenes and beats found, but chapters are only written in FLAC and MP3 output")
        if self._subtitles and self._labels:
            data = with_lyrics(data, self._subtitle_lines())
            log(f"Subtitles: {len(self._labels)} lines written to the FLAC LYRICS tag, in the LRC format")
        output.write(data)
        output.flush()

    def _subtitle_lines(self) -> list[tuple[float, float, str]]:
        """The subtitles: the text of the labels (see _subtitle_text), with the speaker's name before it if requested,
        as patched by --speaker-name-patches (a name without a patch is shown as it is)."""
        lines = [(start, end, _subtitle_text(text)) for start, end, text in self._labels]
        if not self._subtitle_speakers:
            return lines
        # Round brackets, since in LRC a text starting with [ is taken as a further timestamp
        return [(start, end, f"({self._speaker_name_patches_map.get(name, name)}) {text}" if name else text)
                for (start, end, text), name in zip(lines, self._label_speakers)]

    def _process_text(self, tts: AbstractTTS, sentence: str, instruct: str, waveforms: list[Any],
                      voice_params: dict[str, Any] | None = None) -> None:
        """Render a single sentence.

        :param tts:                     the TTS to use
        :param sentence:                the sentence to render
        :param instruct:                the TTS instruct for adapting the voice
        :param waveforms:               where to append the generated waveforms
        :param voice_params:            the per-voice parameters from the voices config
        """
        debug(f"_process_text({tts.prefix()}, '{sentence}', '{instruct}', {voice_params or {}}, ...)")
        sentence = sentence.strip()
        voice_params = voice_params or {}

        if sentence in self._pause_lines:
            waveforms.append(self._silence(self._pause_silence_duration))
            return

        rendered = False
        for part in _split_pauses(sentence):
            if isinstance(part, str):
                chunk = self._render_segment(tts, part.strip(), instruct, voice_params)
                if chunk.size > 0:
                    effects = voice_params.get("fx") or []
                    # The last direction in the effects wins over the voice's pan (e.g. [Claire, centro]:)
                    pan = pan_of(effects)
                    if pan is None:
                        pan = voice_params.get("pan")
                    processed = chunk
                    if effects:
                        debug(f"Applying effects: {_format_voice_params({'fx': effects})}")
                        processed = apply_effects(chunk, self._sample_rate, effects)
                    if pan:
                        debug(f"Applying pan {pan:+g}")
                        processed = panned(processed, pan)
                        if not self._stereo:
                            self._stereo = True
                            log("A voice is panned: the output will be stereo")
                    chunk, tail = processed[:len(chunk)], processed[len(chunk):]
                    waveforms.append(chunk)
                    if tail.size:
                        waveforms.append(_Tail(tail))
                    rendered = True
            else:
                debug(f"Inline {self._describe_part(part)}")
                self._append_part(part, waveforms)

        self._speech_end_samples = _samples(waveforms)
        pause = tts.pause_after_new_line()
        if rendered and pause:
            waveforms.append(self._silence(pause))

    def _append_part(self, part: float | None | Sfx, waveforms: list[Any]) -> None:
        """Appends a pause or a sound effect: an effect in sequence takes its own time, an overlaid one
        is mixed over what follows."""
        if isinstance(part, Sfx):
            sound = trimmed(self._sounds.get(part.name, self._sample_rate, part.loudness),
                            part.skip, part.cut, part.duration, self._sample_rate)
            sound = delayed(faded(sound, part.fade, self._sample_rate), part.delay, self._sample_rate)
            if part.pan:
                sound = panned(sound, part.pan)
            waveforms.append(_Tail(sound) if part.overlay else sound)
        else:
            waveforms.append(self._silence(self._pause_silence_duration if part is None else part))

    def _check_stereo(self, name: str, file_name: str, line_number: int) -> None:
        """The voices are mono: the output becomes stereo at the first stereo sound, with a warning."""
        if not self._stereo and self._sounds.is_stereo(name, self._sample_rate):
            self._stereo = True
            warning(f"{file_name}, line {line_number}: sound '{name}' is stereo: the output will be stereo")

    def _describe_part(self, part: float | None | Sfx) -> str:
        if isinstance(part, Sfx):
            return (f"sfx '{part.name}'" + (" (overlay)" if part.overlay else "")
                    + (f" {part.loudness:+g} dB" if part.loudness else "")
                    + (f" fade {part.fade:g} sec" if part.fade else "")
                    + (f" skip {part.skip:g} sec" if part.skip else "")
                    + (f" cut {part.cut:g} sec" if part.cut else "")
                    + (f" duration {part.duration:g} sec" if part.duration is not None else "")
                    + (f" delay {part.delay:g} sec" if part.delay else "")
                    + (f" pan {part.pan:+g}" if part.pan else ""))
        return f"pause {self._pause_silence_duration if part is None else part} sec"

    def _render_segment(self, tts: AbstractTTS, text: str, instruct: str,
                        voice_params: dict[str, Any]) -> np.ndarray:
        """Renders a piece of text with no pause tags, at the output sample rate.

        :param tts:                     the TTS to use
        :param text:                    the text to render
        :param instruct:                the TTS instruct for adapting the voice
        :param voice_params:            the per-voice parameters from the voices config
        :return:                        the waveform (possibly empty)
        """
        instruct_key = f"{tts.prefix()}.{instruct}"
        text = self._patched(text)
        instruct_text = self._instruct_map.get(instruct_key, "")
        sampling_params = {k: v for k, v in voice_params.items() if k not in _UNIVERSAL_PARAMS}

        def render() -> np.ndarray:
            if sampling_params:
                with tts.overridden_params(sampling_params):
                    return self._checked(tts, text, lambda: tts.generate_single_chunk(text, instruct_text))
            return self._checked(tts, text, lambda: tts.generate_single_chunk(text, instruct_text))

        chunk, seconds = measure_time(render)
        debug(f">>>> rendered in {seconds:.1f} sec ({count_words(text) / seconds:.1f} words/sec)")

        if chunk.size > 0:
            current_sr = tts.sample_rate()
            if current_sr != self._sample_rate:
                chunk = librosa.resample(y=chunk, orig_sr=current_sr, target_sr=self._sample_rate, res_type='soxr_hq')

            # Speed is applied here for every voice: the Qwen3 models don't support it natively.
            speed = voice_params.get("speed")
            if speed is None and isinstance(tts, _Qwen3TTSBase):
                speed = tts.params().speed
            if speed and speed != 1.0:
                debug(f"Applying speed {speed}")
                chunk = _time_stretch(chunk, self._sample_rate, speed)

            gain = voice_params.get("loudness")
            if gain:
                debug(f"Applying loudness {gain:+g} dB")
                chunk = chunk * np.float32(10 ** (gain / 20))
                peak = float(np.max(np.abs(chunk)))
                if peak > 1.0:
                    if gain not in self._loudness_clip_warned:
                        self._loudness_clip_warned.add(gain)
                        warning(f"Loudness {gain:+g} dB makes the audio clip (peak {20 * np.log10(peak):+.1f} dBFS): "
                                f"consider a lower value")
                    chunk = np.clip(chunk, -1.0, 1.0)

        return chunk

    def _checked(self, tts: AbstractTTS, text: str, generate) -> np.ndarray:
        """Generates a segment with *generate* and, for Qwen3, checks it (skipped text, different speaker):
        a failed segment is generated again, up to the retries set; if all the attempts fail, the best is kept.

        :param tts:                     the TTS
        :param text:                    the text of the segment
        :param generate:                generates the segment
        :return:                        the waveform (mono, at the sample rate of the TTS)
        """
        retries = self._checker.params.retries
        if retries == 0 or not isinstance(tts, _Qwen3TTSBase):
            return single_channel(generate())
        if not tts.samples():
            retries = 0                                     # without sampling, the same text gives the same audio
        words = count_words(text)
        excerpt = text if len(text) <= _EXCERPT_LENGTH else text[:_EXCERPT_LENGTH - 1] + "…"
        quoted = f"'{excerpt}'".ljust(_EXCERPT_LENGTH + 2)                  # padded, so that the problems line up
        debug(f"Segment check of '{excerpt}': {words} words, retries {retries}"
              + ("" if tts.samples() else " (no sampling)") + f", {self._checker.params}")
        best = None
        for attempt in range(retries + 1):
            chunk = single_channel(generate())
            verdict = self._checker.check(tts, chunk, tts.sample_rate(), words)
            debug(f"Segment check, attempt {attempt + 1}/{retries + 1}: {verdict.summary}: "
                  + ("ok" if verdict.ok else verdict.problem))
            if verdict.ok:
                return chunk
            if best is None or verdict.score > best[0].score:
                best = (verdict, chunk)
            if attempt < retries:
                warning(f"{quoted}: {verdict.problem}: generating it again ({attempt + 1}/{retries})")
        warning(f"{quoted}: {best[0].problem}"
                + (f", even after {retries} retries: keeping the best attempt" if retries else " (no retries without sampling)"))
        return best[1]

    def _patched(self, sentence: str) -> str:
        """Patch *sentence* using the word-patches map.

        Each key is replaced only where it stands as a whole token, i.e.
        where it is not flanked by a letter. This stops a French
        'Michel' -> 'Miscèl' patch from turning the Italian 'Michele'
        into 'Miscèle'. A boundary is anything that is not a letter:
        punctuation, whitespace, digits or a string edge. Accented
        letters (à, è, ç, ...) count as letters, so an adjacent accent
        still blocks the match.

        Keys may span several words or whole foreign phrases; any run of
        whitespace inside a key matches any run of whitespace in the text
        (so 'detti seguito' still matches across a double space or a line
        break). Matching is case-sensitive and every pair is applied
        independently in a single left-to-right pass, so a substitution's
        output is never re-matched by another key.

        :param sentence:                the sentence
        :return:                        the patched sentence
        """
        if not self._word_patches_map:
            return sentence
        pattern = self._word_patches_pattern()
        return pattern.sub(
            lambda m: self._word_patches_groups[m.lastgroup], sentence
        )

    def _word_patches_pattern(self):
        """Return the compiled alternation for the patch map, built once.

        Each key becomes a named group whose body escapes the literal text
        but turns every internal whitespace run into '\\s+', so multi-word
        keys (or whole foreign phrases) tolerate any spacing in the text --
        a plain space, a double space, a line break or a non-breaking space.
        The replacement is fetched by the matched group's name rather than
        by the matched text, so it stays correct whatever the real spacing
        was. Keys are sorted longest-first so a longer key wins over one
        that is a prefix of it (e.g. 'Michelangelo' before 'Michel'). The
        outer lookarounds assert the match is not flanked by a Unicode
        letter -- [^\\W\\d_] means 'a letter': Unicode-aware (so à/è/ç
        count), digits and '_' do not. Compiled lazily on first use and
        cached, together with a group-name -> replacement map for lookups.
        """
        pattern = getattr(self, "_word_patches_re", None)
        if pattern is None:
            import re
            letter = r"[^\W\d_]"
            self._word_patches_groups = {}
            parts = []
            keys = sorted(self._word_patches_map, key=len, reverse=True)
            for index, key in enumerate(keys):
                tokens = key.split()
                if not tokens:
                    continue
                name = f"wp{index}"
                self._word_patches_groups[name] = self._word_patches_map[key]
                body = r"\s+".join(re.escape(token) for token in tokens)
                parts.append(f"(?P<{name}>{body})")
            alternation = "|".join(parts)
            pattern = re.compile(rf"(?<!{letter})(?:{alternation})(?!{letter})")
            self._word_patches_re = pattern
        return pattern

    def _silence(self, duration: float) -> np.ndarray:
        """Generates a silence waveform.

        :param duration:                the duration of the silence
        :return:                        the waveform
        """
        return np.zeros(int(duration * self._sample_rate), dtype=np.float32)

    def _generate_wav_from_file(self, input_file_path: str, dry_run: bool = False) -> list[Any]:
        """Renders text in a file.

        :param input_file_path:         the input file with the text to render
        :param dry_run:                 whether actual speech rendering should be omitted
        :return:                        the list of waveforms
        """
        log(f"{'Processing' if not dry_run else 'Validating'}: {input_file_path}")
        file_name = Path(input_file_path).name
        self._scene_number = 0
        self._beat_number = 0
        self._positions: dict[str, float] = {}            # set by [speaker-positions:…], until a new one moves the voice
        if not dry_run:
            self._marks = []
            self._ambience = []
            self._stereo = False
            self._toc_title = Path(input_file_path).stem

        with open(input_file_path, "r", encoding="utf-8") as lines_source:
            waveforms = []
            speaker = None
            instruct = None

            for l, line in enumerate(lines_source, 1):
                if l > self._max_lines:
                    break

                if line and not line.startswith("#"):
                    line = line.translate(_CHAR_TRANSLATIONS).strip()

                    mark = _MARK_LINE_PATTERN.match(line)
                    if mark:
                        kind, name = mark.group(1).lower(), mark.group(2).strip()
                        if not name:
                            raise ValueError(f"{file_name}, line {l}: {kind} tag without a name")
                        if kind == "scene":
                            self._scene_number += 1
                            self._beat_number = 0
                            title = f"{self._scene_number}. {name}"
                        else:
                            if self._scene_number == 0:
                                raise ValueError(f"{file_name}, line {l}: beat '{name}' before the first scene")
                            self._beat_number += 1
                            title = f"{self._scene_number}.{self._beat_number}. {name}"
                        if not dry_run:
                            position = _samples(waveforms)
                            log(f"{file_name}[ {l: >3}   ]: {kind} '{title}' @{_format_time(position / self._sample_rate)}")
                            self._marks.append((position, kind, title))
                        continue
                    if _MARK_ANY_PATTERN.search(line):
                        raise ValueError(f"{file_name}, line {l}: a scene or beat tag must be alone on its line: {line}")

                    ambient = _AMBIENT_LINE_PATTERN.match(line)
                    if ambient:
                        try:
                            name, options = parse_sound_tag(ambient.group(1), "ambient")
                        except ValueError as e:
                            raise ValueError(f"{file_name}, line {l}: {e}") from None
                        off = name.lower() == "off"
                        if not off and name not in self._sounds:
                            raise ValueError(f"{file_name}, line {l}: unknown sound '{name}' (not in the sounds config nor in the sound files config)"
                                             f" - valid values: {self._sounds.valid_names()}")
                        if not off:
                            check_sound(self._sounds, name, options.get("skip", 0.0), options.get("cut", 0.0),
                                        f"{file_name}, line {l}")
                        if not dry_run:
                            if not off:
                                self._check_stereo(name, file_name, l)
                            position = _samples(waveforms) + int(options.get("delay", 0.0) * self._sample_rate)
                            event = Ambient(position, None if off else name, options.get("loudness", 0.0),
                                            options.get("fade", DEFAULT_FADE), options.get("repeat", True),
                                            options.get("skip", 0.0), options.get("cut", 0.0), options.get("duration"))
                            log(f"{file_name}[ {l: >3}   ]: ambient '{name}' @{_format_time(position / self._sample_rate)}")
                            self._ambience.append(event)
                        continue
                    if _AMBIENT_ANY_PATTERN.search(line):
                        raise ValueError(f"{file_name}, line {l}: an ambient tag must be alone on its line: {line}")

                    positions = _POSITIONS_LINE_PATTERN.match(line)
                    if positions:
                        moved = _parse_positions(positions.group(1), f"{file_name}, line {l}")
                        for name in moved:
                            if name not in self._tts_name_by_speaker and name not in self._tts_by_name:
                                raise ValueError(f"{file_name}, line {l}: unknown speaker '{name}' in the speaker-positions tag")
                        # Only the voices listed move; an empty tag puts all of them back as in the voices config
                        self._positions = {**self._positions, **moved} if moved else {}
                        if not dry_run:
                            log(f"{file_name}[ {l: >3}   ]: speaker positions: "
                                + (", ".join(f"{name} {pan:+.2f}" for name, pan in moved.items()) or "as in the voices config"))
                        continue
                    if _POSITIONS_ANY_PATTERN.search(line):
                        raise ValueError(f"{file_name}, line {l}: a speaker-positions tag must be alone on its line: {line}")

                    try:
                        parts = _split_pauses(line)
                    except ValueError as e:
                        raise ValueError(f"{file_name}, line {l}: {e}") from None
                    for part in parts:
                        if isinstance(part, Sfx) and part.name not in self._sounds:
                            raise ValueError(f"{file_name}, line {l}: unknown sound '{part.name}' (not in the sounds config nor in the sound files config)"
                                             f" - valid values: {self._sounds.valid_names()}")
                        if isinstance(part, Sfx):
                            check_sound(self._sounds, part.name, part.skip, part.cut, f"{file_name}, line {l}")
                        if isinstance(part, Sfx) and not dry_run:
                            self._check_stereo(part.name, file_name, l)
                            if part.pan and not self._stereo:
                                self._stereo = True
                                log(f"{file_name}, line {l}: sound '{part.name}' is panned: the output will be stereo")
                    line = _normalized_pauses(line)

                    # A line with only pause and sound effect tags needs no voice.
                    if parts and all(not isinstance(part, str) for part in parts):
                        if not dry_run:
                            for part in parts:
                                log(f"{file_name}[ {l: >3}   ]: {self._describe_part(part)}")
                                self._append_part(part, waveforms)
                        waveforms.append(self._silence(self._new_line_silence_duration))
                        continue

                    match = _SPEAKER_PATTERN.match(line)
                    prev_speaker = speaker
                    prev_instruct = instruct

                    if not match:
                        speaker = "default"
                        instruct = "default"
                        speaker_name = None
                    else:
                        speaker = match.group(1).strip()
                        speaker_name = None if speaker == "default" else speaker
                        instruct = match.group(2).strip() if match.lastindex >= 2 else "default"
                        line = _SPEAKER_PATTERN.sub('', line).strip()
                    base_speaker = speaker                      # before a speaker+instruct variant replaces it

                    speaker_variant = f"{speaker}.{instruct}"
                    if speaker_variant in self._tts_name_by_speaker:
                        speaker = speaker_variant
                    if speaker in self._tts_name_by_speaker:
                        tts_name = self._tts_name_by_speaker[speaker]
                        if not tts_name in self._tts_by_name.keys():
                            raise ValueError(f"Unknown TTS: '{tts_name}' - valid values: {','.join(sorted(self._tts_by_name.keys()))}")
                    elif speaker in self._tts_by_name:
                        tts_name = speaker
                    else:
                        raise ValueError(f"Unknown speaker: '{speaker}' - valid values: {','.join(sorted(self._tts_name_by_speaker.keys()))} or {','.join(sorted(self._tts_by_name.keys()))}")

                    tts = self._tts_by_name[tts_name]
                    voice_params = self._voice_params_by_speaker.get(speaker, {})
                    if base_speaker in self._positions:         # [speaker-positions:…] wins over the pan of the voices config
                        voice_params = {**voice_params, "pan": self._positions[base_speaker]}
                    tts_instruct = instruct

                    # An instruct naming effects (e.g. [Claire, telefono]:) applies them on the fly,
                    # unless an explicit speaker+instruct variant exists in the voices config.
                    instruct_effects = _effects_or_none(instruct) if speaker != speaker_variant else None
                    if instruct_effects:
                        voice_params = {**voice_params, "fx": voice_params.get("fx", []) + instruct_effects}
                        tts_instruct = "default"

                    if not dry_run and (prev_speaker != speaker or prev_instruct != instruct):
                        log(f"Changed speaker: {orange(speaker)}, voice: {orange(tts_name)}, instruct: {orange(instruct)}"
                            + (" (as effect)" if instruct_effects else "")
                            + (f", params: {orange(_format_voice_params(voice_params))}" if voice_params else ""))

                    if instruct != "default" and speaker != speaker_variant and not instruct_effects:
                        instruct_key = f"{tts.prefix()}.{instruct}"
                        if instruct_key not in self._instruct_map and (speaker, instruct) not in self._warned_instructs:
                            self._warned_instructs.add((speaker, instruct))
                            warning(f"{file_name}, line {l}: instruct '{instruct}' has no effect for speaker '{speaker}': "
                                    f"no '{speaker_variant}' in the voices config and no '{instruct_key}' in the instruct config")

                    if speaker != "default" and line and not line[-1] in string.punctuation:
                        line = f"{line}."

                    line_start = _samples(waveforms)
                    self._speech_end_samples = line_start
                    if count_words(line) <= tts.max_words():
                        if not dry_run:
                            words = count_words(line)
                            self._word_count += words
                            log(f"{file_name}[ {l: >3}   ]: {self._timestamp(line_start)}({words : >3} words): {cyan(line)}")
                            self._process_text(tts, line, tts_instruct, waveforms, voice_params)
                    else:
                        chunks, too_long = _chunks(line, tts.max_words())
                        if dry_run:
                            for part in too_long:
                                warning(f"{file_name}, line {l}: a sentence of {count_words(part)} words exceeds the limit of "
                                        f"{tts.max_words()} words of {tts.prefix()} and is rendered as a single segment: "
                                        f"'{part[:60]}…'")
                        else:
                            for s, chunk in enumerate(chunks, 1):
                                words = count_words(chunk)
                                self._word_count += words
                                log(f"{file_name}[ {l: >3}.{s:<2}]: {self._timestamp(_samples(waveforms))}({words : >3} words): {cyan(chunk)}")
                                self._process_text(tts, chunk, tts_instruct, waveforms, voice_params)
                    if not dry_run and (self._labels_file_name or self._subtitles) and self._speech_end_samples > line_start:
                        self._labels.append((line_start / self._sample_rate, self._speech_end_samples / self._sample_rate, line))
                        self._label_speakers.append(speaker_name)

                waveforms.append(self._silence(self._new_line_silence_duration))

        return _mix_tails(waveforms)

    def generate_wav_from_file(self, input_file_path: str) -> None:
        """Renders text in a file.

        :param input_file_path:         the input file with the text to render
        """
        # First round to check that all speakers are configured.
        self._generate_wav_from_file(input_file_path, dry_run=True)

        if not self._dry_run:
            debug(f"Writing to '{self._output_file_name}' ...")
            output = sys.stdout.buffer if self._output_file_name is None else open(self._output_file_name, "wb")
            try:
                waveforms = self._generate_wav_from_file(input_file_path, dry_run=False)
                if waveforms:
                    self._write_output(output, waveforms)
                if self._labels_file_name:
                    self._write_labels()
            finally:
                if output is not None:
                    output.close()

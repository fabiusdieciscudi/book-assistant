#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
Paragraphs.py — Reads the paragraphs of a plain text or LaTeX file, with their line numbers.
"""

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from book_assistant.Commons import warning

# The same language tags as spellcheck, but Latin is not mapped to Italian.
LANGUAGE_CODES = {
    "catalan": "ca", "dutch": "nl", "english": "en", "french": "fr", "german": "de", "irish": "ga",
    "italian": "it", "latin": "la", "portuguese": "pt", "spanish": "es", "swedish": "sv", "turkish": "tr",
}
DEFAULT_LANGUAGE = "it"
_TAG = re.compile(r"(?<!\S)@(\w*)(?!\S)")


@dataclass
class Paragraph:
    line: int                                   # 1-based number of the first line in the file
    text: str                                   # without language tags; the lines of a LaTeX paragraph joined by \n
    languages: set[str] | None = field(default_factory=set)    # None: not known (LaTeX)
    end_line: int | None = None                 # the last line, for paragraphs on several lines
    tagged: str | None = None                   # plain text only: the text with its language tags

    @property
    def last_line(self) -> int:
        return self.end_line or self.line

    @property
    def source(self) -> str:
        """The text as written in the file (language tags included), but with multiple spaces collapsed."""
        return self.tagged if self.tagged is not None else self.text


def is_latex(path: Path) -> bool:
    return path.suffix.lower() == ".tex"


def read_any_paragraphs(path: Path, skip_title: bool = True) -> list[Paragraph]:
    """The paragraphs of a LaTeX file (by extension) or of a plain text file."""
    return read_tex_paragraphs(path) if is_latex(path) else read_paragraphs(path, skip_title)


def read_paragraphs(path: Path, skip_title: bool = True) -> list[Paragraph]:
    """Read the paragraphs of a plain text file: one per non-empty line; the first line (the title) is excluded,
    unless *skip_title* is False.

    Language tags (@english, @italian, … and a bare @ for Italian) switch the language of what follows, also across
    lines, as in spellcheck. They are removed from the text; each paragraph records the languages of its parts.
    """
    language = DEFAULT_LANGUAGE
    paragraphs = []

    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    for number, line in enumerate(lines, start=1):
        languages = set()
        position = 0
        for m in _TAG.finditer(line):
            if line[position:m.start()].strip():
                languages.add(language)
            name = m.group(1).lower()
            if not name:
                language = DEFAULT_LANGUAGE
            elif name in LANGUAGE_CODES:
                language = LANGUAGE_CODES[name]
            else:
                warning(f"{path.name}[{number}]: unsupported language: @{name}")
            position = m.end()
        if line[position:].strip():
            languages.add(language)

        text = _collapse(_TAG.sub("", line))
        if (number > 1 or not skip_title) and text:
            paragraphs.append(Paragraph(number, text, languages, tagged=_collapse(line)))

    return paragraphs


def read_tex_paragraphs(path: Path) -> list[Paragraph]:
    """Read the paragraphs of a LaTeX file: groups of consecutive non-empty lines, separated by empty lines. Groups made
    only of comments are skipped. Each line is stripped and its multiple spaces collapsed (they are not significant in
    LaTeX); the lines are joined by \\n, so that the line of each finding can be computed."""
    paragraphs = []
    block: list[str] = []
    start = 0

    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    def flush(end: int) -> None:
        if block and not all(line.lstrip().startswith("%") for line in block):
            paragraphs.append(Paragraph(start, "\n".join(block), None, end))
        block.clear()

    for number, line in enumerate(lines, start=1):
        if line.strip():
            if not block:
                start = number
            block.append(re.sub(r"[ \t]+", " ", line).strip())      # indentation and multiple spaces
        else:
            flush(number - 1)
    flush(len(lines))
    return paragraphs


def parse_range(value: str | None) -> tuple[int, int]:
    """The range of lines of --paragraphs: FROM-TO, FROM-, -TO or a single line number."""
    if not value:
        return 1, sys.maxsize
    m = re.fullmatch(r"\s*(\d*)\s*(-?)\s*(\d*)\s*", value)
    if not m or not (m.group(1) or m.group(3)) or (not m.group(2) and m.group(3)):
        raise ValueError(f"--paragraphs must be FROM-TO, FROM-, -TO or a single line number, got: {value}")
    first = int(m.group(1)) if m.group(1) else 1
    last = int(m.group(3)) if m.group(3) else (sys.maxsize if m.group(2) else first)
    if first > last:
        raise ValueError(f"--paragraphs: {first} is after {last}")
    return first, last


def in_range(paragraph: Paragraph, line_range: tuple[int, int]) -> bool:
    """Whether any line of *paragraph* is in *line_range*."""
    first, last = line_range
    return paragraph.line <= last and paragraph.last_line >= first


def _collapse(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", text).strip()

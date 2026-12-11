#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
LlmTask.py — Performs the author's task on a whole file or on a single paragraph with the Claude API.

The system prompt is a short description of the text the model receives, written by the tool, followed by the
author's prompt files: what to do and how to answer is up to them. The answer is free text.
"""

from dataclasses import dataclass
from typing import Any, Callable

from book_assistant.llm.Cache import hash_key
from book_assistant.llm.Client import ExchangeCallback, LlmClient, Usage, response_text
from book_assistant.llm.Paragraphs import Paragraph

# Change this whenever the description of the text or the messages change: it invalidates the local cache.
PROMPT_VERSION = "1"

# Answers on a whole chapter can be long (e.g. a rewriting); requests are streamed, as the SDK requires for them.
MAX_TOKENS = 64000

# The maximum seconds without data from the API while an answer is streamed (the SDK's default is 300). A summary of
# the model's reasoning is requested, so that data keeps flowing while it reasons; this is a safety net.
DEFAULT_TIMEOUT = 1200.0

UNITS = ("chapter", "paragraph")

_PREMISE = """\
You work on the manuscript of a book, following the instructions of its author, which come after this description of \
the text you receive.

{unit}

{format}

INSTRUCTIONS FROM THE AUTHOR:
"""

_CHAPTER = """\
The user message contains one file of the manuscript (usually a chapter), or the part of it selected by the author. \
Each paragraph is preceded by the number of its first line in the file, in square brackets (for instance [12]): use \
these numbers when you refer to a passage."""

_PARAGRAPH = """\
Each request contains a single paragraph of the manuscript, the TARGET, preceded by the number of its first line in \
the file, in square brackets (for instance [12]). It may be preceded by some CONTEXT paragraphs, which are for \
reference only: apply the instructions to the TARGET paragraph alone. If, according to the instructions, there is \
nothing to say about the TARGET paragraph, give an empty answer."""

_TEXT = """\
The file is plain text: its first line is the title, and every other non-empty line is a paragraph. Language tags \
switch the language of what follows them, also across paragraphs: @english, @french, @latin and so on; a bare @ goes \
back to the main language of the book. The tags are not part of the text."""

_LATEX = """\
The file is LaTeX source: a paragraph is a group of consecutive non-empty lines, whose line breaks are not \
significant; the lines of a paragraph are numbered consecutively from the number in brackets. Comments run from % to \
the end of the line. When you quote the text, quote it as written, markup included."""


@dataclass
class Answer:
    text: str
    truncated: bool = False                     # the answer reached MAX_TOKENS


class LlmTask:

    def __init__(self, prompts: list[str], unit: str, model: str, effort: str | None,
                 client_factory: Callable[[], Any] | None, on_exchange: ExchangeCallback | None = None,
                 timeout: float = DEFAULT_TIMEOUT):
        """
        :param prompts:         the texts of the prompt files (the task and the author's notes)
        :param unit:            "chapter" (one request for each file) or "paragraph" (one for each paragraph)
        :param model:           the model id
        :param effort:          the effort level, or None for the model default
        :param client_factory:  creates the API client; None in dry-run mode
        :param on_exchange:     called after each request (--verbose, --verbose-thinking)
        :param timeout:         the maximum seconds without data from the API while an answer is streamed
        """
        if unit not in UNITS:
            raise ValueError(f"Unknown unit: {unit}")
        self.unit = unit
        self._task = "\n\n".join(p.strip() for p in prompts if p.strip()) + "\n"
        self._llm = LlmClient(model, effort, client_factory, on_exchange, timeout, summarised_thinking=True)

    @property
    def usage(self) -> Usage:
        return self._llm.usage

    @property
    def model(self) -> str:
        return self._llm.model

    def _system_blocks(self, latex: bool) -> list[str]:
        """The description of the text, then the author's prompts (marked for prompt caching)."""
        premise = _PREMISE.format(unit=_CHAPTER if self.unit == "chapter" else _PARAGRAPH,
                                  format=_LATEX if latex else _TEXT)
        return [premise, self._task]

    def system_prompt(self, latex: bool = False) -> str:
        return "\n".join(self._system_blocks(latex))

    @staticmethod
    def chapter_message(file_name: str, paragraphs: list[Paragraph]) -> str:
        """The user message for --unit chapter: the name of the file and its numbered paragraphs."""
        return f"FILE: {file_name}\n<text>\n" + "\n\n".join(_numbered(p) for p in paragraphs) + "\n</text>"

    @staticmethod
    def paragraph_message(paragraph: Paragraph, context: list[Paragraph]) -> str:
        """The user message for --unit paragraph: the context paragraphs, then the target, numbered."""
        parts = []
        if context:
            parts.append("CONTEXT (previous paragraphs, for reference only):\n<context>\n"
                         + "\n\n".join(_numbered(p) for p in context) + "\n</context>\n")
        parts.append("TARGET paragraph:\n<target>\n" + _numbered(paragraph) + "\n</target>")
        return "\n".join(parts)

    def cache_key(self, user: str, latex: bool) -> str:
        """A hash of everything that can change the answer."""
        return hash_key({
            "version":  PROMPT_VERSION,
            "model":    self._llm.model,
            "effort":   self._llm.effort,
            "system":   self.system_prompt(latex),
            "user":     user,
        })

    def perform(self, user: str, latex: bool, label: str = "", on_thinking: Callable[[str], None] | None = None) \
            -> Answer:
        """Send one request and return the answer; *on_thinking* is called with each piece of the summary of the
        model's reasoning as it arrives.

        :raises RuntimeError: if the model declined the request or stopped for another unexpected reason
        """
        response = self._llm.send(self._system_blocks(latex), user, MAX_TOKENS, stream=True, label=label, latex=latex,
                                  on_thinking=on_thinking)
        if response.stop_reason == "refusal":
            raise RuntimeError("The model declined the request (stop reason: refusal)")
        if response.stop_reason not in ("end_turn", "stop_sequence", "max_tokens"):
            raise RuntimeError(f"Unexpected stop reason: {response.stop_reason}")
        return Answer(response_text(response).strip(), response.stop_reason == "max_tokens")


def _numbered(paragraph: Paragraph) -> str:
    return f"[{paragraph.line}] {paragraph.source}"

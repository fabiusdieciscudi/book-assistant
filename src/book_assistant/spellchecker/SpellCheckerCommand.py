#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

import os
import re
from argparse import ArgumentParser
from pathlib import Path
from language_tool_python import LanguageTool
from ..CommandBase import CommandBase
from ..Commons import log, red, debug, error, measure_time, warning

_SPELLCHECK_COMMAND = "spellcheck"
_DEFAULT_TIMEOUT = 10.0
_DEFAULT_LANGUAGE = "english"

_LANGUAGE_MAP = {
    'catalan':    'ca',
    'dutch':      'nl',
    'english':    'en',
    'french':     'fr',
    'german':     'de',
    'irish':      'ga',
    'italian':    'it',
    'latin':      'la', # unused, latin only deals with custom dictionaries
    'portuguese': 'pt',
    'spanish':    'es',
    'swedish':    'sv',
    'turkish':    'tr'
}

_TAG = re.compile(r"(?<!\S)@(\S*)")         # a language tag is a word that starts with @, separated by whitespace
_WORD = re.compile(r"[^\W\d_]+")              # a word, for the languages without LanguageTool: a run of letters
_NOT_IN_DICTIONARY = "NOT_IN_DICTIONARY"


def _unsupported_tag(lang: str) -> str:
    """The message for a language tag (without the @) that isn't in _LANGUAGE_MAP, including an empty one."""
    return f"Unsupported language: @{lang}" if lang else "'@' without a language"


class SpellCheckerCommand(CommandBase):

    def __init__(self):
        super().__init__(_SPELLCHECK_COMMAND)
        self._lang_tools: dict[str, LanguageTool] = {}
        self._dictionary: dict[str, set[str]] = {}
        self._timeout: float = _DEFAULT_TIMEOUT
        self._language: str = _DEFAULT_LANGUAGE

    def process_args(self, parser: ArgumentParser) -> None:
        parser.add_argument("--dict", action="append", default=None,
                            help="Optional custom dictionary file. Can be repeated.")

    def run(self, args) -> None:
        if args.timeout is not None and args.timeout <= 0:
            raise ValueError(f"--timeout must be positive, got: {args.timeout}")
        self._timeout = args.timeout if args.timeout is not None else _DEFAULT_TIMEOUT
        language = args.language or _DEFAULT_LANGUAGE
        if language not in _LANGUAGE_MAP:
            raise ValueError(f"Unsupported language: {language} - valid values: {', '.join(_LANGUAGE_MAP)}")
        self._language = language
        debug(f"Default language: {language}")
        for dict_file in (args.dict or []):
            self._load_dictionary(dict_file)
            log(f"Custom dictionary loaded from: {dict_file}")
        try:
            super().run(args)
        finally:
            self._close()

    def _load_dictionary(self, file_path: str | Path) -> None:
        file_path = Path(file_path).resolve()

        if not file_path.is_file():
            raise FileNotFoundError(f"File not found: {file_path}")

        lang = self._language

        with open(file_path, encoding="utf-8") as f:
            for line_number, raw_line in enumerate(f, 1):
                line = raw_line.split('#', 1)[0].strip()     # a comment can fill the line, or follow a word or a section

                if not line:
                    continue

                if line.startswith('@'):
                    lang = line[1:].strip().lower()
                    if lang not in _LANGUAGE_MAP:
                        error(f"{file_path}[{line_number}]: {_unsupported_tag(lang)}")
                    continue

                word = line.strip()
                if word:
                    self._dictionary.setdefault(lang, set()).add(word)

    def _run(self, args, file_path: Path) -> None:
        current_lang_name = self._language
        current_lang_code = _LANGUAGE_MAP[current_lang_name]
        accumulator: list[str] = []                 # the pieces of text in the current language
        line_number = 0

        file_name = file_path.name
        debug(f"Processing: {file_name}...")

        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()

        for line in lines:
            line_number += 1
            log(f"{file_name}[{line_number}/{len(lines)}]", new_line=False)
            line = line.replace("’", "'")
            position = 0

            # The text between the tags goes to LanguageTool as written, punctuation included: the rules that look at
            # the context (e.g. than/then) need it.
            for tag in _TAG.finditer(line):
                accumulator.append(line[position:tag.start()])
                position = tag.end()
                requested_lang = tag.group(1).lower()

                if requested_lang not in _LANGUAGE_MAP:
                    error(f"{file_name}[{line_number}]: {_unsupported_tag(requested_lang)}")
                else:
                    new_lang_code = _LANGUAGE_MAP[requested_lang]
                    if new_lang_code != current_lang_code:
                        self._check_text(accumulator, current_lang_code, current_lang_name, file_name, line_number)
                        accumulator = []
                        current_lang_code = new_lang_code
                        current_lang_name = requested_lang

            accumulator.append(line[position:])
            self._check_text(accumulator, current_lang_code, current_lang_name, file_name, line_number)
            accumulator = []

    def _close(self) -> None:
        for tool in self._lang_tools.values():
            if tool:
                tool.close()
        self._lang_tools.clear()

    def _get_or_create_tool(self, lang_code: str) -> LanguageTool | None:
        """Return a cached LanguageTool, creating it on first use.

        :param lang_code:   BCP-47 language code
        :return:            the LanguageTool instance
        """
        if lang_code not in self._lang_tools:
            if lang_code == 'la':
                warning("No LanguageTool for latin, will only use custom dictionaries.")
                self._lang_tools[lang_code] = None
            else:
                self._lang_tools[lang_code] = self._create_language_tool(lang_code)
        return self._lang_tools[lang_code]

    def _create_language_tool(self, lang_code: str) -> LanguageTool:
        """Instantiate a LanguageTool for the given language code.

        :param lang_code:   BCP-47 language code
        :return:            a new LanguageTool instance
        """
        os.environ['JAVA_HOME'] = os.environ['JAVA17_HOME']
        tool, seconds = measure_time(lambda: LanguageTool(lang_code, config={
            'cacheSize': 2000,
            'pipelineCaching': True,
            'maxPipelinePoolSize': 200,
            'pipelineExpireTimeInSeconds': 7200,
            'maxCheckThreads': 20,
            'maxCheckTimeMillis': int(self._timeout * 1000),
        }))
        debug(f"LanguageTool for {lang_code} created in: {seconds:.3f} sec (timeout: {self._timeout:g} sec)")
        return tool

    def _check_text(self,
                    accumulator: list[str],
                    lang_code: str,
                    lang_name: str,
                    file_name: str,
                    line_number: int) -> None:
        """Run LanguageTool on the accumulated text and report spelling errors.

        :param accumulator:     pieces of text collected since the last flush, as written in the file
        :param lang_code:       BCP-47 language code
        :param lang_name:       human-readable language name (used for dictionary lookup)
        :param file_name:       source file name (for error messages)
        :param line_number:     current line number (for error messages)
        """
        partial_text = ' '.join(piece.strip() for piece in accumulator if piece.strip())
        if not partial_text:
            return

        known_words = self._dictionary.get(lang_name, set())
        tool = self._get_or_create_tool(lang_code)

        if tool is None:
            # No LanguageTool: every word must be in the custom dictionaries, as written or with a lowercase initial
            # (a capital at the start of a sentence).
            for word in _WORD.findall(partial_text):
                if word not in known_words and word[0].lower() + word[1:] not in known_words:
                    log(f"{file_name}[{line_number}]: '{lang_name}' '{red(word)}' {_NOT_IN_DICTIONARY}")
            return

        matches = tool.check(partial_text)

        errors = [
            m for m in matches
            if m.rule_id.startswith('MORFOLOGIK_RULE')
               or 'TYPO' in m.rule_id
               or m.category == 'TYPOS'
        ]

        for err in errors:
            if err.matched_text not in known_words:
                log(f"{file_name}[{line_number}]: '{lang_name}' '{red(err.matched_text)}' {err.category}")

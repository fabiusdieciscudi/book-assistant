#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
LlmCommandBase.py — The base class of the commands that use the Claude API or a local model: the options they share,
the API key, the author's prompt files, the cache folder, the output file, parallel requests with progress, and
--verbose.
"""

import argparse
import json
import os
import sys
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, TypeVar

from book_assistant.CommandBase import CommandBase
from book_assistant.Commons import log, debug, error, warning, blue, green
from book_assistant.llm.Client import API_KEY_VARIABLE, DEFAULT_MODEL, EFFORTS, ExchangeCallback, Usage, \
    anthropic_client, is_local_model, local_client_factory, thinking_text
from book_assistant.llm.Paragraphs import parse_range

DEFAULT_CONTEXT = 1
DEFAULT_PARALLEL = 4

T = TypeVar("T")

# The parsers on which the shared options have already been declared: all the commands share a single parser, and an
# option can be declared only once.
_configured_parsers: "weakref.WeakSet[argparse.ArgumentParser]" = weakref.WeakSet()


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    """Declare the options shared by grammarcheck and llmtask (once per parser)."""
    if parser in _configured_parsers:
        return
    _configured_parsers.add(parser)
    who = "grammarcheck, llmtask"
    parser.add_argument("--prompt-file", dest="llm_prompt_files", action="append", default=None, metavar="FILE",
                        help=f"{who}: a text added to the system prompt (grammarcheck: the author's notes, after the "
                             f"rules; llmtask: the instructions of the task, and the author's notes). Can be repeated.")
    parser.add_argument("--paragraphs", dest="llm_paragraphs", default=None, metavar="FROM-TO",
                        help=f"{who}: only the paragraphs with a line in this range of lines "
                             f"(e.g. 12-30, 12-, -30, 12).")
    parser.add_argument("--context-paragraphs", dest="llm_context", type=int, default=DEFAULT_CONTEXT, metavar="N",
                        help=f"{who}: previous paragraphs sent as context with each paragraph (llmtask: only with "
                             f"--unit paragraph; default: {DEFAULT_CONTEXT}).")
    parser.add_argument("--llm-model", dest="llm_model", default=DEFAULT_MODEL, metavar="MODEL",
                        help=f"{who}: Claude model (default: {DEFAULT_MODEL}), or a local model run with MLX on "
                             f"Apple Silicon: a Hugging Face id (e.g. Qwen/Qwen3-30B-A3B-MLX-4bit) or a folder.")
    parser.add_argument("--llm-effort", dest="llm_effort", choices=EFFORTS, default=None,
                        help=f"{who}: effort level (default: the model's default; ignored by local models).")
    parser.add_argument("--llm-parallel", dest="llm_parallel", type=int, default=DEFAULT_PARALLEL, metavar="N",
                        help=f"{who}: concurrent requests (default: {DEFAULT_PARALLEL}; local models: always 1).")
    parser.add_argument("--max-requests", dest="llm_max_requests", type=int, default=None, metavar="N",
                        help=f"{who}: for debugging, send at most N requests in all, then stop: the paragraphs that "
                             f"follow, cached ones included, are not processed (default: no limit).")
    parser.add_argument("--cache", dest="llm_cache", default=None, metavar="FOLDER",
                        help=f"{who}: cache folder (default: .grammarcheck-cache or .llmtask-cache next to the input).")
    parser.add_argument("--no-cache", dest="llm_no_cache", action="store_true", default=False,
                        help=f"{who}: neither read nor write the cache.")
    parser.add_argument("--verbose", dest="llm_verbose", action="store_true", default=False,
                        help=f"{who}: show the prompts and the responses as they are exchanged, the model's "
                             f"reasoning included (requests are sent one at a time).")
    parser.add_argument("--verbose-thinking", dest="llm_verbose_thinking", action="store_true", default=False,
                        help=f"{who}: show only a summary of the model's reasoning for each request, on stderr "
                             f"(implied by --verbose).")


class LlmCommandBase(CommandBase):

    def __init__(self, name: str, cache_folder: str):
        """
        :param name:            the name of the command
        :param cache_folder:    the default name of the cache folder, created next to the input
        """
        super().__init__(name)
        # Creates the API client; replaceable by tests.
        self.client_factory: Callable[[], Any] | None = None
        self._cache_folder_name = cache_folder
        self._line_range: tuple[int, int] = (1, sys.maxsize)
        self._verbose = False
        self._verbose_thinking = False
        self._live_thinking = False                 # the reasoning is shown as it arrives (streamed requests)
        self._parallel = DEFAULT_PARALLEL
        self._out = sys.stdout
        self._output: str | None = None
        self._prompts_shown: set[bool] = set()
        self._max_requests: int | None = None
        self._requests_left: int | None = None      # under --max-requests
        self._stopped = False                       # --max-requests reached

    def process_args(self, parser: argparse.ArgumentParser) -> None:
        add_common_arguments(parser)

    # ------------------------------------------------------------------------------------------------- setting up

    def _check_common_args(self, args) -> None:
        if args.llm_context < 0:
            raise ValueError(f"--context-paragraphs must not be negative, got: {args.llm_context}")
        if args.llm_parallel < 1:
            raise ValueError(f"--llm-parallel must be at least 1, got: {args.llm_parallel}")
        if args.llm_max_requests is not None and args.llm_max_requests < 1:
            raise ValueError(f"--max-requests must be at least 1, got: {args.llm_max_requests}")
        self._max_requests = self._requests_left = args.llm_max_requests
        self._stopped = False
        self._timeout(args, None)                   # validated now, before any request
        self._line_range = parse_range(args.llm_paragraphs)

    def _api_client_factory(self, args) -> tuple[bool, Callable[[], Any] | None]:
        """(False, None) if the API key is missing; (True, None) in dry-run mode; (True, factory) otherwise. A local model
        needs no API key."""
        if args.dry_run:
            return True, None
        if is_local_model(args.llm_model):
            if args.llm_effort:
                warning("--llm-effort is ignored by local models")
            return True, self.client_factory or local_client_factory(args.llm_model)
        if not os.environ.get(API_KEY_VARIABLE):
            error(f"Missing API key: set the {API_KEY_VARIABLE} environment variable.")
            return False, None
        return True, self.client_factory or anthropic_client

    @staticmethod
    def _read_prompt_files(args) -> list[str]:
        texts = []
        for prompt_file in args.llm_prompt_files or []:
            with open(prompt_file, encoding="utf-8") as f:
                texts.append(f.read())
            log(f"Prompt file: {prompt_file}")
        return texts

    @staticmethod
    def _timeout(args, default: float | None) -> float | None:
        """The --timeout option, or *default* if it isn't given."""
        timeout = getattr(args, "timeout", None)
        if timeout is None:
            return default
        if timeout <= 0:
            raise ValueError(f"--timeout must be positive, got: {timeout}")
        return timeout

    def _setup_verbose(self, args, live_thinking: bool = False) -> None:
        """
        :param live_thinking:   whether the command streams its requests and shows the reasoning as it arrives; if
                                so, requests are sent one at a time with --verbose-thinking too
        """
        self._verbose = args.llm_verbose
        self._verbose_thinking = args.llm_verbose or args.llm_verbose_thinking
        self._live_thinking = live_thinking and self._verbose_thinking
        # A local model runs one request at a time.
        local = is_local_model(args.llm_model)
        self._parallel = 1 if self._verbose or self._live_thinking or local else args.llm_parallel
        self._prompts_shown = set()

    def _exchange_callback(self) -> ExchangeCallback | None:
        """What to call after each request: the whole exchange is shown with --verbose, only the model's reasoning
        with --verbose-thinking (unless it has already been shown as it arrived)."""
        if self._verbose:
            return self._show_exchange
        if self._verbose_thinking and not self._live_thinking:
            return self._show_thinking
        return None

    def _thinking_printer(self, label: str) -> "_ThinkingPrinter | None":
        """With live thinking, an object that prints each piece of the model's reasoning on stderr as it arrives."""
        return _ThinkingPrinter(label) if self._live_thinking else None

    def _cache_folder(self, args) -> Path | None:
        """The cache folder, or None with --no-cache."""
        if args.llm_no_cache:
            return None
        if args.llm_cache:
            return Path(args.llm_cache)
        path = Path(args.path).resolve()
        return (path if path.is_dir() else path.parent) / self._cache_folder_name

    def _open_output(self, args) -> None:
        self._output = getattr(args, "output", None)
        self._out = open(self._output, "w", encoding="utf-8") if self._output else sys.stdout

    def _close_output(self, what: str) -> None:
        if self._out is not sys.stdout:
            self._out.close()
            self._out = sys.stdout
            log(f"{what} written to {self._output}")

    # ------------------------------------------------------------------------------------------------- requests

    def _execute(self, file_name: str, jobs: list[tuple[Any, str, Callable[[Callable[[str], None]], T]]],
                 total: int) -> dict[Any, T | Exception]:
        """Run *jobs* (key, label, function) on --llm-parallel threads. Each function receives a callable to report a
        request sent, with a description of where (e.g. "[12]"), and returns its result; *total* is the number of
        requests. Returns the result, or the exception raised, of each job by its key."""
        sent = 0
        lock = threading.Lock()

        def progress(where: str) -> None:
            nonlocal sent
            with lock:
                sent += 1
                log(f"{file_name}: request {sent}/{total} — {file_name}{where}", new_line=False)

        results: dict[Any, T | Exception] = {}
        with ThreadPoolExecutor(max_workers=self._parallel) as executor:
            futures = {executor.submit(function, progress): (key, label) for key, label, function in jobs}
            for future in as_completed(futures):
                key, label = futures[future]
                try:
                    results[key] = future.result()
                except Exception as e:
                    debug(f"{label}: {type(e).__name__}: {e}")
                    results[key] = e
        return results

    def _allow_requests(self, wanted: int) -> bool:
        """Whether *wanted* more requests fit in --max-requests. If they don't, the command stops: this and the
        following paragraphs, and the following files, are not processed."""
        if self._stopped:
            return False
        if self._requests_left is not None:
            if wanted > self._requests_left:
                self._stopped = True
                log(f"Stopping: --max-requests {self._max_requests} reached.")
                return False
            self._requests_left -= wanted
        return True

    @staticmethod
    def _failure(e: Exception) -> str:
        return str(e) or type(e).__name__

    # ------------------------------------------------------------------------------------------------- --verbose

    def _show_system_prompt(self, latex: bool, system_prompt: str) -> None:
        """Print the system prompt on stderr, once for each kind of file (--verbose)."""
        if self._verbose and latex not in self._prompts_shown:
            self._prompts_shown.add(latex)
            _stderr(f"\n==== System prompt ({'LaTeX' if latex else 'text'}) ====\n{_paint(system_prompt, blue)}")

    def _show_exchange(self, label: str, user: str, response: Any, system: str = "", latex: bool = False) -> None:
        """Prints a request (in blue) and its response (in green) on stderr (--verbose); the headers keep the default
        colour, and colours are used only on a terminal. The system prompt, printed once, is sent with every request:
        a line in the default colour recalls it, with what the server's prompt cache did with it."""
        u = response.usage
        cache_read = getattr(u, "cache_read_input_tokens", None) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", None) or 0
        tokens = f"input {u.input_tokens}, cache read {cache_read}, cache write {cache_write}, output {u.output_tokens}"
        if cache_read:
            server_cache = f"reused by the server from its prompt cache ({cache_read} tokens)"
        elif cache_write:
            server_cache = f"stored by the server in its prompt cache ({cache_write} tokens)"
        else:
            server_cache = "not cached by the server"
        system_line = (f"[system prompt ({'LaTeX' if latex else 'text'}) as above, {len(system)} characters, sent with "
                       f"this request; {server_cache}]\n")
        answer = []
        for block in response.content:
            kind = getattr(block, "type", None)
            if kind == "thinking" and self._live_thinking:
                answer.append("[thinking: shown above, as it arrived]")
            elif kind == "thinking":
                answer.append(f"[thinking]\n{getattr(block, 'thinking', '')}")
            elif kind == "redacted_thinking":
                answer.append("[redacted thinking]")
            elif kind == "text":
                try:
                    answer.append(json.dumps(json.loads(block.text), ensure_ascii=False, indent=1))
                except ValueError:
                    answer.append(block.text)
        _stderr(f"\n==== {label}: request ====\n{system_line}{_paint(user, blue)}\n"
                f"---- {label}: response (stop reason: {response.stop_reason}; tokens: {tokens}) ----\n"
                f"{_paint(chr(10).join(answer), green)}")

    def _show_thinking(self, label: str, user: str, response: Any, system: str = "", latex: bool = False) -> None:
        """Prints the summary of the model's reasoning for a request on stderr, in green (--verbose-thinking)."""
        text = thinking_text(response) or "(no reasoning returned)"
        _stderr(f"\n==== {label}: thinking ====\n{_paint(text, green)}")

    def _show_cached(self, label: str, detail: str = "") -> None:
        if self._verbose:
            _stderr(f"\n==== {label}: from cache{detail}")

    @staticmethod
    def _log_usage(usage: Usage | None) -> None:
        if usage and usage.requests:
            log(f"Requests: {usage.requests} — tokens: input {usage.input_tokens}, cache write "
                f"{usage.cache_creation_input_tokens}, cache read {usage.cache_read_input_tokens}, "
                f"output {usage.output_tokens}")


class _ThinkingPrinter:
    """Prints the pieces of the model's reasoning on stderr as they arrive, in green, after a header printed with the
    first piece; finish() ends the last line."""

    def __init__(self, label: str):
        self._label = label
        self._started = False

    def __call__(self, piece: str) -> None:
        if not self._started:
            self._started = True
            print(f"\n==== {self._label}: thinking ====", file=sys.stderr, flush=True)
        print(_paint(piece, green), end="", file=sys.stderr, flush=True)

    def finish(self) -> None:
        if self._started:
            print(file=sys.stderr, flush=True)


def _stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def _paint(text: str, colour: Callable[[str], str]) -> str:
    """*text* in *colour* if stderr is a terminal, line by line (so that each line is coloured even if the terminal or a
    pager resets the attributes at the end of a line)."""
    if not sys.stderr.isatty():
        return text
    return "\n".join(colour(line) if line else line for line in text.split("\n"))

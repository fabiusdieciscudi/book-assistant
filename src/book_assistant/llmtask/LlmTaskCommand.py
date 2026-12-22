#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
LlmTaskCommand.py — The llmtask command: performs a task described by the author in one or more prompt files, on a
whole file or on each paragraph, with the Claude API, and prints the answers.
"""

import argparse
from collections import Counter
from pathlib import Path

from book_assistant.Commons import log, debug, error, warning
from book_assistant.llm.Cache import JsonCache
from book_assistant.llm.LlmCommandBase import LlmCommandBase
from book_assistant.llm.Paragraphs import in_range, is_latex, read_any_paragraphs
from book_assistant.llmtask.LlmTask import LlmTask, Answer, DEFAULT_TIMEOUT, MAX_TOKENS, UNITS

_LLMTASK_COMMAND = "llmtask"
_DEFAULT_CACHE_FOLDER = ".llmtask-cache"
_DEFAULT_UNIT = "chapter"


class LlmTaskCommand(LlmCommandBase):

    def __init__(self):
        super().__init__(_LLMTASK_COMMAND, _DEFAULT_CACHE_FOLDER)
        self._task: LlmTask | None = None
        self._cache: JsonCache | None = None
        self._totals: Counter = Counter()
        self._single_file = False

    def process_args(self, parser: argparse.ArgumentParser) -> None:
        super().process_args(parser)
        parser.add_argument("--unit", dest="llmtask_unit", choices=UNITS, default=_DEFAULT_UNIT,
                            help=f"llmtask: send each file whole (chapter) or each paragraph separately (paragraph) "
                                 f"(default: {_DEFAULT_UNIT}).")

    def run(self, args) -> None:
        self._check_common_args(args)
        if not args.llm_prompt_files:
            error("llmtask needs at least one --prompt-file, with the instructions of the task.")
            return
        ready, client_factory = self._api_client_factory(args)
        if not ready:
            return
        prompts = self._read_prompt_files(args)
        self._setup_verbose(args, live_thinking=True)
        self._task = LlmTask(prompts, args.llmtask_unit, args.llm_model, args.llm_effort, client_factory,
                             self._exchange_callback(), self._timeout(args, DEFAULT_TIMEOUT))
        debug(f"System prompt:\n{self._task.system_prompt()}")
        folder = self._cache_folder(args)
        self._cache = JsonCache(folder) if folder else None
        self._totals = Counter()
        self._single_file = Path(args.path).resolve().is_file()
        self._open_output(args)
        try:
            super().run(args)
        finally:
            self._close_output("Answers")
            self._log_totals(args)
        if self._totals["failed"]:                  # a non-zero exit status, e.g. for make
            raise RuntimeError(f"{self._totals['failed']} requests failed.")

    def _run(self, args, path: Path) -> None:
        if self._stopped:                           # --max-requests
            return
        file_name = path.name
        latex = is_latex(path)
        paragraphs = read_any_paragraphs(path, skip_title=False)
        targets = [i for i, p in enumerate(paragraphs) if in_range(p, self._line_range)]
        if not targets:
            log(f"{file_name}: no paragraphs to process.")
            return

        requests = []                               # (where, user message): where is e.g. "[12]", or "" for all
        if self._task.unit == "chapter":
            selected = [paragraphs[i] for i in targets]
            first, last = selected[0].line, selected[-1].last_line
            where = "" if len(selected) == len(paragraphs) else f"[{first}]" if first == last else f"[{first}-{last}]"
            requests.append((where, self._task.chapter_message(file_name, selected)))
        else:
            for i in targets:
                context = paragraphs[max(0, i - args.llm_context):i]
                requests.append((f"[{paragraphs[i].line}]", self._task.paragraph_message(paragraphs[i], context)))

        answers: dict[int, Answer | Exception] = {}
        jobs = []
        for n, (where, user) in enumerate(requests):
            key = self._task.cache_key(user, latex)
            data = self._cache.get(key) if self._cache else None
            if data is not None and isinstance(data.get("text"), str):
                answers[n] = Answer(data["text"])
                self._totals["cached"] += 1
                if not args.dry_run:
                    self._show_cached(file_name + where)
            else:
                jobs.append((n, file_name + where, self._job(file_name, where, user, key, latex)))

        if args.dry_run:
            log(f"{file_name}: {len(requests)} requests, {len(requests) - len(jobs)} in cache, "
                f"{len(jobs)} to send.")
            self._totals["requests"] += len(requests)
            return

        for n, (request, _, _) in enumerate(jobs):  # --max-requests: the requests in order, up to the limit
            if not self._allow_requests(1):
                requests = requests[:request]
                jobs = jobs[:n]
                break

        if jobs:
            self._show_system_prompt(latex, self._task.system_prompt(latex))
        answers.update(self._execute(file_name, jobs, len(jobs)))
        self._print(file_name, requests, answers)

    def _job(self, file_name: str, where: str, user: str, key: str, latex: bool):
        def job(progress) -> Answer:
            printer = self._thinking_printer(file_name + where)
            try:
                answer = self._task.perform(user, latex, file_name + where, printer)
            finally:
                if printer:
                    printer.finish()
            progress(where)
            if self._cache and not answer.truncated:
                self._cache.put(key, {"text": answer.text}, self._task.model)
            return answer
        return job

    def _print(self, file_name: str, requests: list[tuple[str, str]], answers: dict) -> None:
        for n, (where, _) in enumerate(requests):
            header = file_name + where
            self._totals["requests"] += 1
            answer = answers[n]
            if isinstance(answer, Exception):
                error(f"{header}: {self._failure(answer)}")
                self._totals["failed"] += 1
                continue
            if answer.truncated:
                warning(f"{header}: the answer was truncated at {MAX_TOKENS} tokens (not cached).")
                self._totals["truncated"] += 1
            if not answer.text and self._task.unit == "paragraph":
                continue                            # nothing to say about this paragraph
            text = answer.text + ("\n[truncated]" if answer.truncated else "")
            if self._single_file and self._task.unit == "chapter":
                print(text, file=self._out, flush=True)     # a single answer: no header (e.g. a translation)
            else:
                print(f"{header}:\n{text}\n", file=self._out, flush=True)

    def _log_totals(self, args) -> None:
        t = self._totals
        if args.dry_run:
            log(f"Total: {t['requests']} requests, {t['cached']} in cache.")
            return
        text = f"Total: {t['requests']} answers ({t['cached']} from cache)"
        if t["failed"]:
            text += f", {t['failed']} failed"
        if t["truncated"]:
            text += f", {t['truncated']} truncated"
        log(text)
        self._log_usage(self._task.usage if self._task else None)

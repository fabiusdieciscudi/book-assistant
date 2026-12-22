#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
GrammarCheckerCommand.py — The grammarcheck command: checks each paragraph against a closed list of grammar rules
with the Claude API.
"""

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from book_assistant.Commons import log, debug, error, warning, red, red2, yellow, cyan, magenta2, orange
from book_assistant.grammarchecker.LlmChecker import LlmChecker, ResultCache, Finding, DEFAULT_CORRECTIONS, \
    accumulate
from book_assistant.grammarchecker.Rules import LEVELS, load_rules, read_settings, select_rules
from book_assistant.llm.LlmCommandBase import LlmCommandBase
from book_assistant.llm.Paragraphs import Paragraph, in_range, is_latex, read_any_paragraphs

_GRAMMARCHECK_COMMAND = "grammarcheck"
_DEFAULT_CACHE_FOLDER = ".grammarcheck-cache"

# The built-in rules, always used unless --no-builtin-rules is given (installed with the package, editable install).
EMBEDDED_RULES = Path(__file__).parent / "rules" / "grammarcheck-it.yaml"

_LEVEL_COLOURS = {"error": red, "warning": yellow, "note": cyan}

# The end of a sentence: terminal punctuation, optional closing quotes or brackets (including the } of a LaTeX
# argument), then a space followed by a capital letter, an opening quote, a dash, a bracket or a LaTeX command, or the
# end of the text. «"Vieni!" disse.» and «\\sjm{Vieni!} disse.» are thus single sentences.
_SENTENCE_END = re.compile(r'[.!?…]+[»"”’)\]}]*(?=\s+(?:[«"“(\[{\\—–-]|[A-ZÀ-ÖØ-Ý])|\s*$)')


@dataclass
class _Outcome:
    runs: list[list[Finding]] | None = None     # one list per run (more than one with --repeat)
    cached: bool = False
    failure: str | None = None
    total_runs: int = 1                         # runs accumulated in runs[0] (with --runs)


class _SwitchAction(argparse.Action):
    """Appends (pattern, enabled) pairs to a single list, so that --enable-rule and --disable-rule keep their
    relative order. Each value may be a comma-separated list of patterns."""

    def __call__(self, parser, namespace, values, option_string=None):
        switches = getattr(namespace, self.dest) or []
        switches.extend((p.strip(), self.const) for p in values.split(",") if p.strip())
        setattr(namespace, self.dest, switches)


class GrammarCheckerCommand(LlmCommandBase):

    def __init__(self):
        super().__init__(_GRAMMARCHECK_COMMAND, _DEFAULT_CACHE_FOLDER)
        self._checker: LlmChecker | None = None
        self._cache: ResultCache | None = None
        self._report = None
        self._levels: dict[str, str] = {}
        self._show_unconfirmed = False
        self._totals: Counter = Counter()

    def process_args(self, parser: argparse.ArgumentParser) -> None:
        super().process_args(parser)
        parser.add_argument("--rules", dest="grammar_rules", action="append", default=None, metavar="FILE",
                            help="grammarcheck: YAML rules file, added to the built-in rules (a rule with the same id "
                                 "replaces the previous one). Can be repeated.")
        parser.add_argument("--no-builtin-rules", dest="grammar_no_builtin_rules", action="store_true", default=False,
                            help=f"grammarcheck: don't use the built-in rules ({EMBEDDED_RULES.name}).")
        parser.add_argument("--rule-settings", dest="grammar_rule_settings", action="append", default=None,
                            metavar="FILE",
                            help="grammarcheck: file with 'RULE-ID: on|off' lines (wildcards allowed). "
                                 "Can be repeated.")
        parser.add_argument("--enable-rule", dest="grammar_switches", action=_SwitchAction, const=True,
                            default=None, metavar="ID",
                            help="grammarcheck: enable rules (id, wildcard or comma-separated list). Can be repeated.")
        parser.add_argument("--disable-rule", dest="grammar_switches", action=_SwitchAction, const=False,
                            default=None, metavar="ID",
                            help="grammarcheck: disable rules (id, wildcard or comma-separated list). Can be repeated.")
        parser.add_argument("--min-level", dest="grammar_min_level", choices=LEVELS, default=LEVELS[-1],
                            help=f"grammarcheck: least severe level to check (default: {LEVELS[-1]}).")
        parser.add_argument("--corrections", dest="grammar_corrections", type=int, default=DEFAULT_CORRECTIONS,
                            metavar="N",
                            help=f"grammarcheck: maximum alternative corrections for each finding "
                                 f"(default: {DEFAULT_CORRECTIONS}).")
        parser.add_argument("--show-unconfirmed", dest="grammar_show_unconfirmed", action="store_true", default=False,
                            help="grammarcheck: also show the findings that the model itself found not to be "
                                 "violations (hidden by default).")
        parser.add_argument("--report", dest="grammar_report", default=None, metavar="FILE",
                            help="grammarcheck: also write the findings to this JSONL file (overwritten).")
        parser.add_argument("--runs", dest="grammar_runs", type=int, default=1, metavar="N",
                            help="grammarcheck: accumulate at least N runs for each paragraph, adding to those already "
                                 "in the cache, and report the union of their findings (default: 1).")
        parser.add_argument("--repeat", dest="grammar_repeat", type=int, default=1, metavar="N",
                            help="grammarcheck: send each paragraph N times and report inconsistent results "
                                 "(for testing; implies --no-cache).")

    def run(self, args) -> None:
        self._check_common_args(args)
        if args.grammar_repeat < 1:
            raise ValueError(f"--repeat must be at least 1, got: {args.grammar_repeat}")
        if args.grammar_runs < 1:
            raise ValueError(f"--runs must be at least 1, got: {args.grammar_runs}")
        if args.grammar_runs > 1 and args.grammar_repeat > 1:
            raise ValueError("--runs and --repeat can't be used together")
        if args.grammar_corrections < 1:
            raise ValueError(f"--corrections must be at least 1, got: {args.grammar_corrections}")

        rules_files = ([] if args.grammar_no_builtin_rules else [EMBEDDED_RULES]) + (args.grammar_rules or [])
        if not rules_files:
            error("No rules: --no-builtin-rules requires at least one --rules.")
            return
        if not args.grammar_no_builtin_rules:
            log(f"Using the built-in rules: {EMBEDDED_RULES}")
        all_rules = load_rules(rules_files)
        switches = read_settings(args.grammar_rule_settings or []) + (args.grammar_switches or [])
        rules = select_rules(all_rules, switches, args.grammar_min_level)
        if not rules.rules:
            error("No active rules.")
            return
        self._levels = {r.id: r.level for r in rules.rules}
        log(f"Rules: {len(rules.rules)} active of {len(all_rules.rules)} (language: {rules.language})")
        debug(f"Active rules: {', '.join(rules.ids())}")

        ready, client_factory = self._api_client_factory(args)
        if not ready:
            return
        notes = self._read_prompt_files(args)
        self._setup_verbose(args)
        self._checker = LlmChecker(rules, args.llm_model, args.llm_effort, client_factory,
                                   args.grammar_corrections, notes, self._exchange_callback(),
                                   self._timeout(args, None), self._verbose_thinking)
        debug(f"System prompt:\n{self._checker.system_prompt()}")

        folder = None if args.grammar_repeat > 1 else self._cache_folder(args)
        self._cache = ResultCache(folder) if folder else None

        self._show_unconfirmed = args.grammar_show_unconfirmed
        self._totals = Counter()
        self._report = open(args.grammar_report, "w", encoding="utf-8") if args.grammar_report else None
        self._open_output(args)
        try:
            super().run(args)
        finally:
            if self._report:
                self._report.close()
            self._close_output("Findings")
            self._log_totals(args)

    def _run(self, args, path: Path) -> None:
        if self._stopped:                           # --max-requests
            return
        file_name = path.name
        latex = is_latex(path)
        paragraphs = read_any_paragraphs(path)
        targets = [i for i, p in enumerate(paragraphs) if in_range(p, self._line_range)]
        if not targets:
            log(f"{file_name}: no paragraphs to check.")
            return

        jobs = []                                   # (paragraph, context, cache key, requests, previous entry)
        outcomes: dict[int, _Outcome] = {}
        for i in targets:
            context = [p.text for p in paragraphs[max(0, i - args.llm_context):i]]
            key = self._checker.cache_key(paragraphs[i].text, context, latex)
            entry = self._cache.get(key) if self._cache else None
            if args.grammar_repeat > 1:
                needed = args.grammar_repeat
            else:
                needed = max(0, args.grammar_runs - (entry.runs if entry else 0))
            if needed == 0:
                outcomes[i] = _Outcome([entry.findings], cached=True, total_runs=entry.runs)
                if not args.dry_run:
                    self._show_cached(f"{file_name}[{paragraphs[i].line}]", f" ({entry.runs} runs)")
            else:
                jobs.append((i, context, key, needed, entry))

        requests = sum(job[3] for job in jobs)
        if args.dry_run:
            log(f"{file_name}: {len(targets)} paragraphs, {len(targets) - len(jobs)} in cache, "
                f"{requests} requests to send.")
            self._totals.update(paragraphs=len(targets), cached=len(targets) - len(jobs))
            return

        for n, (paragraph, _, _, needed, _) in enumerate(jobs):  # --max-requests: only whole paragraphs, in order
            if not self._allow_requests(needed):
                targets = [i for i in targets if i < paragraph]
                jobs = jobs[:n]
                requests = sum(kept_needed for _, _, _, kept_needed, _ in jobs)
                break

        if jobs:
            self._show_system_prompt(latex, self._checker.system_prompt(latex))
        self._send(args, file_name, paragraphs, jobs, outcomes, requests, latex)
        self._print(file_name, paragraphs, targets, outcomes, args.grammar_repeat)

    def _send(self, args, file_name: str, paragraphs: list[Paragraph], jobs: list, outcomes: dict,
              total: int, latex: bool) -> None:

        def task(i: int, context: list[str], key: str, needed: int, entry, progress) -> _Outcome:
            runs = []
            for run in range(1, needed + 1):
                where = f"[{paragraphs[i].line}]" + (f" run {run}/{needed}" if needed > 1 else "")
                runs.append(self._checker.check(paragraphs[i].text, context, latex, file_name + where))
                progress(where)
            if args.grammar_repeat > 1:                 # consistency test: runs are compared, not accumulated
                return _Outcome(runs)
            previous, previous_runs = (entry.findings, entry.runs) if entry else ([], 0)
            findings = accumulate(previous, runs, self._checker.corrections)
            total_runs = previous_runs + needed
            if self._cache:
                self._cache.put(key, findings, args.llm_model, total_runs)
            return _Outcome([findings], total_runs=total_runs)

        def job(i, *rest):
            return i, f"{file_name}[{paragraphs[i].line}]", lambda progress: task(i, *rest, progress)

        for i, result in self._execute(file_name, [job(*j) for j in jobs], total).items():
            outcomes[i] = _Outcome(failure=self._failure(result)) if isinstance(result, Exception) else result

    def _print(self, file_name: str, paragraphs: list[Paragraph], targets: list[int], outcomes: dict,
               repeat: int) -> None:
        colour = self._out.isatty()
        counts: Counter = Counter()

        for i in targets:
            paragraph, outcome = paragraphs[i], outcomes[i]
            if outcome.failure:
                error(f"{file_name}[{paragraph.line}]: {outcome.failure}")
                counts["failed"] += 1
                continue
            counts["cached"] += outcome.cached
            confirmed_runs = [[f for f in run if f.confirmed] for run in outcome.runs]
            variants = Counter(tuple(sorted(f.key() for f in run)) for run in confirmed_runs)

            if len(variants) == 1:
                for finding in _sorted(paragraph.text, outcome.runs[0]):
                    if not finding.confirmed:
                        counts["unconfirmed"] += 1
                        if not self._show_unconfirmed:
                            continue
                    label = f"[{finding.hits}/{outcome.total_runs}] " if outcome.total_runs > 1 else ""
                    label += "" if finding.confirmed else "[unconfirmed] "
                    print(self._format(file_name, paragraph, finding, colour, label), file=self._out)
                    self._write_report(file_name, paragraph, finding, outcome.cached, hits=finding.hits,
                                       runs=outcome.total_runs)
                    if finding.confirmed:
                        counts[self._levels[finding.rule_id]] += 1
            else:
                counts["inconsistent"] += 1
                warning(f"{file_name}[{paragraph.line}]: inconsistent results over {repeat} runs "
                        f"({len(variants)} variants)")
                shown = set()
                for run in confirmed_runs:
                    variant = tuple(sorted(f.key() for f in run))
                    if variant in shown:
                        continue
                    shown.add(variant)
                    label = f"[variant {len(shown)}: {variants[variant]}/{repeat}] "
                    if not run:
                        print(f"{file_name}[{paragraph.line}] {label}no findings\n", file=self._out)
                    for finding in _sorted(paragraph.text, run):
                        print(self._format(file_name, paragraph, finding, colour, label), file=self._out)
                        self._write_report(file_name, paragraph, finding, False, variant=len(shown),
                                           count=variants[variant])

        counts["paragraphs"] = len(targets)
        self._totals.update(counts)
        log(f"{file_name}: {_summary(counts)}")

    def _format(self, file_name: str, paragraph: Paragraph, finding: Finding, colour: bool, prefix: str = "") -> str:
        """The whole sentence containing the excerpt, with the excerpt in purple (in {braces} without colours), then
        one line for each alternative correction: the same sentence with that correction applied, in purple. If the
        excerpt isn't in the paragraph, the excerpt and the corrections alone, the excerpt marked with (?)."""
        level = self._levels[finding.rule_id]
        level_text = f"{level:<7}"
        if colour:
            level_text = _LEVEL_COLOURS[level](level_text)
        sentences = _sentences(paragraph.text, finding)
        if sentences:
            (original, start, end), corrected = sentences
            before = _mark(original, start, end, red2 if colour else None)
            afters = [_mark(text, c_start, c_end, magenta2 if colour else None) for text, c_start, c_end in corrected]
        else:
            before, afters = f"«{finding.excerpt}» (?)", [f"«{c}»" for c in finding.corrections]
        lines = [f"{file_name}[{_finding_line(paragraph, finding)}] {prefix}{finding.rule_id} {level_text} {before}"]
        lines += [f"    {n} → {after}" for n, after in enumerate(afters, start=1)]
        explanation = orange(finding.explanation) if colour else finding.explanation
        lines += [f"    {explanation}", ""]                         # blank line between findings
        return "\n".join(lines)

    def _write_report(self, file_name: str, paragraph: Paragraph, finding: Finding, cached: bool, **extra) -> None:
        if self._report:
            sentences = _sentences(paragraph.text, finding)
            sentence, corrected = (sentences[0][0], [c[0] for c in sentences[1]]) if sentences else (None, None)
            record = {"file": file_name, "line": _finding_line(paragraph, finding), "rule_id": finding.rule_id,
                      "level": self._levels[finding.rule_id], "sentence": sentence,
                      "corrected_sentences": corrected, "excerpt": finding.excerpt,
                      "corrections": list(finding.corrections), "explanation": finding.explanation,
                      "excerpt_found": finding.excerpt_found, "confirmed": finding.confirmed, "cached": cached,
                      **extra}
            print(json.dumps(record, ensure_ascii=False), file=self._report)

    def _log_totals(self, args) -> None:
        if args.dry_run:
            log(f"Total: {self._totals['paragraphs']} paragraphs, {self._totals['cached']} in cache.")
            return
        log(f"Total: {_summary(self._totals)}")
        self._log_usage(self._checker.usage if self._checker else None)


def _finding_line(paragraph: Paragraph, finding: Finding) -> int:
    """The line of the file where the excerpt starts (the first line of the paragraph if the excerpt isn't found)."""
    located = _locate(paragraph.text, finding.excerpt)
    return paragraph.line + paragraph.text[:located[0]].count("\n") if located else paragraph.line


def _sentences(paragraph: str, finding: Finding) \
        -> tuple[tuple[str, int, int], list[tuple[str, int, int]]] | None:
    """The sentence containing the excerpt and, for each alternative correction, the same sentence with that
    correction applied, each with the start and end of the changed part; None if the excerpt isn't in the paragraph."""
    located = _locate(paragraph, finding.excerpt)
    if not located:
        return None
    first, last = _sentence_bounds(paragraph, *located)
    sentence = paragraph[first:last].replace("\n", " ")       # LaTeX: line breaks are not significant
    start, end = located[0] - first, located[1] - first
    corrected = [(sentence[:start] + c + sentence[end:], start, start + len(c)) for c in finding.corrections]
    return (sentence, start, end), corrected


def _mark(text: str, start: int, end: int, colour: Callable[[str, int, int], str] | None) -> str:
    """*text* with [start, end) coloured by *colour*, or in {braces} without colours."""
    return colour(text, start, end) if colour else f"{text[:start]}{{{text[start:end]}}}{text[end:]}"


def _locate(paragraph: str, excerpt: str) -> tuple[int, int] | None:
    """Position of the first occurrence of *excerpt* in *paragraph*, ignoring the difference between straight and
    curly quotes and apostrophes; None if it doesn't occur."""
    if not excerpt:
        return None
    index = paragraph.find(excerpt)
    if index < 0:
        index = _normalise_quotes(paragraph).find(_normalise_quotes(excerpt))   # same length: offsets stay valid
    return (index, index + len(excerpt)) if index >= 0 else None


def _normalise_quotes(text: str) -> str:
    return text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')


def _sentence_bounds(paragraph: str, start: int, end: int) -> tuple[int, int]:
    """The span of the sentences of *paragraph* that contain the range [start, end), without leading spaces."""
    first, last, sentence_start = 0, len(paragraph), 0
    for m in _SENTENCE_END.finditer(paragraph):
        if m.end() <= start:
            sentence_start = m.end()
        if m.end() >= end:
            last = m.end()
            break
    first = sentence_start
    while first < start and paragraph[first].isspace():
        first += 1
    return first, last


def _sorted(paragraph: str, findings: list[Finding]) -> list[Finding]:
    """Findings in the order of their position in the paragraph (those not found go last)."""
    def position(f: Finding) -> int:
        index = paragraph.find(f.excerpt) if f.excerpt else -1
        return index if index >= 0 else sys.maxsize
    return sorted(findings, key=lambda f: (position(f), f.rule_id, f.excerpt))


def _summary(counts: Counter) -> str:
    text = (f"{counts['error']} error, {counts['warning']} warning, {counts['note']} note — "
            f"{counts['paragraphs']} paragraphs ({counts['cached']} from cache)")
    if counts["failed"]:
        text += f", {counts['failed']} failed"
    if counts["inconsistent"]:
        text += f", {counts['inconsistent']} inconsistent"
    if counts["unconfirmed"]:
        text += f", {counts['unconfirmed']} unconfirmed"
    return text

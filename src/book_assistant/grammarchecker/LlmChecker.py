#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
LlmChecker.py — Checks a single paragraph against the active rules with the Claude API, with a local cache.

Every paragraph is an independent request: the rules (identical in every request, so that the API caches them)
are in the system prompt, the paragraph and its context in the user message. The model answers with JSON that
follows a schema, whose rule ids are restricted to the active ones.
"""

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable

from book_assistant.Commons import debug, warning
from book_assistant.grammarchecker.Rules import RuleSet, serialise_rules
from book_assistant.llm.Cache import JsonCache, hash_key
from book_assistant.llm.Client import ExchangeCallback, LlmClient, Usage, response_text

# Change this whenever the instructions, the schema or the validation change: it invalidates the local cache.
PROMPT_VERSION = "5"

DEFAULT_CORRECTIONS = 5
MAX_TOKENS = 16000

LANGUAGE_NAMES = {
    "ca": "Catalan", "de": "German", "en": "English", "es": "Spanish", "fr": "French", "ga": "Irish",
    "it": "Italian", "la": "Latin", "nl": "Dutch", "pt": "Portuguese", "sv": "Swedish", "tr": "Turkish",
}

_INSTRUCTIONS = """\
You are a proofreader. You check one paragraph of a book manuscript against a closed list of rules, and nothing else.

Procedure:
1. Split the TARGET paragraph into sentences.
2. For every sentence, consider every rule of the list, one by one, in the order given.
3. Report every violation, and every possible violation, of a rule of the list: the author reviews each finding, \
so a false positive is much better than a missed violation. Report it even if the construction is common, \
accepted in everyday usage or found in good writers: the level of the rule already tells the author how serious it \
is. But do not report anything that is not covered by a rule: no style advice, no rephrasing, no spelling, no other \
kinds of errors.
4. Respect the "exceptions" and the "false_positives" of each rule: they describe cases that must not be reported. \
When a rule has a "lexicon", apply it only to the listed words and expressions, in any inflected form.
5. Apply each rule only to the constructions it describes. Never extend a rule by analogy to other constructions \
(for instance, a rule about the gerund does not apply to the participle): a construction that no rule describes is \
not reported.
6. Rules with scope "paragraph" may need the CONTEXT paragraphs, for instance to find what a pronoun refers to, or \
which narrative tense is in use. Rules with scope "sentence" look at the sentence alone.
7. The CONTEXT paragraphs are for reference only: never report findings in them.
8. Passages in a language other than {language} are not checked.

For each finding, in this order:
- rule_id: the id of the violated rule.
- excerpt: the shortest span of the TARGET paragraph that contains the violation, copied exactly, character by \
character, and long enough to be unique in the paragraph.
- explanation: one short sentence, in {language}, that explains the violation.
- violation_confirmed: a consistency check between the finding and your own analysis, not a threshold of \
certainty. false only if the explanation you have just written concludes that the text does not violate the rule, \
or that one of its exceptions or false positives applies; true in every other case, doubtful cases included.
- corrections: up to {corrections} alternative texts that could replace the excerpt, the best first. They must \
differ from each other in a meaningful way (a different construction or different words, not just punctuation); if \
fewer than {corrections} genuinely different alternatives exist, give fewer rather than padding the list. Each \
alternative fixes the violation and nothing else, and it MUST PRESERVE THE MEANING of the original exactly: the same \
participants with the same roles (who does what, to whom), the same events, the same time relations, the same \
nuances and the same register. Never change who performs an action, never merge or split participants, never add or \
remove information. Change as few words as possible; when the fix needs a different construction, prefer turning an \
implicit clause into an explicit one (a participle or a gerund into a clause with a conjunction and a finite verb) \
and leave the rest of the sentence as it was. Before answering, check that each corrected sentence says exactly what \
the original said; if no correction can preserve the meaning, give the closest one and say so in the explanation.

If the same violation occurs more than once, report each occurrence. If there are no violations, return an empty \
list of findings.

The rules follow, in YAML.
"""


_LATEX_NOTE = """\
The paragraphs are LaTeX source: a paragraph is a group of consecutive non-empty lines, and the line breaks inside it \
are not significant. Check only the prose: ignore commands, environments, mathematics, comments (from % to the end \
of the line) and the arguments of commands that are not prose. The arguments that are prose (such as those of \
\\emph, \\textit or \\footnote) are part of the text and must be checked. Copy the excerpt and the corrections \
from the source exactly as they are written, markup included.
"""

_NOTES_HEADING = "NOTES FROM THE AUTHOR (they explain the author's conventions, such as their own LaTeX commands):"


@dataclass(frozen=True)
class Finding:
    rule_id: str
    excerpt: str
    corrections: tuple[str, ...]                # alternatives, the best first
    explanation: str
    excerpt_found: bool = True
    confirmed: bool = True                      # False when the model's own analysis found no violation
    hits: int = 1                               # in how many of the accumulated runs the finding was reported

    def key(self) -> tuple[str, str]:
        """What must be identical for two findings to be the same: the rule and the text it applies to (the
        alternative corrections and the explanation may vary in wording)."""
        return self.rule_id, self.excerpt

    def cleaned(self, max_corrections: int | None = None) -> "Finding | None":
        """This finding without duplicated corrections and without those that don't change the excerpt, at most
        *max_corrections* of them; None if none is left (the model reported text that it found correct)."""
        def normalised(text: str) -> str:              # quotes, apostrophes and spaces don't count
            return " ".join(_normalise(text).split())

        excerpt = normalised(self.excerpt)
        corrections, seen = [], set()
        for c in self.corrections:
            normalised_c = normalised(c)
            if normalised_c != excerpt and normalised_c not in seen:
                seen.add(normalised_c)
                corrections.append(c)
        corrections = corrections[:max_corrections]
        return Finding(self.rule_id, self.excerpt, tuple(corrections), self.explanation, self.excerpt_found,
                       self.confirmed, self.hits) if corrections else None


def accumulate(previous: list[Finding], runs: list[list[Finding]], max_corrections: int) -> list[Finding]:
    """Merge the findings of new runs into those accumulated so far.

    Findings are the same when they have the same rule and excerpt: their hits are summed (once per run), their
    corrections merged (the earlier first, without duplicates, at most *max_corrections*), and the finding is
    confirmed if any run confirmed it, since a false positive is better than a missed violation.
    """
    merged: dict[tuple[str, str], Finding] = {f.key(): f for f in previous}
    for run in runs:
        seen_in_run = set()
        for f in run:
            key = f.key()
            old = merged.get(key)
            if old is None:
                merged[key] = Finding(f.rule_id, f.excerpt, f.corrections, f.explanation, f.excerpt_found,
                                      f.confirmed, 1)
            else:
                hits = old.hits + (key not in seen_in_run)
                combined = Finding(old.rule_id, old.excerpt, old.corrections + f.corrections, old.explanation,
                                   old.excerpt_found or f.excerpt_found, old.confirmed or f.confirmed, hits)
                merged[key] = combined.cleaned(max_corrections) or old
            seen_in_run.add(key)
    return list(merged.values())


class LlmChecker:

    def __init__(self, rule_set: RuleSet, model: str, effort: str | None, client_factory: Callable[[], Any] | None,
                 corrections: int = DEFAULT_CORRECTIONS, notes: list[str] | None = None,
                 on_exchange: ExchangeCallback | None = None, timeout: float | None = None,
                 summarised_thinking: bool = False):
        """
        :param rule_set:        the active rules
        :param model:           the model id
        :param effort:          the effort level, or None for the model default
        :param client_factory:  creates the API client; None in dry-run mode
        :param corrections:     the maximum number of alternative corrections for each finding
        :param notes:           texts appended to the system prompt, after the rules (from --prompt-file)
        :param on_exchange:     called after each request with a label, the user message, the response, the system
                                prompt and whether the paragraph is LaTeX
        :param timeout:         the maximum seconds of waiting for the answer, or None for the SDK's default
        :param summarised_thinking: ask for a summary of the model's reasoning (for --verbose and --verbose-thinking)
        """
        self._notes = "".join(f"\n{_NOTES_HEADING}\n\n{n.strip()}\n" for n in notes or [] if n.strip())
        self._corrections = corrections
        self.corrections = corrections
        self._rule_ids = {r.id.lower(): r.id for r in rule_set.rules}
        self._llm = LlmClient(model, effort, client_factory, on_exchange, timeout, summarised_thinking)

        language = LANGUAGE_NAMES.get(rule_set.language, rule_set.language)
        self._instructions = _INSTRUCTIONS.format(language=language, corrections=corrections)
        self._rules_text = serialise_rules(rule_set)
        self._schema = {
            "type": "object",
            "properties": {
                "findings": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            # The order matters: the model reasons in the explanation, then confirms the violation,
                            # then writes the corrections.
                            "rule_id":             {"type": "string", "enum": rule_set.ids()},
                            "excerpt":             {"type": "string"},
                            "explanation":         {"type": "string"},
                            "violation_confirmed": {"type": "boolean"},
                            "corrections":         {"type": "array", "items": {"type": "string"}},
                        },
                        "required": ["rule_id", "excerpt", "explanation", "violation_confirmed", "corrections"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["findings"],
            "additionalProperties": False,
        }

    def _system_blocks(self, latex: bool) -> tuple[str, str]:
        """The two blocks of the system prompt: the instructions, and the rules with the author's notes (the latter
        is marked for prompt caching). For plain text without notes they are the same as in the first versions, so
        that existing cache entries stay valid."""
        instructions = self._instructions
        if latex:
            instructions = instructions.replace("The rules follow, in YAML.",
                                                _LATEX_NOTE + "\nThe rules follow, in YAML.")
        return instructions, self._rules_text + self._notes

    def system_prompt(self, latex: bool = False) -> str:
        instructions, rules = self._system_blocks(latex)
        return instructions + "\n" + rules

    def user_message(self, paragraph: str, context: list[str]) -> str:
        parts = []
        if context:
            parts.append("CONTEXT (previous paragraphs, for reference only):\n<context>\n"
                         + "\n\n".join(context) + "\n</context>\n")
        parts.append("TARGET paragraph to check:\n<target>\n" + paragraph + "\n</target>")
        return "\n".join(parts)

    @property
    def usage(self) -> Usage:
        return self._llm.usage

    def cache_key(self, paragraph: str, context: list[str], latex: bool = False) -> str:
        """A hash of everything that can change the answer."""
        return hash_key({
            "version":  PROMPT_VERSION,
            "model":    self._llm.model,
            "effort":   self._llm.effort,
            "system":   self.system_prompt(latex),
            "schema":   self._schema,
            "user":     self.user_message(paragraph, context),
        })

    def check(self, paragraph: str, context: list[str], latex: bool = False, label: str = "") -> list[Finding]:
        """Send one request and return the validated findings.

        :param paragraph:   the paragraph to check
        :param context:     the previous paragraphs, for reference
        :param latex:       whether the text is LaTeX source
        :param label:       passed to on_exchange, to identify the request
        :return:            the findings
        :raises RuntimeError: if the answer is missing or malformed
        """
        response = self._llm.send(list(self._system_blocks(latex)), self.user_message(paragraph, context), MAX_TOKENS,
                                  {"format": {"type": "json_schema", "schema": self._schema}}, label=label, latex=latex)
        if response.stop_reason not in ("end_turn", "stop_sequence"):
            raise RuntimeError(f"Unexpected stop reason: {response.stop_reason}")
        text = response_text(response)
        try:
            raw = json.loads(text)["findings"]
        except (ValueError, KeyError, TypeError) as e:
            raise RuntimeError(f"Malformed answer ({e}): {text[:200]}")
        return self.validate(paragraph, raw)

    def validate(self, paragraph: str, raw: list[dict[str, Any]]) -> list[Finding]:
        """Turn the raw findings into Finding objects, dropping those with an unknown rule id.

        Rule ids are matched ignoring case, because the API doesn't guarantee the case of enum values.
        """
        findings = []
        for item in raw:
            rule_id = self._rule_ids.get(str(item.get("rule_id", "")).lower())
            if rule_id is None:
                warning(f"Dropped a finding with an unknown rule id: {item.get('rule_id')}")
                continue
            excerpt = str(item.get("excerpt", ""))
            corrections = item.get("corrections") or []
            if isinstance(corrections, str):
                corrections = [corrections]
            finding = Finding(rule_id, excerpt, tuple(str(c) for c in corrections), str(item.get("explanation", "")),
                              _contains(paragraph, excerpt), item.get("violation_confirmed") is not False)
            cleaned = finding.cleaned(self._corrections)
            if cleaned is None:
                debug(f"Dropped a finding whose corrections don't change the text: {finding}")
                continue
            findings.append(cleaned)
        return findings


def _normalise(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def _contains(paragraph: str, excerpt: str) -> bool:
    return bool(excerpt) and (excerpt in paragraph or _normalise(excerpt) in _normalise(paragraph))


@dataclass
class CacheEntry:
    findings: list[Finding]
    runs: int                                   # how many runs have been accumulated


class ResultCache:
    """Findings stored as JSON files, one per paragraph, named after the cache key, with the number of runs that
    have been accumulated (entries written before accumulation existed count as one run)."""

    def __init__(self, folder: Path):
        self._cache = JsonCache(folder)

    def get(self, key: str) -> CacheEntry | None:
        data = self._cache.get(key)
        if data is None:
            return None
        try:
            findings = [Finding(**{**item, "corrections": tuple(item["corrections"])}).cleaned()
                        for item in data["findings"]]
            return CacheEntry([x for x in findings if x is not None], int(data.get("runs", 1)))
        except (ValueError, KeyError, TypeError) as e:
            warning(f"Ignoring a corrupted cache entry ({e}): {self._cache.path(key)}")
            return None

    def put(self, key: str, findings: list[Finding], model: str, runs: int = 1) -> None:
        self._cache.put(key, {"runs": runs, "findings": [asdict(x) for x in findings]}, model)

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
Rules.py — Loading, selection and serialisation of the grammar rules used by grammarcheck.

A rules file is a YAML document with a 'language' (ISO 639-1 code), an optional 'levels' section and a 'rules'
list. Schema keys and the values interpreted by the code (level, scope) are in English; ids, areas and contents
are in the language of the file.
"""

import fnmatch
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from book_assistant.Commons import log, read_dict, warning

# Ordered from the most to the least severe.
LEVELS = ("error", "warning", "note")
SCOPES = ("sentence", "paragraph")

# The fields sent to the model, in this order. 'enabled', 'area' and 'source' are only for the author and the code.
_PROMPT_FIELDS = ("id", "level", "scope", "title", "rule", "lexicon", "exceptions", "examples")

_REQUIRED_FIELDS = ("id", "level", "scope", "title", "rule")

_ON_VALUES  = {"on", "true", "yes", "1"}
_OFF_VALUES = {"off", "false", "no", "0"}


@dataclass
class Rule:
    """A single rule, as read from a rules file."""
    id: str
    level: str
    scope: str
    enabled: bool
    data: dict[str, Any] = field(repr=False)

    def prompt_dict(self) -> dict[str, Any]:
        """Return the fields of the rule that are sent to the model, in a fixed order."""
        return {k: self.data[k] for k in _PROMPT_FIELDS if k in self.data}


@dataclass
class RuleSet:
    """The rules loaded from one or more files, all in the same language."""
    language: str
    rules: list[Rule]

    def ids(self) -> list[str]:
        return [r.id for r in self.rules]


def load_rules(paths: Iterable[str | Path]) -> RuleSet:
    """Load and validate the rules files, in the given order.

    A rule whose id was already defined in a previous file replaces the previous one, in the same position; within
    the same file, a duplicated id is an error.

    :param paths:   the rules files
    :return:        the rules of all the files, in file order
    :raises ValueError: if a file is malformed, ids are duplicated in a file or the files declare different languages
    """
    import yaml                                     # imported here, so that other commands work without PyYAML

    language = None
    rules: list[Rule] = []
    origin: dict[str, Path] = {}                    # rule id -> the file that defined it

    for path in paths:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Rules file not found: {path}")
        with open(path, encoding="utf-8") as f:
            doc = yaml.safe_load(f)
        if not isinstance(doc, dict) or not isinstance(doc.get("rules"), list):
            raise ValueError(f"{path}: a 'rules' list is required")
        file_language = doc.get("language")
        if not isinstance(file_language, str) or not file_language:
            raise ValueError(f"{path}: a 'language' (ISO 639-1 code) is required")
        if language is not None and file_language != language:
            raise ValueError(f"{path}: language '{file_language}' differs from '{language}' of the previous files")
        language = file_language

        for index, data in enumerate(doc["rules"]):
            rule = _validate(path, index, data)
            if origin.get(rule.id) == path:
                raise ValueError(f"{path}: duplicated rule id: {rule.id}")
            if rule.id in origin:
                log(f"{path.name}: {rule.id} replaces the rule in {origin[rule.id].name}")
                rules[next(i for i, r in enumerate(rules) if r.id == rule.id)] = rule
            else:
                rules.append(rule)
            origin[rule.id] = path

    if language is None:
        raise ValueError("No rules file given")
    return RuleSet(language, rules)


def _validate(path: Path, index: int, data: Any) -> Rule:
    if not isinstance(data, dict):
        raise ValueError(f"{path}: rule #{index + 1} is not a mapping")
    for key in _REQUIRED_FIELDS:
        if not data.get(key):
            raise ValueError(f"{path}: rule #{index + 1} ({data.get('id', '?')}) has no '{key}'")
    rule_id = str(data["id"])
    if data["level"] not in LEVELS:
        raise ValueError(f"{path}: {rule_id}: level must be one of {', '.join(LEVELS)}, got: {data['level']}")
    if data["scope"] not in SCOPES:
        raise ValueError(f"{path}: {rule_id}: scope must be one of {', '.join(SCOPES)}, got: {data['scope']}")
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError(f"{path}: {rule_id}: enabled must be true or false, got: {enabled}")
    return Rule(rule_id, data["level"], data["scope"], enabled, data)


def read_settings(paths: Iterable[str | Path]) -> list[tuple[str, bool]]:
    """Read rule settings files: one 'pattern: on|off' per line, '#' for comments.

    :param paths:   the settings files, applied in the given order
    :return:        (pattern, enabled) pairs, in file order
    """
    result = []
    for path in paths:
        for pattern, value in read_dict(str(path)).items():
            result.append((pattern, parse_switch(value, f"{path}: {pattern}")))
    return result


def parse_switch(value: str, where: str) -> bool:
    value = value.strip().lower()
    if value in _ON_VALUES:
        return True
    if value in _OFF_VALUES:
        return False
    raise ValueError(f"{where}: expected on or off, got: {value}")


def select_rules(rule_set: RuleSet, switches: Iterable[tuple[str, bool]], min_level: str) -> RuleSet:
    """Return the active rules.

    The 'enabled' field of each rule is the default; then *switches* are applied in order, so later ones win.
    Finally, rules less severe than *min_level* are dropped.

    :param rule_set:    all the rules
    :param switches:    (pattern, enabled) pairs; a pattern is an id or a shell-style wildcard (e.g. CONG-*)
    :param min_level:   the least severe level to keep
    :return:            the active rules, in file order
    """
    enabled = {r.id: r.enabled for r in rule_set.rules}

    for pattern, value in switches:
        matched = [rule_id for rule_id in enabled if fnmatch.fnmatchcase(rule_id, pattern)]
        if not matched:
            warning(f"No rule matches: {pattern}")
        for rule_id in matched:
            enabled[rule_id] = value

    max_rank = LEVELS.index(min_level)
    active = [r for r in rule_set.rules if enabled[r.id] and LEVELS.index(r.level) <= max_rank]
    return RuleSet(rule_set.language, active)


def serialise_rules(rule_set: RuleSet) -> str:
    """Serialise the rules for the prompt.

    The output must be byte-for-byte identical for the same rules: it is the prefix cached by the API and part of
    the key of the local cache.
    """
    import yaml

    return yaml.safe_dump([r.prompt_dict() for r in rule_set.rules],
                          allow_unicode=True, sort_keys=False, width=1000, default_flow_style=False)

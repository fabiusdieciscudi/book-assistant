# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for grammarcheck. The API is replaced by a fake client: no network, no API key."""

import argparse
import json
import sys
from types import SimpleNamespace

import pytest

from book_assistant.grammarchecker.GrammarCheckerCommand import (GrammarCheckerCommand, EMBEDDED_RULES, _locate,
                                                                 _sentence_bounds)
from book_assistant.llm.Paragraphs import (Paragraph, parse_range as _parse_range, read_paragraphs as _read_paragraphs,
                                           read_tex_paragraphs as _read_tex_paragraphs)
from book_assistant.Commons import MAGENTA, RESET
from book_assistant.grammarchecker.LlmChecker import Finding, ResultCache, accumulate
from book_assistant.grammarchecker.Rules import load_rules, read_settings, select_rules, serialise_rules

RULES = EMBEDDED_RULES

CHAPTER = """Capitolo 1
Maria entrò. Voglio che vieni subito, disse.
@english This is English. @italian Credo che ha ragione.
@latin Alea iacta est.
@

Ultimo paragrafo senza errori.
"""


class FakeClient:
    """Answers with the findings returned by *answer(target_paragraph)*, recording the requests."""

    def __init__(self, answer):
        self.answer = answer
        self.requests = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        user = kwargs["messages"][0]["content"]
        target = user.split("<target>\n", 1)[1].split("\n</target>", 1)[0]
        text = json.dumps({"findings": self.answer(target)}, ensure_ascii=False)
        usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                                cache_read_input_tokens=100)
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)], usage=usage)


def standard_answer(target):
    findings = []
    if "vieni" in target:
        findings.append({"rule_id": "CONG-03", "excerpt": "Voglio che vieni",
                         "corrections": ["Voglio che venga", "Voglio che venga", "Voglio che tu venga"],
                         "explanation": "«volere» regge il congiuntivo."})
    if "ha ragione" in target:
        findings.append({"rule_id": "cong-04", "excerpt": "Credo che ha ragione",       # case must be ignored
                         "corrections": ["Credo che abbia ragione"], "explanation": "Opinione: congiuntivo."})
        findings.append({"rule_id": "XYZ-99", "excerpt": "Credo", "corrections": ["x"], "explanation": "unknown"})
    return findings


def make_args(path, *options, rules=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--output", default=None)
    command = GrammarCheckerCommand()
    command.process_args(parser)
    return command, parser.parse_args([str(path), *(["--rules", str(rules)] if rules else []), *options])


@pytest.fixture
def chapter(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "cap01.txt"
    path.write_text(CHAPTER, encoding="utf-8")
    return path


def run(command, args, client):
    command.client_factory = lambda: client
    command.run(args)


# --------------------------------------------------------------------------------------------------------- rules

def test_embedded_rules_are_the_default(chapter, tmp_path, capsys):
    assert EMBEDDED_RULES.is_file()
    command, args = make_args(chapter, "--dry-run", rules=None)
    command.run(args)
    err = capsys.readouterr().err
    rules = load_rules([EMBEDDED_RULES])
    enabled = sum(r.enabled for r in rules.rules)
    assert "Using the built-in rules" in err and f"{enabled} active of {len(rules.rules)}" in err

    custom = tmp_path / "mine.yaml"
    custom.write_text("language: it\nrules:\n  - {id: X-1, level: note, scope: sentence, title: t, rule: r}\n",
                      encoding="utf-8")
    command, args = make_args(chapter, "--dry-run", rules=custom)               # cumulative
    command.run(args)
    err = capsys.readouterr().err
    assert "Using the built-in rules" in err and f"{enabled + 1} active of {len(rules.rules) + 1}" in err

    command, args = make_args(chapter, "--dry-run", "--no-builtin-rules", rules=custom)
    command.run(args)
    err = capsys.readouterr().err
    assert "built-in" not in err and "1 active of 1" in err

    command, args = make_args(chapter, "--dry-run", "--no-builtin-rules")
    command.run(args)
    assert "--no-builtin-rules requires" in capsys.readouterr().err


def test_rules_file_loads():
    rules = load_rules([RULES])
    assert rules.language == "it"
    assert len(rules.rules) >= 22
    assert "PRON-03" in [r.id for r in rules.rules if not r.enabled]
    for rule in rules.rules:                                   # every rule has at least one incorrect example
        for example in rule.data["examples"]["incorrect"]:
            assert set(example) == {"text", "correction"}, rule.id


def test_serialisation_is_stable_and_omits_author_fields():
    rules = load_rules([RULES])
    text = serialise_rules(rules)
    assert text == serialise_rules(load_rules([RULES]))
    assert "source:" not in text and "area:" not in text and "enabled:" not in text
    assert text.index("CONG-01") < text.index("LESS-01")


def test_selection_order_wildcards_and_level(tmp_path):
    settings = tmp_path / "book.rules"
    settings.write_text("PRON-03: on\nCONG-*: off   # comment\nCONG-02: on\n", encoding="utf-8")
    rules = load_rules([RULES])
    active = select_rules(rules, read_settings([settings]) + [("CONG-02", False), ("LESS-01", False)], "note")
    ids = active.ids()
    assert "PRON-03" in ids
    assert not any(i.startswith("CONG-") for i in ids)
    assert "LESS-01" not in ids
    errors_only = select_rules(rules, [], "error")
    assert {r.level for r in errors_only.rules} == {"error"}


def test_malformed_rules_are_rejected(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("language: it\nrules:\n  - {id: X-1, level: fatal, scope: sentence, title: t, rule: r}\n",
                   encoding="utf-8")
    with pytest.raises(ValueError, match="level must be"):
        load_rules([bad])
    with pytest.raises(ValueError, match="duplicated"):
        load_rules([RULES, RULES])


# ------------------------------------------------------------------------------------------------ text and range

def test_paragraphs_languages_and_title(chapter):
    paragraphs = _read_paragraphs(chapter)
    assert [p.line for p in paragraphs] == [2, 3, 4, 7]
    assert paragraphs[1].text == "This is English. Credo che ha ragione."
    assert paragraphs[1].languages == {"en", "it"}
    assert paragraphs[2].languages == {"la"}                    # Latin is not Italian
    assert paragraphs[3].languages == {"it"}                    # the bare @ on line 5 resets to Italian


@pytest.mark.parametrize("value, expected", [
    (None, (1, sys.maxsize)), ("12-30", (12, 30)), ("12-", (12, sys.maxsize)), ("-30", (1, 30)), ("7", (7, 7)),
])
def test_parse_range(value, expected):
    assert _parse_range(value) == expected


@pytest.mark.parametrize("value", ["-", "30-12", "1 2", "a-b"])
def test_parse_range_errors(value):
    with pytest.raises(ValueError):
        _parse_range(value)


# ------------------------------------------------------------------------------------------------------ end to end

def test_check_report_and_cache(chapter, tmp_path, capsys):
    report = tmp_path / "report.jsonl"
    command, args = make_args(chapter, "--report", str(report), "--llm-parallel", "2")
    client = FakeClient(standard_answer)
    run(command, args, client)

    out = capsys.readouterr().out
    assert ("cap01.txt[2] CONG-03 error   {Voglio che vieni} subito, disse.\n"
            "    1 → {Voglio che venga} subito, disse.\n"
            "    2 → {Voglio che tu venga} subito, disse.\n"                # the duplicate was dropped
            "    «volere» regge il congiuntivo.\n\n") in out
    assert ("cap01.txt[3] CONG-04 warning {Credo che ha ragione}.\n"
            "    1 → {Credo che abbia ragione}.\n") in out
    assert "XYZ-99" not in out
    assert len(client.requests) == 3                            # lines 2, 3, 7; Latin skipped

    records = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()]
    assert [(r["line"], r["rule_id"], r["level"], r["cached"]) for r in records] == \
           [(2, "CONG-03", "error", False), (3, "CONG-04", "warning", False)]
    assert records[0]["sentence"] == "Voglio che vieni subito, disse."
    assert records[0]["corrected_sentences"] == ["Voglio che venga subito, disse.", "Voglio che tu venga subito, disse."]
    assert records[0]["corrections"] == ["Voglio che venga", "Voglio che tu venga"]

    request = client.requests[0]
    assert request["system"][1]["cache_control"] == {"type": "ephemeral"}
    schema = request["output_config"]["format"]["schema"]
    assert "PRON-03" not in schema["properties"]["findings"]["items"]["properties"]["rule_id"]["enum"]
    assert "effort" not in request["output_config"]

    # Second run: everything from the cache, same output.
    command, args = make_args(chapter)
    client = FakeClient(standard_answer)
    run(command, args, client)
    assert client.requests == []
    assert capsys.readouterr().out == out


def test_context_is_sent_and_changes_the_cache_key(chapter, capsys):
    command, args = make_args(chapter, "--paragraphs", "3", "--context-paragraphs", "1")
    client = FakeClient(lambda target: [])
    run(command, args, client)
    user = client.requests[0]["messages"][0]["content"]
    assert "<context>\nMaria entrò." in user

    command, args = make_args(chapter, "--paragraphs", "3", "--context-paragraphs", "0")
    client = FakeClient(lambda target: [])
    run(command, args, client)
    assert len(client.requests) == 1                            # different context: not in the cache
    assert "<context>" not in client.requests[0]["messages"][0]["content"]


def test_repeat_reports_inconsistency(chapter, capsys):
    answers = iter([standard_answer, lambda t: []] * 10)
    command, args = make_args(chapter, "--paragraphs", "2", "--repeat", "3", "--llm-parallel", "1")
    client = FakeClient(lambda target: next(answers)(target))
    run(command, args, client)
    captured = capsys.readouterr()
    assert len(client.requests) == 3
    assert "inconsistent results over 3 runs (2 variants)" in captured.err
    assert "[variant 1: 2/3] CONG-03" in captured.out
    assert "[variant 2: 1/3] no findings" in captured.out
    for n in (1, 2, 3):                                         # progress, request by request
        assert f"cap01.txt: request {n}/3 — cap01.txt[2] run {n}/3" in captured.err


def test_dry_run_needs_no_key_and_sends_nothing(chapter, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    command, args = make_args(chapter, "--dry-run")
    command.client_factory = lambda: pytest.fail("no client in dry-run mode")
    command.run(args)
    assert "3 paragraphs, 0 in cache, 3 requests to send" in capsys.readouterr().err


def test_missing_key(chapter, monkeypatch, capsys):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    command, args = make_args(chapter)
    command.client_factory = lambda: pytest.fail("no client without a key")
    command.run(args)
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_failures_are_reported_and_not_cached(chapter, capsys):
    def broken(target):
        raise RuntimeError("network down")
    command, args = make_args(chapter, "--paragraphs", "2")
    run(command, args, FakeClient(broken))
    assert "network down" in capsys.readouterr().err

    command, args = make_args(chapter, "--paragraphs", "2")
    client = FakeClient(standard_answer)
    run(command, args, client)
    assert len(client.requests) == 1


# ------------------------------------------------------------------------------------------------ output details

def test_no_op_findings_are_dropped(chapter, tmp_path, capsys):
    def answer(target):
        return [{"rule_id": "PREP-06", "excerpt": "Maria entrò", "corrections": ["Maria entrò", "Maria  entrò"],
                 "explanation": "Nessuna violazione."}] if "Maria" in target else []
    command, args = make_args(chapter, "--paragraphs", "2")
    run(command, args, FakeClient(answer))
    assert "PREP-06" not in capsys.readouterr().out

    cache = ResultCache(tmp_path / "old-cache")                 # entries written before no-ops were dropped
    cache.put("ab" * 32, [Finding("PREP-06", "x", ("x",), "no-op"), Finding("CONG-03", "a", ("a", "b"), "ok")], "model")
    assert [(f.rule_id, f.corrections) for f in cache.get("ab" * 32).findings] == [("CONG-03", ("b",))]


@pytest.mark.parametrize("excerpt, sentence", [
    ("Maria", "Maria entrò."),
    ("disse lei", "«Vieni qui!» disse lei."),
    ("apre la finestra", "Poi apre la finestra…"),
    ("Addio", "«Addio.»"),
    ("entrò. «Vieni", "Maria entrò. «Vieni qui!» disse lei."),
])
def test_sentence_bounds(excerpt, sentence):
    text = "Maria entrò. «Vieni qui!» disse lei. Poi apre la finestra… «Ciao.» «Addio.»"
    first, last = _sentence_bounds(text, *_locate(text, excerpt))
    assert text[first:last] == sentence


def test_excerpt_in_purple_and_fallback():
    command = GrammarCheckerCommand()
    command._levels = {"CONG-03": "error"}
    paragraph = Paragraph(5, "Era tardi. Voglio che vieni subito. Poi uscì.", {"it"})
    line = command._format("c.txt", paragraph, Finding("CONG-03", "che vieni", ("che venga", "che tu venga"), "x"), True)
    assert (f"Voglio {MAGENTA}che vieni{RESET} subito.\n"
            f"    1 → Voglio {MAGENTA}che venga{RESET} subito.\n"
            f"    2 → Voglio {MAGENTA}che tu venga{RESET} subito.\n") in line
    assert "Era tardi" not in line and "Poi uscì" not in line

    line = command._format("c.txt", paragraph, Finding("CONG-03", "che sia", ("che è",), "x", False), False)
    assert "«che sia» (?)\n    1 → «che è»" in line


def test_instructions_forbid_analogy_and_require_same_meaning():
    from book_assistant.grammarchecker.LlmChecker import LlmChecker
    prompt = LlmChecker(load_rules([RULES]), "model", None, None).system_prompt()
    assert "Never extend a rule by analogy" in prompt
    assert "MUST PRESERVE THE MEANING" in prompt
    assert "id: SUB-09" in prompt


def test_corrections_limit_and_instructions(chapter, capsys):
    many = [f"Voglio che venga {n}" for n in range(1, 8)]
    command, args = make_args(chapter, "--paragraphs", "2", "--corrections", "3")
    client = FakeClient(lambda target: [{"rule_id": "CONG-03", "excerpt": "Voglio che vieni", "corrections": many,
                                         "explanation": "x"}])
    run(command, args, client)
    out = capsys.readouterr().out
    assert "    3 → " in out and "    4 → " not in out
    assert "up to 3 alternative texts" in client.requests[0]["system"][0]["text"]
    items = client.requests[0]["output_config"]["format"]["schema"]["properties"]["findings"]["items"]
    assert items["properties"]["corrections"] == {"type": "array", "items": {"type": "string"}}


def test_unconfirmed_findings_are_hidden_counted_and_shown_on_request(chapter, capsys):
    def answer(target):
        if "Maria" not in target:
            return []
        return [{"rule_id": "SUB-02", "excerpt": "Voglio che vieni", "explanation": "Non c'è violazione.",
                 "violation_confirmed": False, "corrections": ["Voglio che tu venga"]},
                {"rule_id": "CONG-03", "excerpt": "Voglio che vieni", "explanation": "Volontà.",
                 "violation_confirmed": True, "corrections": ["Voglio che venga"]}]
    command, args = make_args(chapter, "--paragraphs", "2")
    client = FakeClient(answer)
    run(command, args, client)
    captured = capsys.readouterr()
    assert "SUB-02" not in captured.out and "CONG-03" in captured.out
    assert "1 error, 0 warning, 0 note" in captured.err and "1 unconfirmed" in captured.err
    items = client.requests[0]["output_config"]["format"]["schema"]["properties"]["findings"]["items"]
    assert list(items["properties"]) == ["rule_id", "excerpt", "explanation", "violation_confirmed", "corrections"]

    command, args = make_args(chapter, "--paragraphs", "2", "--show-unconfirmed")    # from the cache: no request
    client = FakeClient(answer)
    run(command, args, client)
    out = capsys.readouterr().out
    assert client.requests == []
    assert "cap01.txt[2] [unconfirmed] SUB-02" in out and "cap01.txt[2] CONG-03" in out


def test_instructions_favour_false_positives():
    from book_assistant.grammarchecker.LlmChecker import LlmChecker
    prompt = LlmChecker(load_rules([RULES]), "model", None, None).system_prompt()
    assert "a false positive is much better than a missed violation" in prompt
    assert "doubtful cases included" in prompt
    assert "in doubt, prefer not to report" not in prompt and "clearly violates" not in prompt


# -------------------------------------------------------------------------------------------- accumulated runs

def test_accumulate_merges_hits_corrections_and_confirmation():
    a = Finding("CONG-03", "che vieni", ("che venga",), "x", confirmed=False)
    b = Finding("CONG-03", "che vieni", ("che tu venga", "che venga"), "y")
    c = Finding("SUB-02", "uscendo", ("mentre uscivo",), "z")
    merged = accumulate([a], [[b, b], [c]], max_corrections=5)
    first = next(f for f in merged if f.rule_id == "CONG-03")
    assert first.hits == 2                                      # once per run, even if repeated in the run
    assert first.corrections == ("che venga", "che tu venga") and first.confirmed and first.explanation == "x"
    assert next(f for f in merged if f.rule_id == "SUB-02").hits == 1


def test_runs_accumulate_in_the_cache_without_deleting_it(chapter, capsys):
    calls = iter(range(100))

    def answer(target):                         # CONG-03 found only in even calls: unstable on purpose
        if "vieni" not in target:
            return []
        return [] if next(calls) % 2 else [{"rule_id": "CONG-03", "excerpt": "Voglio che vieni",
                                            "explanation": "x", "corrections": ["Voglio che venga"]}]

    command, args = make_args(chapter, "--paragraphs", "2")
    client = FakeClient(answer)
    run(command, args, client)                                  # call 0: found; 1 run in the cache
    assert len(client.requests) == 1

    command, args = make_args(chapter, "--paragraphs", "2", "--runs", "3")
    client = FakeClient(answer)
    run(command, args, client)                                  # calls 1, 2: only the 2 missing runs
    captured = capsys.readouterr()
    assert len(client.requests) == 2
    assert "cap01.txt[2] [2/3] CONG-03" in captured.out

    for runs in ("3", "2"):                                     # enough runs in the cache: no request
        command, args = make_args(chapter, "--paragraphs", "2", "--runs", runs)
        client = FakeClient(answer)
        run(command, args, client)
        assert client.requests == [] and "cap01.txt[2] [2/3] CONG-03" in capsys.readouterr().out


def test_old_cache_entries_count_as_one_run(tmp_path):
    path = tmp_path / "ab" / ("ab" * 32 + ".json")
    path.parent.mkdir()
    path.write_text(json.dumps({"model": "m", "findings": [
        {"rule_id": "CONG-03", "excerpt": "a", "corrections": ["b"], "explanation": "x", "excerpt_found": True}]}),
        encoding="utf-8")
    entry = ResultCache(tmp_path).get("ab" * 32)
    assert entry.runs == 1 and entry.findings[0].hits == 1 and entry.findings[0].confirmed


def test_runs_and_repeat_are_exclusive(chapter):
    command, args = make_args(chapter, "--runs", "3", "--repeat", "2")
    with pytest.raises(ValueError, match="together"):
        command.run(args)


# ------------------------------------------------------------------------------------- rules, notes, LaTeX, output

def test_a_rule_with_the_same_id_replaces_the_built_in_one(tmp_path, capsys):
    custom = tmp_path / "mine.yaml"
    custom.write_text("language: it\nrules:\n  - {id: CONG-03, level: note, scope: sentence, title: mia, rule: r}\n"
                      "  - {id: X-1, level: note, scope: sentence, title: t, rule: r}\n", encoding="utf-8")
    builtin = load_rules([RULES])
    rules = load_rules([RULES, custom])
    assert len(rules.rules) == len(builtin.rules) + 1
    assert rules.ids().index("CONG-03") == builtin.ids().index("CONG-03")    # same position
    assert next(r for r in rules.rules if r.id == "CONG-03").data["title"] == "mia"
    assert "mine.yaml: CONG-03 replaces the rule in grammarcheck-it.yaml" in capsys.readouterr().err

    twice = tmp_path / "twice.yaml"
    twice.write_text("language: it\nrules:\n  - {id: X-1, level: note, scope: sentence, title: t, rule: r}\n"
                     "  - {id: X-1, level: note, scope: sentence, title: t, rule: r}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicated"):
        load_rules([twice])


def test_prompt_files_are_appended_and_change_the_cache_key(chapter, tmp_path):
    from book_assistant.grammarchecker.LlmChecker import LlmChecker
    rules = load_rules([RULES])
    plain = LlmChecker(rules, "model", None, None)
    noted = LlmChecker(rules, "model", None, None, notes=["\\pers{x}: il nome di un personaggio."])
    assert noted.system_prompt().startswith(plain.system_prompt())
    assert noted.system_prompt().rstrip().endswith("\\pers{x}: il nome di un personaggio.")
    assert "NOTES FROM THE AUTHOR" in noted.system_prompt()
    assert plain.cache_key("p", []) != noted.cache_key("p", [])

    notes = tmp_path / "notes.txt"
    notes.write_text("\\pers{x}: il nome di un personaggio.", encoding="utf-8")
    command, args = make_args(chapter, "--paragraphs", "2", "--prompt-file", str(notes))
    client = FakeClient(lambda target: [])
    run(command, args, client)
    assert client.requests[0]["system"][1]["text"].rstrip().endswith("il nome di un personaggio.")


def test_text_prompt_is_unchanged_so_that_old_cache_entries_stay_valid():
    from book_assistant.grammarchecker.LlmChecker import LlmChecker, _INSTRUCTIONS, LANGUAGE_NAMES, DEFAULT_CORRECTIONS
    rules = load_rules([RULES])
    checker = LlmChecker(rules, "model", None, None)
    expected = (_INSTRUCTIONS.format(language=LANGUAGE_NAMES["it"], corrections=DEFAULT_CORRECTIONS) + "\n"
                + serialise_rules(rules))
    assert checker.system_prompt() == expected
    assert "LaTeX" not in checker.system_prompt() and "LaTeX source" in checker.system_prompt(latex=True)


TEX = """% Capitolo di prova
\\chapter{Prova}

Maria entrò.
Voglio che vieni subito, disse.

% solo un commento
% su due righe

\\emph{Credo che ha ragione}, pensò.
"""


def test_tex_paragraphs_lines_and_prompt(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "cap01.tex"
    path.write_text(TEX, encoding="utf-8")
    paragraphs = _read_tex_paragraphs(path)
    assert [(p.line, p.last_line) for p in paragraphs] == [(1, 2), (4, 5), (10, 10)]     # comments-only skipped
    assert paragraphs[1].text == "Maria entrò.\nVoglio che vieni subito, disse."
    assert paragraphs[0].languages is None

    command, args = make_args(path, "--paragraphs", "5")        # a line in the middle of the paragraph 4-5
    client = FakeClient(standard_answer)
    run(command, args, client)
    out = capsys.readouterr().out
    assert len(client.requests) == 1 and "LaTeX source" in client.requests[0]["system"][0]["text"]
    assert "cap01.tex[5] CONG-03 error   {Voglio che vieni} subito, disse." in out    # the line of the excerpt


def test_output_option_writes_the_findings_to_a_file(chapter, tmp_path, capsys):
    target = tmp_path / "findings.txt"
    command, args = make_args(chapter, "--paragraphs", "2", "--output", str(target))
    run(command, args, FakeClient(standard_answer))
    captured = capsys.readouterr()
    assert "CONG-03" not in captured.out
    assert "cap01.txt[2] CONG-03 error   {Voglio che vieni}" in target.read_text(encoding="utf-8")
    assert f"Findings written to {target}" in captured.err


def test_verbose_shows_the_exchanges_and_sends_one_request_at_a_time(chapter, capsys):
    command, args = make_args(chapter, "--verbose", "--llm-parallel", "8")
    client = FakeClient(standard_answer)
    run(command, args, client)
    err = capsys.readouterr().err
    assert command._parallel == 1
    assert err.count("==== System prompt (text) ====") == 1
    assert "==== cap01.txt[2]: request ====" in err and "TARGET paragraph to check" in err
    length = len(command._checker.system_prompt())                  # printed once, but sent with every request
    recall = (f"[system prompt (text) as above, {length} characters, sent with this request; "
              f"reused by the server from its prompt cache (100 tokens)]")
    assert err.count(recall) == len(client.requests) > 1
    assert "---- cap01.txt[2]: response (stop reason: end_turn" in err and '"rule_id": "CONG-03"' in err

    command, args = make_args(chapter, "--verbose", "--paragraphs", "2")       # now from the cache
    run(command, args, FakeClient(standard_answer))
    assert "==== cap01.txt[2]: from cache (1 runs)" in capsys.readouterr().err


TEX_DIALOGUE = r"""\sjm{Davvero\ellipsis} borbottò Marco mentre ne prendeva uno.
    \sjm{Ma tu sai come si chiamassero ai tempi dei Medici?}
    La sua   sicurezza vacillò davanti a quella parola.
    \sjm{Brigi\ellipsis brigidini!}
"""


@pytest.mark.parametrize("excerpt, sentence", [
    ("si chiamassero", r"\sjm{Ma tu sai come si chiamassero ai tempi dei Medici?}"),
    ("prendeva uno", r"\sjm{Davvero\ellipsis} borbottò Marco mentre ne prendeva uno."),
    ("vacillò", "La sua sicurezza vacillò davanti a quella parola."),
    ("brigidini", r"\sjm{Brigi\ellipsis brigidini!}"),
])
def test_tex_whitespace_is_collapsed_and_sentences_are_isolated(tmp_path, excerpt, sentence):
    path = tmp_path / "c.tex"
    path.write_text(TEX_DIALOGUE, encoding="utf-8")
    paragraph = _read_tex_paragraphs(path)[0]
    assert "  " not in paragraph.text and "\n " not in paragraph.text      # indentation and multiple spaces
    first, last = _sentence_bounds(paragraph.text, *_locate(paragraph.text, excerpt))
    assert paragraph.text[first:last].replace("\n", " ") == sentence


def test_verbose_colours_requests_blue_and_responses_green_only_on_a_terminal(monkeypatch):
    import io
    from book_assistant.Commons import BLUE, GREEN

    class Terminal(io.StringIO):
        def isatty(self):
            return True

    usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    response = SimpleNamespace(stop_reason="end_turn", usage=usage,
                               content=[SimpleNamespace(type="text", text='{"findings": []}')])
    for terminal, coloured in ((Terminal(), True), (io.StringIO(), False)):
        monkeypatch.setattr(sys, "stderr", terminal)
        GrammarCheckerCommand()._show_exchange("c.txt[2]", "TARGET paragraph", response)
        text = terminal.getvalue()
        assert (f"{BLUE}TARGET paragraph" in text) == coloured
        assert (f'{GREEN}{{' in text) == coloured
        assert "==== c.txt[2]: request ====\n" in text                  # headers in the default colour
        recall = "[system prompt (text) as above, 0 characters, sent with this request; not cached by the server]"
        assert f"====\n{recall}\n{BLUE if coloured else ''}TARGET" in text  # recall in the default colour

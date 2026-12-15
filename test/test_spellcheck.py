# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for the language tags and the dictionaries of spellcheck. LanguageTool is replaced by a fake: no Java, no
network."""

import argparse
import sys
from types import SimpleNamespace

import pytest

from book_assistant.spellchecker.SpellCheckerCommand import SpellCheckerCommand

module = sys.modules[SpellCheckerCommand.__module__]       # the package exports the class under the module's name


class FakeTool:
    """Records the (language code, text) pairs it checks, and reports every word in *typos* as a spelling error."""

    def __init__(self, lang_code: str, checked: list, typos: set[str]):
        self.lang_code, self.checked, self.typos = lang_code, checked, typos

    def check(self, text: str):
        self.checked.append((self.lang_code, text))
        return [SimpleNamespace(rule_id="MORFOLOGIK_RULE_X", category="TYPOS", matched_text=w)
                for w in text.split() if w in self.typos]

    def close(self):
        pass


@pytest.fixture
def run_spellcheck(monkeypatch, tmp_path):
    """Runs spellcheck on *text* with the given options (by default, --language italian). Returns the checked (code, text) pairs, the spelling errors
    and the error messages."""
    def run(text: str, typos: set[str] = frozenset(), dictionary: str | None = None, language: str | None = "italian"):
        checked, logged, errors = [], [], []
        monkeypatch.setattr(SpellCheckerCommand, "_create_language_tool",
                            lambda self, code: FakeTool(code, checked, typos))
        monkeypatch.setattr(module, "log", lambda message, new_line=True: logged.append(message) if new_line else None)
        monkeypatch.setattr(module, "error", errors.append)
        path = tmp_path / "chapter.txt"
        path.write_text(text, encoding="utf-8")
        dict_files = None
        if dictionary is not None:
            dict_path = tmp_path / "dict.txt"
            dict_path.write_text(dictionary, encoding="utf-8")
            dict_files = [str(dict_path)]
        args = argparse.Namespace(path=str(path), dict=dict_files, timeout=None, dry_run=False, language=language)
        SpellCheckerCommand().run(args)
        typo_lines = [line for line in logged if line.startswith("chapter.txt[")]
        return checked, typo_lines, errors
    return run


def test_language_tags(run_spellcheck):
    checked, _, errors = run_spellcheck("Nel mezzo @english In the middle @italian mi ritrovai\n@french Le milieu\n")
    assert checked == [("it", "Nel mezzo"), ("en", "In the middle"), ("it", "mi ritrovai"), ("fr", "Le milieu")]
    assert errors == []


def test_bare_tag_is_an_error(run_spellcheck):
    checked, _, errors = run_spellcheck("Disse @english good morning @ and smiled\n")
    assert checked == [("it", "Disse"), ("en", "good morning and smiled")]
    assert errors == ["chapter.txt[1]: '@' without a language"]


def test_unsupported_language_is_an_error(run_spellcheck):
    checked, _, errors = run_spellcheck("Ciao\n@klingon Qapla\n")
    assert checked == [("it", "Ciao"), ("it", "Qapla")]
    assert errors == ["chapter.txt[2]: Unsupported language: @klingon"]


@pytest.mark.parametrize("language", ["italian", None])
def test_dictionary_words_before_any_section_follow_the_language(run_spellcheck, language):
    """Without --language, they are English, like the text."""
    other = "english" if language else "italian"
    _, typos, _ = run_spellcheck("Frodo and Bilbo\n", typos={"Frodo", "Bilbo"},
                                 dictionary=f"Frodo\n@{other}\nBilbo\n", language=language)
    assert len(typos) == 1 and "Bilbo" in typos[0] and f"'{language or 'english'}'" in typos[0]


def test_dictionary_comments(run_spellcheck):
    dictionary = "# names\n@italian   # characters\nFrodo # a hobbit\nBilbo# another hobbit\n   # indented comment\n"
    _, typos, _ = run_spellcheck("Frodo e Bilbo\n", typos={"Frodo", "Bilbo"}, dictionary=dictionary)
    assert typos == []


@pytest.mark.parametrize("section, message", [("@", "'@' without a language"),
                                              ("@klingon", "Unsupported language: @klingon"),
                                              ("@ # comment", "'@' without a language")])
def test_dictionary_bad_section_is_an_error(run_spellcheck, section, message):
    """The error is reported, and the program goes on: the words in that section are ignored."""
    checked, typos, errors = run_spellcheck("Ciao Frodo\n", typos={"Frodo"}, dictionary=f"@italian\n{section}\nFrodo\n")
    assert len(errors) == 1 and errors[0].endswith(f"dict.txt[2]: {message}")
    assert checked == [("it", "Ciao Frodo")]
    assert len(typos) == 1 and "Frodo" in typos[0]


TEXT = "Nel mezzo del cammin\n@english In the middle @italian mi ritrovai\n"


def test_default_language_is_english(run_spellcheck):
    checked, _, _ = run_spellcheck(TEXT, language=None)
    assert checked == [("en", "Nel mezzo del cammin"), ("en", "In the middle"), ("it", "mi ritrovai")]


def test_language_option_sets_the_start_of_each_file(run_spellcheck):
    checked, _, _ = run_spellcheck(TEXT, language="french")
    assert checked == [("fr", "Nel mezzo del cammin"), ("en", "In the middle"), ("it", "mi ritrovai")]


def test_unsupported_language_option(run_spellcheck):
    with pytest.raises(ValueError, match="Unsupported language: klingon"):
        run_spellcheck("Ciao\n", language="klingon")


@pytest.mark.parametrize("text, expected", [
    ("@english I saw that it’s larger, then I screamed.\n",  [("en", "I saw that it's larger, then I screamed.")]),
    ("«Ciao», disse. @english “Hello!” (he smiled)\n",        [("it", "«Ciao», disse."), ("en", "“Hello!” (he smiled)")]),
    ("Era   tardi;   @english   so   late…\n",                [("it", "Era   tardi;"), ("en", "so   late…")]),
])
def test_text_is_checked_as_written(run_spellcheck, text, expected):
    """Punctuation and spacing are kept: LanguageTool sees the sentences (only the curly apostrophe is normalised)."""
    checked, _, errors = run_spellcheck(text)
    assert checked == expected
    assert errors == []


def test_genitive_after_a_tag(run_spellcheck):
    checked, _, errors = run_spellcheck("@english I took @italian Roberto @english 's car.\n")
    assert checked == [("en", "I took"), ("it", "Roberto"), ("en", "'s car.")]
    assert errors == []


@pytest.mark.parametrize("text", ["Disse (@english Hello)\n", "mario@example.com\n"])
def test_an_at_inside_a_word_is_not_a_tag(run_spellcheck, text):
    """An @ after other characters is not a tag: it is checked as text."""
    checked, _, errors = run_spellcheck(text)
    assert checked == [("it", text.strip())]
    assert errors == []


def test_a_tag_runs_to_the_next_whitespace(run_spellcheck):
    """Without the space before the genitive, the tag is not English: it is reported, and the language doesn't change."""
    checked, _, errors = run_spellcheck("Disse @english's car\n")
    assert checked == [("it", "Disse car")]
    assert errors == ["chapter.txt[1]: Unsupported language: @english's"]


def test_latin_is_checked_against_the_dictionaries(run_spellcheck):
    """No LanguageTool for Latin: every word that isn't in the @latin dictionary is reported. A capital initial is
    accepted for a lowercase word; numbers and punctuation are not words."""
    checked, typos, _ = run_spellcheck("Disse: @latin Est omnis Gallia divisa, anno 52. @italian E tacque.\n",
                                       dictionary="@latin\nest\nomnis\nGallia\nanno\n")
    assert checked == [("it", "Disse:"), ("it", "E tacque.")]            # no LanguageTool for Latin
    assert len(typos) == 1
    assert "'latin'" in typos[0] and "divisa" in typos[0] and typos[0].endswith("NOT_IN_DICTIONARY")


def test_latin_lowercase_is_not_accepted_for_a_capital(run_spellcheck):
    _, typos, _ = run_spellcheck("@latin gallia\n", dictionary="@latin\nGallia\n")
    assert len(typos) == 1 and "gallia" in typos[0]


def test_latin_words_of_other_languages_are_not_accepted(run_spellcheck):
    _, typos, _ = run_spellcheck("@latin Roma\n", dictionary="@italian\nRoma\n")
    assert len(typos) == 1 and "Roma" in typos[0]

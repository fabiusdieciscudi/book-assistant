# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Tests for llmtask and for the infrastructure shared with grammarcheck. The API is replaced by a fake client: no
network, no API key."""

import argparse
from types import SimpleNamespace

import pytest

from book_assistant.grammarchecker.GrammarCheckerCommand import GrammarCheckerCommand
from book_assistant.llmtask.LlmTask import DEFAULT_TIMEOUT, MAX_TOKENS
from book_assistant.llmtask.LlmTaskCommand import LlmTaskCommand

CHAPTER = """Capitolo 1
Maria entrò.

Disse: @english good morning @ e sorrise.
Poi se ne andò.
"""

TEX = """% Capitolo
\\chapter{Prova}

Maria   entrò
    nella stanza.

% solo un commento

Poi se ne andò.
"""


class FakeClient:
    """Answers *answer(user message)* through the streaming API, recording the requests. *answer* may return a
    (text, stop reason) pair."""

    def __init__(self, answer=lambda user: "RISPOSTA"):
        self.answer = answer
        self.requests = []
        self.messages = self

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        result = self.answer(kwargs["messages"][0]["content"])
        text, stop_reason = result if isinstance(result, tuple) else (result, "end_turn")
        usage = SimpleNamespace(input_tokens=10, output_tokens=5, cache_creation_input_tokens=0,
                                cache_read_input_tokens=100)
        message = SimpleNamespace(stop_reason=stop_reason, usage=usage,
                                  content=[SimpleNamespace(type="thinking", thinking="Ci penso."),
                                           SimpleNamespace(type="text", text=text)])
        return _Stream(message)

    def create(self, **kwargs):
        raise AssertionError("llmtask must stream")


class _Stream:
    def __init__(self, message):
        self._message = message

    def __enter__(self):
        return self

    def __iter__(self):                         # the SDK's events, here only those of the reasoning, in pieces
        for block in self._message.content:
            if block.type == "thinking":
                for piece in (block.thinking[:3], block.thinking[3:]):
                    yield SimpleNamespace(type="thinking", thinking=piece)

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self._message


def make_args(path, *options):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--output", default=None)
    parser.add_argument("--timeout", type=float, default=None)
    command = LlmTaskCommand()
    command.process_args(parser)
    return command, parser.parse_args([str(path), *options])


@pytest.fixture
def chapter(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "cap01.txt"
    path.write_text(CHAPTER, encoding="utf-8")
    (tmp_path / "task.md").write_text("Riassumi il capitolo.\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("Il libro è un romanzo.\n", encoding="utf-8")
    return path


def task(chapter):
    return ["--prompt-file", str(chapter.parent / "task.md"), "--prompt-file", str(chapter.parent / "notes.md")]


def run(command, args, client):
    command.client_factory = lambda: client
    command.run(args)


def test_the_shared_options_are_declared_once_for_both_commands(chapter):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--dry-run", action="store_true", default=False)
    for command in (GrammarCheckerCommand(), LlmTaskCommand()):
        command.process_args(parser)
    args = parser.parse_args([str(chapter), "--prompt-file", "a", "--prompt-file", "b", "--llm-model", "m",
                              "--unit", "paragraph", "--min-level", "warning", "--paragraphs", "2-3"])
    assert args.llm_prompt_files == ["a", "b"] and args.llm_model == "m" and args.llmtask_unit == "paragraph"
    assert args.grammar_min_level == "warning" and args.llm_paragraphs == "2-3"


def test_a_prompt_file_is_required(chapter, capsys):
    command, args = make_args(chapter)
    client = FakeClient()
    run(command, args, client)
    assert client.requests == [] and "at least one --prompt-file" in capsys.readouterr().err


def test_chapter_is_sent_whole_with_numbered_paragraphs(chapter, capsys):
    command, args = make_args(chapter, *task(chapter))
    client = FakeClient()
    run(command, args, client)
    assert len(client.requests) == 1
    request = client.requests[0]
    assert request["max_tokens"] == MAX_TOKENS and "output_config" not in request
    assert request["thinking"] == {"type": "adaptive", "display": "summarized"}     # data flows while it reasons
    assert request["timeout"] == DEFAULT_TIMEOUT
    premise, prompts = request["system"]
    assert "plain text" in premise["text"] and "file of the manuscript" in premise["text"]
    assert "cache_control" not in premise and prompts["cache_control"] == {"type": "ephemeral"}
    assert prompts["text"] == "Riassumi il capitolo.\n\nIl libro è un romanzo.\n"
    user = request["messages"][0]["content"]
    assert user == ("FILE: cap01.txt\n<text>\n[1] Capitolo 1\n\n[2] Maria entrò.\n\n"
                    "[4] Disse: @english good morning @ e sorrise.\n\n[5] Poi se ne andò.\n</text>")
    captured = capsys.readouterr()
    assert captured.out == "RISPOSTA\n"              # a single file and a single answer: no header, no reasoning
    assert "Ci penso." not in captured.err


def test_answers_are_cached(chapter, capsys):
    command, args = make_args(chapter, *task(chapter))
    run(command, args, FakeClient())
    capsys.readouterr()
    client = FakeClient(lambda user: "ALTRO")
    command, args = make_args(chapter, *task(chapter), "--verbose")
    run(command, args, client)
    captured = capsys.readouterr()
    assert client.requests == [] and captured.out == "RISPOSTA\n"
    assert "==== cap01.txt: from cache" in captured.err and "1 answers (1 from cache)" in captured.err
    assert (chapter.parent / ".llmtask-cache").is_dir() and not (chapter.parent / ".grammarcheck-cache").exists()

    command, args = make_args(chapter, *task(chapter), "--llm-effort", "high")      # a different request
    run(command, args, client)
    assert len(client.requests) == 1 and client.requests[0]["output_config"] == {"effort": "high"}


def test_paragraphs_select_part_of_the_chapter(chapter, capsys):
    command, args = make_args(chapter, *task(chapter), "--paragraphs", "3-5")
    client = FakeClient()
    run(command, args, client)
    user = client.requests[0]["messages"][0]["content"]
    assert "[4] Disse" in user and "[5] Poi" in user and "[2] Maria" not in user
    assert capsys.readouterr().out == "RISPOSTA\n"


def test_answers_on_a_folder_have_headers(chapter, capsys):
    (chapter.parent / "cap02.txt").write_text("Capitolo 2\nFine.\n", encoding="utf-8")
    command, args = make_args(chapter.parent, *task(chapter), "--paragraphs", "2")
    run(command, args, FakeClient())
    assert capsys.readouterr().out == "cap01.txt[2]:\nRISPOSTA\n\ncap02.txt[2]:\nRISPOSTA\n\n"


def test_paragraph_unit_sends_each_paragraph_with_context(chapter, capsys):
    def answer(user):
        return "" if "[2] Maria" in user.split("<target>")[1] else "OSSERVAZIONE"

    command, args = make_args(chapter, *task(chapter), "--unit", "paragraph", "--paragraphs", "2-")
    client = FakeClient(answer)
    run(command, args, client)
    assert len(client.requests) == 3
    assert "TARGET paragraph" in client.requests[0]["system"][0]["text"]
    second = client.requests[1]["messages"][0]["content"]
    assert second == ("CONTEXT (previous paragraphs, for reference only):\n<context>\n[2] Maria entrò.\n</context>\n"
                      "\nTARGET paragraph:\n<target>\n[4] Disse: @english good morning @ e sorrise.\n</target>")
    out = capsys.readouterr().out
    assert out == "cap01.txt[4]:\nOSSERVAZIONE\n\ncap01.txt[5]:\nOSSERVAZIONE\n\n"   # empty answers aren't printed


def test_latex_paragraphs(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "cap02.tex"
    path.write_text(TEX, encoding="utf-8")
    (tmp_path / "task.md").write_text("Riassumi.", encoding="utf-8")
    command, args = make_args(path, "--prompt-file", str(tmp_path / "task.md"))
    client = FakeClient()
    run(command, args, client)
    request = client.requests[0]
    assert "LaTeX source" in request["system"][0]["text"]
    assert request["messages"][0]["content"] == ("FILE: cap02.tex\n<text>\n[1] % Capitolo\n\\chapter{Prova}\n\n"
                                                 "[4] Maria entrò\nnella stanza.\n\n[9] Poi se ne andò.\n</text>")


def test_truncated_answers_are_printed_but_not_cached(chapter, capsys):
    command, args = make_args(chapter, *task(chapter))
    run(command, args, FakeClient(lambda user: ("METÀ", "max_tokens")))
    captured = capsys.readouterr()
    assert captured.out == "METÀ\n[truncated]\n" and "truncated at" in captured.err
    client = FakeClient()
    command, args = make_args(chapter, *task(chapter))
    run(command, args, client)
    assert len(client.requests) == 1


def test_refusals_are_reported_and_not_cached(chapter, capsys):
    command, args = make_args(chapter, *task(chapter))
    with pytest.raises(RuntimeError, match="1 requests failed"):          # a non-zero exit status
        run(command, args, FakeClient(lambda user: ("", "refusal")))
    captured = capsys.readouterr()
    assert captured.out == "" and "declined the request" in captured.err and "1 failed" in captured.err
    assert not (chapter.parent / ".llmtask-cache").exists()


def test_dry_run_sends_nothing(chapter, capsys):
    command, args = make_args(chapter, *task(chapter), "--unit", "paragraph", "--dry-run")
    command.client_factory = lambda: pytest.fail("no client in dry-run mode")
    command.run(args)
    assert "cap01.txt: 4 requests, 0 in cache, 4 to send." in capsys.readouterr().err


def test_output_file(chapter, tmp_path):
    output = tmp_path / "out.txt"
    command, args = make_args(chapter, *task(chapter), "--output", str(output))
    run(command, args, FakeClient())
    assert output.read_text(encoding="utf-8") == "RISPOSTA\n"


def test_verbose_shows_the_system_prompt_once_and_each_exchange(chapter, capsys):
    command, args = make_args(chapter, *task(chapter), "--unit", "paragraph", "--llm-parallel", "8", "--verbose")
    client = FakeClient()
    run(command, args, client)
    err = capsys.readouterr().err
    assert command._parallel == 1 and err.count("==== System prompt (text) ====") == 1
    length = len(command._task.system_prompt())
    assert err.count(f"[system prompt (text) as above, {length} characters, sent with this request;") == 4
    assert "==== cap01.txt[4]: request ====" in err and "---- cap01.txt[4]: response (stop reason: end_turn" in err
    assert err.count("==== cap01.txt[4]: thinking ====\nCi penso.\n") == 1           # shown as it arrives,
    assert "[thinking: shown above, as it arrived]" in err                         # not repeated


def test_prompt_version_and_system_prompt_change_the_cache_key(chapter):
    from book_assistant.llmtask.LlmTask import LlmTask
    a = LlmTask(["Riassumi."], "chapter", "m", None, None)
    b = LlmTask(["Traduci."], "chapter", "m", None, None)
    c = LlmTask(["Riassumi."], "paragraph", "m", None, None)
    keys = {t.cache_key("x", False) for t in (a, b, c)} | {a.cache_key("x", True)}
    assert len(keys) == 4


def test_timeout(chapter):
    client = FakeClient()
    command, args = make_args(chapter, *task(chapter), "--timeout", "90")
    run(command, args, client)
    assert client.requests[0]["timeout"] == 90
    command, args = make_args(chapter, *task(chapter), "--timeout", "0")
    with pytest.raises(ValueError, match="--timeout must be positive"):
        run(command, args, client)


def test_verbose_thinking_shows_only_the_reasoning(chapter, capsys):
    command, args = make_args(chapter, *task(chapter), "--unit", "paragraph", "--paragraphs", "2-",
                              "--verbose-thinking")
    run(command, args, FakeClient())
    captured = capsys.readouterr()
    assert command._parallel == 1                   # the reasoning of different requests must not mix
    assert captured.err.count("==== cap01.txt[2]: thinking ====\nCi penso.\n") == 1
    assert "System prompt" not in captured.err and "request ====" not in captured.err
    assert captured.out.startswith("cap01.txt[2]:\nRISPOSTA\n\n")


def test_reasoning_pieces_are_printed_as_they_arrive(chapter, capsys):
    from book_assistant.llmtask.LlmTask import LlmTask
    pieces = []
    t = LlmTask(["Riassumi."], "chapter", "m", None, FakeClient)
    t.perform("x", False, on_thinking=pieces.append)
    assert pieces == ["Ci ", "penso."]


def test_grammarcheck_asks_for_the_reasoning_only_when_it_is_shown(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    path = tmp_path / "c.txt"
    path.write_text("Titolo\nCredo che ha ragione.\n", encoding="utf-8")
    requests = []

    class Client:
        messages = None

        def create(self, **kwargs):
            requests.append(kwargs)
            usage = SimpleNamespace(input_tokens=1, output_tokens=1)
            return SimpleNamespace(stop_reason="end_turn", usage=usage,
                                   content=[SimpleNamespace(type="thinking", thinking="Ragiono."),
                                            SimpleNamespace(type="text", text='{"findings": []}')])
    Client.messages = Client()

    for options in ([], ["--verbose-thinking", "--timeout", "30"]):
        parser = argparse.ArgumentParser()
        parser.add_argument("path")
        parser.add_argument("--dry-run", action="store_true", default=False)
        parser.add_argument("--timeout", type=float, default=None)
        command = GrammarCheckerCommand()
        command.process_args(parser)
        command.client_factory = Client
        command.run(parser.parse_args([str(path), "--no-cache", *options]))
    plain, thinking = requests
    assert "thinking" not in plain and "timeout" not in plain                 # requests unchanged by default
    assert thinking["thinking"]["display"] == "summarized" and thinking["timeout"] == 30
    assert "==== c.txt[2]: thinking ====\nRagiono." in capsys.readouterr().err

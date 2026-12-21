# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""Local models run with MLX. The tests that generate need mlx-lm and xgrammar (Apple Silicon, or mlx[cpu] on Linux),
and use a tiny model with random weights, written on the fly."""

import argparse
import json

import pytest

from book_assistant.grammarchecker.GrammarCheckerCommand import GrammarCheckerCommand
from book_assistant.llm.Client import is_local_model
from book_assistant.llm.MlxClient import _ThinkingSplitter, _sampling_parameters
from book_assistant.llmtask import LlmTask as llm_task_module
from book_assistant.llmtask.LlmTaskCommand import LlmTaskCommand

CHAPTER = "Capitolo 1\nMaria entrò nella stanza.\n\nPoi se ne andò.\n"

SCHEMA = {"type": "object",
          "properties": {"rule_id":   {"type": "string", "enum": ["R1", "R2", "R3"]},
                         "confirmed": {"type": "boolean"},
                         "flags":     {"type": "array", "items": {"type": "boolean"}, "maxItems": 3}},
          "required": ["rule_id", "confirmed", "flags"], "additionalProperties": False}


def request(**options):
    return {"model": "local", "max_tokens": 200, "system": [{"type": "text", "text": "Sei un correttore."}],
            "messages": [{"role": "user", "content": "Maria entrò."}], **options}


@pytest.fixture
def chapter(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "cap01.txt"
    path.write_text(CHAPTER, encoding="utf-8")
    (tmp_path / "task.md").write_text("Riassumi il capitolo.\n", encoding="utf-8")
    return path


def make_args(command, path, *options):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--dry-run", action="store_true", default=False)
    parser.add_argument("--output", default=None)
    parser.add_argument("--timeout", type=float, default=None)
    command.process_args(parser)
    return parser.parse_args([str(path), *options])


# --------------------------------------------------------------------------------------------------- choosing

def test_a_model_with_a_slash_is_local():
    assert is_local_model("Qwen/Qwen3-30B-A3B-MLX-4bit")
    assert is_local_model("/Users/me/models/qwen")
    assert not is_local_model("claude-sonnet-5-5")


def test_a_local_model_needs_no_api_key_and_runs_one_request_at_a_time(chapter, capsys):
    command = GrammarCheckerCommand()
    args = make_args(command, chapter, "--llm-model", "Qwen/Qwen3-30B-A3B-MLX-4bit", "--llm-parallel", "4",
                     "--llm-effort", "high", "--no-cache")
    created = []

    class Client:
        def __init__(self):
            created.append(self)
            self.messages = self
            self.requests = []

        def create(self, **kwargs):
            from types import SimpleNamespace
            self.requests.append(kwargs)
            usage = SimpleNamespace(input_tokens=1, output_tokens=1)
            return SimpleNamespace(stop_reason="end_turn", usage=usage,
                                   content=[SimpleNamespace(type="text", text='{"findings": []}')])

    command.client_factory = Client
    command.run(args)
    err = capsys.readouterr().err
    assert "ANTHROPIC_API_KEY" not in err
    assert "--llm-effort is ignored by local models" in err
    assert len(created) == 1 and len(created[0].requests) == 2
    assert command._parallel == 1


# ---------------------------------------------------------------------------------------------- reasoning

def test_the_reasoning_is_split_from_the_answer():
    splitter = _ThinkingSplitter("<think>", "</think>", prefilled=False)
    assert splitter.split("") == ("", "")
    assert splitter.split("<thi") == ("", "")                          # it could still open the reasoning
    assert splitter.split("<think>\nPenso") == ("\nPenso", "")
    assert splitter.split("<think>\nPenso.</think>\n\nRisposta") == ("\nPenso.", "\n\nRisposta")
    assert splitter.split("Risposta") == ("", "Risposta")              # no reasoning


def test_the_reasoning_opened_by_the_prompt_is_split_too():
    splitter = _ThinkingSplitter("<think>", "</think>", prefilled=True)
    assert splitter.split("Penso") == ("Penso", "")
    assert splitter.split("Penso.</think>Risposta") == ("Penso.", "Risposta")


# ---------------------------------------------------------------------------------------------- generating

@pytest.fixture(scope="module")
def tiny_model(tmp_path_factory):
    pytest.importorskip("mlx_lm")
    pytest.importorskip("xgrammar")
    from tiny_mlx_model import write_tiny_model
    return write_tiny_model(tmp_path_factory.mktemp("tiny-qwen"))


@pytest.fixture(scope="module")
def client(tiny_model):
    from book_assistant.llm.MlxClient import MlxClient
    return MlxClient(str(tiny_model))


def test_the_sampling_parameters_come_from_the_model(tiny_model, tmp_path):
    assert _sampling_parameters(str(tiny_model)) == {"temperature": 0.6, "top_p": 0.95, "top_k": 20}
    assert _sampling_parameters(str(tmp_path)) == {"temperature": 1.0, "top_p": 0.0, "top_k": 0}


def test_the_json_schema_is_enforced_even_with_random_weights(client):
    output_config = {"format": {"type": "json_schema", "schema": SCHEMA}, "effort": "high"}
    for _ in range(10):
        response = client.messages.create(**request(output_config=output_config))
        assert response.stop_reason == "end_turn"
        assert [block.type for block in response.content] == ["text"]
        answer = json.loads(response.content[0].text)
        assert list(answer) == ["rule_id", "confirmed", "flags"]       # in the order of the schema
        assert answer["rule_id"] in ("R1", "R2", "R3") and isinstance(answer["confirmed"], bool)
        assert len(answer["flags"]) <= 3 and all(isinstance(flag, bool) for flag in answer["flags"])
        assert response.usage.input_tokens > 0 and response.usage.output_tokens > 0


def test_a_streamed_answer_is_the_sum_of_its_events(client):
    with client.messages.stream(**request(max_tokens=30)) as stream:
        events = list(stream)
        message = stream.get_final_message()
    assert message.stop_reason == "max_tokens" and message.usage.output_tokens == 30
    streamed = "".join(event.text for event in events if event.type == "text")
    assert streamed.lstrip() == message.content[-1].text


def test_llmtask_runs_with_a_local_model_given_by_folder(chapter, tiny_model, monkeypatch, capsys):
    monkeypatch.setattr(llm_task_module, "MAX_TOKENS", 20)
    command = LlmTaskCommand()
    args = make_args(command, chapter, "--prompt-file", str(chapter.parent / "task.md"), "--llm-model",
                     str(tiny_model), "--no-cache")
    command.run(args)
    err = capsys.readouterr().err
    assert f"Loading the local model {tiny_model}" in err
    assert "ANTHROPIC_API_KEY" not in err and "Requests: 1" in err


def test_the_reasoning_arrives_as_thinking_events_and_block(client, monkeypatch):
    import mlx_lm
    from types import SimpleNamespace
    from book_assistant.llm.Client import LlmClient, response_text, thinking_text

    pieces = ["<think>", "\nCi ", "penso.", "</think>", "\n\nRis", "posta."]

    def stream_generate(model, tokenizer, prompt, **kwargs):
        for n, piece in enumerate(pieces, 1):
            yield SimpleNamespace(text=piece, prompt_tokens=7, generation_tokens=n,
                                  finish_reason="stop" if n == len(pieces) else None)

    monkeypatch.setattr(mlx_lm, "stream_generate", stream_generate)
    llm = LlmClient("local", None, lambda: client)
    thoughts = []
    response = llm.send(["Sistema."], "Domanda.", 100, stream=True, on_thinking=thoughts.append)
    assert "".join(thoughts) == "\nCi penso."
    assert thinking_text(response) == "Ci penso." and response_text(response) == "Risposta."
    assert response.stop_reason == "end_turn" and llm.usage.input_tokens == 7 and llm.usage.output_tokens == 6

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
MlxClient.py — Runs a local model (e.g. Qwen) with MLX, on Apple Silicon, behind the part of the Anthropic SDK that
LlmClient uses: messages.create() and messages.stream(), with responses shaped like the SDK's.

A JSON schema in output_config is enforced with XGrammar: at each step, the tokens that would break the schema are
masked, so that the answer is valid by construction. For such requests the model's reasoning is turned off, so that the
schema applies from the first token; otherwise the reasoning, if the model has one, is returned as a thinking block.

The model is loaded once, when the client is created, and runs one request at a time.
"""

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

from book_assistant.Commons import log, debug

# The sampling parameters used when the model has no generation_config.json (the API's default temperature).
_DEFAULT_SAMPLING = {"temperature": 1.0, "top_p": 0.0, "top_k": 0}


class MlxClient:

    def __init__(self, model: str):
        """
        :param model:   a Hugging Face model id (downloaded on first use) or the folder of a model
        """
        try:
            from mlx_lm import load
        except ImportError as e:
            raise RuntimeError(f"Local models need mlx-lm and xgrammar, available only on Apple Silicon ({e})")
        log(f"Loading the local model {model}")
        self._model, self._tokenizer = load(model)
        self._sampling = _sampling_parameters(model)
        debug(f"Sampling parameters: {self._sampling}")
        self._lock = threading.Lock()
        self._compiler: Any = None
        self._compiler_vocab_size = 0
        self._grammars: dict[str, Any] = {}
        self.messages = self

    def create(self, **kwargs) -> Any:
        return _Generation(self, kwargs).final_message()

    def stream(self, **kwargs) -> "_Stream":
        return _Stream(_Generation(self, kwargs))

    def _grammar(self, schema: dict[str, Any], vocab_size: int) -> Any:
        """The compiled grammar of *schema*, for the model's vocabulary (which can be larger than the tokenizer's)."""
        import xgrammar
        if self._compiler is None or self._compiler_vocab_size != vocab_size:
            info = xgrammar.TokenizerInfo.from_huggingface(self._tokenizer._tokenizer, vocab_size=vocab_size,
                                                           stop_token_ids=sorted(self._tokenizer.eos_token_ids))
            self._compiler = xgrammar.GrammarCompiler(info)
            self._compiler_vocab_size = vocab_size
            self._grammars = {}
        key = json.dumps(schema)                    # not sorted: the order of the properties matters
        if key not in self._grammars:
            # No free whitespace: otherwise the model may add whitespace until max_tokens.
            self._grammars[key] = self._compiler.compile_json_schema(key, any_whitespace=False)
        return self._grammars[key]


class _Generation:
    """One request: generates the answer, yielding the SDK's events as it goes, and keeps the final message."""

    def __init__(self, client: MlxClient, kwargs: dict[str, Any]):
        self._client = client
        self._max_tokens = kwargs["max_tokens"]
        output_format = (kwargs.get("output_config") or {}).get("format") or {}
        self._schema = output_format.get("schema") if output_format.get("type") == "json_schema" else None
        system = kwargs.get("system") or []
        system_text = system if isinstance(system, str) else "\n\n".join(block["text"] for block in system)
        self._messages = ([{"role": "system", "content": system_text}] if system_text else []) + kwargs["messages"]
        self._message: Any = None
        self._events = self._generate()

    def events(self) -> Iterator[Any]:
        return self._events

    def final_message(self) -> Any:
        for _ in self._events:
            pass
        return self._message

    def _generate(self) -> Iterator[Any]:
        from mlx_lm import stream_generate
        from mlx_lm.sample_utils import make_sampler

        client = self._client
        tokenizer = client._tokenizer
        options: dict[str, Any] = {}
        if self._schema is not None:
            options["enable_thinking"] = False
        prompt = tokenizer.apply_chat_template(self._messages, add_generation_prompt=True, **options)
        thinking = self._schema is None and tokenizer.has_thinking
        splitter = _ThinkingSplitter(tokenizer.think_start, tokenizer.think_end,
                                     _ends_with(tokenizer.decode(prompt), tokenizer.think_start)) if thinking else None
        processors = [_GrammarProcessor(lambda size: client._grammar(self._schema, size))] if self._schema else None
        sampling = client._sampling
        sampler = make_sampler(temp=sampling["temperature"], top_p=sampling["top_p"], top_k=sampling["top_k"])

        raw = ""
        thinking_text = ""
        answer = ""
        finish_reason = None
        prompt_tokens = output_tokens = 0
        with client._lock:
            for response in stream_generate(client._model, tokenizer, prompt, max_tokens=self._max_tokens,
                                            sampler=sampler, logits_processors=processors):
                raw += response.text
                prompt_tokens, output_tokens = response.prompt_tokens, response.generation_tokens
                finish_reason = response.finish_reason
                new_thinking, new_answer = splitter.split(raw) if splitter else ("", raw)
                if len(new_thinking) > len(thinking_text):
                    yield SimpleNamespace(type="thinking", thinking=new_thinking[len(thinking_text):])
                if len(new_answer) > len(answer):
                    yield SimpleNamespace(type="text", text=new_answer[len(answer):])
                thinking_text, answer = new_thinking, new_answer

        content = []
        if thinking_text.strip():
            content.append(SimpleNamespace(type="thinking", thinking=thinking_text.strip()))
        content.append(SimpleNamespace(type="text", text=answer.lstrip()))
        usage = SimpleNamespace(input_tokens=prompt_tokens, output_tokens=output_tokens,
                                cache_creation_input_tokens=0, cache_read_input_tokens=0)
        self._message = SimpleNamespace(content=content, usage=usage,
                                        stop_reason="max_tokens" if finish_reason == "length" else "end_turn")


class _Stream:
    """The SDK's MessageStream: iterating it yields the events; get_final_message() completes the answer."""

    def __init__(self, generation: _Generation):
        self._generation = generation

    def __enter__(self) -> "_Stream":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def __iter__(self) -> Iterator[Any]:
        return self._generation.events()

    def get_final_message(self) -> Any:
        return self._generation.final_message()


class _ThinkingSplitter:
    """Splits the text generated so far into the reasoning and the answer."""

    def __init__(self, start: str, end: str, prefilled: bool):
        """
        :param prefilled:   whether the prompt already opens the reasoning (the model only closes it)
        """
        self._start = start
        self._end = end
        self._prefilled = prefilled

    def split(self, raw: str) -> tuple[str, str]:
        """(reasoning, answer); while the text could still turn out to open the reasoning, both are empty."""
        if self._prefilled:
            begin = 0
        else:
            stripped = raw.lstrip()
            if stripped.startswith(self._start):
                begin = len(raw) - len(stripped) + len(self._start)
            elif self._start.startswith(stripped):
                return "", ""
            else:
                return "", raw
        end = raw.find(self._end, begin)
        if end < 0:
            return raw[begin:], ""
        return raw[begin:end], raw[end + len(self._end):]


class _GrammarProcessor:
    """An mlx-lm logits processor that masks the tokens not allowed by a grammar. The grammar is compiled on the first
    call, when the size of the model's vocabulary is known from the logits."""

    def __init__(self, compile_grammar):
        self._compile_grammar = compile_grammar
        self._matcher: Any = None
        self._bitmask: Any = None
        self._vocab_size = 0

    def __call__(self, tokens, logits):
        import mlx.core as mx
        import xgrammar
        from xgrammar.kernels.apply_token_bitmask_mlx import apply_token_bitmask_mlx

        if self._matcher is None:               # the first call: *tokens* is the prompt
            self._vocab_size = logits.shape[-1]
            grammar = self._compile_grammar(self._vocab_size)
            self._matcher = xgrammar.GrammarMatcher(grammar)
            self._bitmask = xgrammar.allocate_token_bitmask(1, self._vocab_size)
        else:                                   # one more token generated
            token = tokens[-1].item()
            if not self._matcher.accept_token(token):
                raise RuntimeError(f"The grammar rejected the token {token}")
        if self._matcher.is_terminated():
            return logits
        self._matcher.fill_next_token_bitmask(self._bitmask)
        return apply_token_bitmask_mlx(mx.array(self._bitmask.numpy()), logits, self._vocab_size)


def _ends_with(text: str, suffix: str) -> bool:
    return text.rstrip().endswith(suffix)


def _sampling_parameters(model: str) -> dict[str, float]:
    """The sampling parameters recommended by the model's generation_config.json, if any."""
    folder = Path(model)
    path: Any = folder / "generation_config.json" if folder.is_dir() else None
    if path is None:
        from huggingface_hub import try_to_load_from_cache
        path = try_to_load_from_cache(model, "generation_config.json")
    if not isinstance(path, (str, Path)) or not Path(path).is_file():
        return dict(_DEFAULT_SAMPLING)
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    return {"temperature": float(config.get("temperature", _DEFAULT_SAMPLING["temperature"])),
            "top_p": float(config.get("top_p", _DEFAULT_SAMPLING["top_p"])),
            "top_k": int(config.get("top_k", _DEFAULT_SAMPLING["top_k"]))}

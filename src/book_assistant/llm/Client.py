#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

"""
Client.py — Sends single, independent requests to the Claude API, or to a local model (see MlxClient), and counts the
tokens.

There is no conversation: every request carries the whole system prompt. Its last block is marked for prompt caching,
so that the server can reuse the prefix of the system prompt, identical in every request, at a fraction of the price.
"""

import threading
from dataclasses import dataclass
from typing import Any, Callable

from book_assistant.Commons import debug

API_KEY_VARIABLE = "ANTHROPIC_API_KEY"
DEFAULT_MODEL = "claude-sonnet-5-5"
EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Called after each request with a label, the user message, the response, the system prompt and whether the text is
# LaTeX (for --verbose).
ExchangeCallback = Callable[[str, str, Any, str, bool], None]


@dataclass
class Usage:
    """Token counters, summed over the requests."""
    input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0

    def add(self, usage: Any) -> None:
        self.input_tokens += usage.input_tokens or 0
        self.cache_creation_input_tokens += getattr(usage, "cache_creation_input_tokens", None) or 0
        self.cache_read_input_tokens += getattr(usage, "cache_read_input_tokens", None) or 0
        self.output_tokens += usage.output_tokens or 0
        self.requests += 1


class LlmClient:

    def __init__(self, model: str, effort: str | None, client_factory: Callable[[], Any] | None,
                 on_exchange: ExchangeCallback | None = None, timeout: float | None = None,
                 summarised_thinking: bool = False):
        """
        :param model:               the model id
        :param effort:              the effort level, or None for the model default
        :param client_factory:      creates the API client; None in dry-run mode
        :param on_exchange:         called after each request (see ExchangeCallback)
        :param timeout:             the maximum seconds of waiting for data from the API (for a streamed answer,
                                    between two pieces of it), or None for the SDK's default
        :param summarised_thinking: ask for a summary of the model's reasoning; otherwise the current models omit it
                                    (with streaming, the summary also keeps data flowing while the model reasons)
        """
        self.model = model
        self.effort = effort
        self._client = client_factory() if client_factory else None
        self._on_exchange = on_exchange
        self._timeout = timeout
        self._summarised_thinking = summarised_thinking
        self._lock = threading.Lock()
        self.usage = Usage()

    def send(self, system: list[str], user: str, max_tokens: int, output_config: dict[str, Any] | None = None,
             stream: bool = False, label: str = "", latex: bool = False,
             on_thinking: Callable[[str], None] | None = None) -> Any:
        """Send one request and return the response (the stop reason is checked by the caller).

        :param system:          the blocks of the system prompt; the last one is marked for prompt caching
        :param user:            the user message
        :param max_tokens:      the maximum length of the answer
        :param output_config:   e.g. the format of a structured answer; the effort is added here
        :param stream:          whether to stream the answer (required by the SDK for long answers)
        :param label:           passed to on_exchange, to identify the request
        :param latex:           passed to on_exchange
        :param on_thinking:     with stream, called with each piece of the model's reasoning as it arrives (only if
                                the reasoning is requested: see summarised_thinking)
        """
        if self._client is None:
            raise RuntimeError("No API client (dry-run mode)")

        config = dict(output_config or {})
        if self.effort:
            config["effort"] = self.effort
        blocks: list[dict[str, Any]] = [{"type": "text", "text": text} for text in system]
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": blocks,
            "messages": [{"role": "user", "content": user}],
        }
        if config:
            kwargs["output_config"] = config
        if self._summarised_thinking:
            kwargs["thinking"] = {"type": "adaptive", "display": "summarized"}
        if self._timeout:
            kwargs["timeout"] = self._timeout

        if stream:
            with self._client.messages.stream(**kwargs) as answer:
                if on_thinking:
                    for event in answer:
                        if getattr(event, "type", None) == "thinking" and event.thinking:
                            on_thinking(event.thinking)
                response = answer.get_final_message()
        else:
            response = self._client.messages.create(**kwargs)

        if self._on_exchange:
            self._on_exchange(label, user, response, "\n".join(system), latex)
        with self._lock:
            self.usage.add(response.usage)
        debug(f"Usage: {response.usage}")
        return response


def thinking_text(response: Any) -> str:
    """The text of the thinking blocks of a response (empty if the model's reasoning was omitted)."""
    return "\n\n".join(getattr(block, "thinking", "") or "" for block in response.content
                       if getattr(block, "type", None) == "thinking").strip()


def response_text(response: Any) -> str:
    """The text of a response (thinking blocks excluded)."""
    return "".join(block.text for block in response.content if getattr(block, "type", None) == "text")


def anthropic_client() -> Any:
    import anthropic                                # imported here, so that other commands work without it
    return anthropic.Anthropic()                    # reads ANTHROPIC_API_KEY


def is_local_model(model: str) -> bool:
    """Whether *model* runs locally with MLX: a Hugging Face id (e.g. Qwen/Qwen3-30B-A3B-MLX-4bit) or a folder, both
    with a '/' that the ids of the Claude models don't have."""
    return "/" in model


def local_client_factory(model: str) -> Callable[[], Any]:
    def factory() -> Any:
        from book_assistant.llm.MlxClient import MlxClient      # imported here: MLX exists only on Apple Silicon
        return MlxClient(model)
    return factory

# SPDX-FileCopyrightText: © 2026-present Fabius Dieciscudi
# SPDX-License-Identifier: MIT

# E.g.: PYTEST_ARGS='-k 086M'
PYTEST_ARGS=

# E.g.: GRAMMAR_OPTS='--runs 3' or GRAMMAR_OPTS='--no-cache'
GRAMMAR_OPTS=
# E.g.: LLMTASK_OPTS='--unit paragraph' or LLMTASK_OPTS='--verbose'
LLMTASK_OPTS=
# A cheap model for demo-grammarcheck and demo-llmtask; it comes after GRAMMAR_OPTS and LLMTASK_OPTS, so that it
# can't be overridden there.
DEMO_MODEL=claude-haiku-5-5

.PHONY: test test-voices test-new-voices demo-fx demo-positions demo-grammarcheck demo-grammarcheck-registers demo-llmtask

test:
	source $(VENV)/bin/activate && pytest -s $(PYTEST_ARGS)

test-voices:
	source $(VENV)/bin/activate && pytest -s test/test_voices.py::test_voice $(PYTEST_ARGS)

test-new-voices:
	source $(VENV)/bin/activate && pytest -s test/test_voices.py::test_voice --skip-rendered $(PYTEST_ARGS)

# The audio effects on the voices, to be listened to: what to expect in test/fx/README.md. macOS voices.
demo-fx:
	mkdir -p build/demo-fx
	./BookAssistant tts \
		test/fx/fx-demo-it.txt \
		$(patsubst %,--qwen3-clone-config %,$(sort $(VOICES))) \
		--voices-config test/fx/fx-demo-voices.conf \
		--language italian \
		--subtitles \
		--subtitle-speakers \
		--format FLAC \
		--output build/demo-fx/fx-demo-it.flac

# The positions of the voices in a dialogue, to be listened to in headphones.
demo-positions:
	mkdir -p build/demo-positions
	./BookAssistant tts \
		test/positions/positions-demo-it.txt \
		$(patsubst %,--qwen3-clone-config %,$(sort $(VOICES))) \
		--voices-config test/positions/positions-demo-voices.conf \
		--language italian \
		--subtitles \
		--subtitle-speakers \
		--format FLAC \
		--output build/demo-positions/positions-demo-it.flac

# Goals below require ANTHROPIC_API_KEY.

# Expected findings: test/grammarcheck/README.md
demo-grammarcheck:
	@echo "WARNING: By default this demo uses a poor and cheap model; pick e.g. Opus 5.5 for reasonable results."
	./BookAssistant grammarcheck \
		test/grammarcheck/grammarcheck-demo-it.txt \
		--cache build/demo-grammar-cache \
		$(GRAMMAR_OPTS) \
		--llm-model $(DEMO_MODEL)

demo-grammarcheck-2:
	@echo "WARNING: By default this demo uses a poor and cheap model; pick e.g. Opus 5.5 for reasonable results."
	./BookAssistant grammarcheck \
		test/llmtask/promessi-sposi-capitolo-1-it.txt \
		--cache build/demo-grammar-cache \
		$(GRAMMAR_OPTS) \
		--llm-model $(DEMO_MODEL)

# The same line said by three characters with different registers, described in a notes file.
# Expected findings: test/grammarcheck/README.md
demo-grammarcheck-3:
	./BookAssistant grammarcheck \
		test/grammarcheck/grammarcheck-demo-registers-it.txt \
		--prompt-file test/grammarcheck/grammarcheck-demo-registers-notes-it.md \
		--cache build/demo-grammar-cache \
		$(GRAMMAR_OPTS) \
		--llm-model claude-opus-5-5

# Requires ANTHROPIC_API_KEY. A summary of the first chapter of «I promessi sposi»: test/llmtask/README.md
demo-llmtask:
	./BookAssistant llmtask \
		test/llmtask/promessi-sposi-capitolo-1-it.txt \
		--prompt-file test/llmtask/riassunto-prompt-it.md \
		--cache build/demo-llmtask-cache \
		$(LLMTASK_OPTS) \
		--llm-model $(DEMO_MODEL)

include Makefile-py

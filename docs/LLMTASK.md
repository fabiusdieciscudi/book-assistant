# LLM Task

BookAssistant's `llmtask` command performs a **task described by the author** on a manuscript, using the Claude API: a summary, a list of the characters, a check of the timeline, a translation, anything that can be asked in a prompt. The task is written in one or more prompt files; the command sends the text, a whole file or one paragraph at a time, and prints the answers. What to do and how to answer is up to the prompt: the answer is free text.

It shares its infrastructure with [`grammarcheck`](GRAMMARCHECK.md): the input conventions, the local cache, the parallel requests, `--verbose`.

---

## Basic Usage

```bash
export ANTHROPIC_API_KEY=sk-ant-...
BookAssistant llmtask <path> --prompt-file task.md [--prompt-file notes.md] [--unit chapter|paragraph]
```

`<path>` can be a single `.txt` or `.tex` file, or a folder. When a folder is given, all `.txt` files in it (including subdirectories) are processed in alphabetical order; `.tex` files must be given one by one.

---

## Prerequisites

- An API key for the Claude API, in the `ANTHROPIC_API_KEY` environment variable (see [GRAMMARCHECK.md](GRAMMARCHECK.md#prerequisites)).

### Demo

`make demo-llmtask` asks a cheap model (`claude-haiku-5-5`) for a summary of the first chapter of *I promessi sposi* and for the list of its characters, with the line where each of them first appears: see `test/llmtask/README.md`. Extra options can be passed with `LLMTASK_OPTS`, e.g. `make demo-llmtask LLMTASK_OPTS='--unit paragraph'`, and another model with `DEMO_MODEL`.

---

## Prompt Files

At least one `--prompt-file` is required. The option can be repeated, and the files are joined in the order given, so that they can be organised as one likes: for instance, a file with the task and a file with the author's notes (the characters, the author's LaTeX commands…), the same notes that can be passed to `grammarcheck` (see [Author's Notes](GRAMMARCHECK.md#authors-notes)).

The prompt should say what to do and how to answer: the format of the answer, its language, its length. The tool adds only a short description of the text the model receives (see below).

---

## Units

- `--unit chapter` (the default) sends **each file whole** in a single request; with `--paragraphs`, only the selected paragraphs. It suits the tasks that need the whole text: summaries, characters, consistency of the plot or of the narrative tense.
- `--unit paragraph` sends **each paragraph** in a separate request, with the previous paragraphs as context (`--context-paragraphs`, default 1), like `grammarcheck`. It suits the tasks that work on single paragraphs: rephrasing, translating, commenting on the style. Requests are sent in parallel (`--llm-parallel`).

---

## What the Model Receives

The **system prompt** is made of two blocks: a short description of the text, written by the tool in English, then the prompt files. The description says:

- whether the request contains a whole file or a paragraph; in the latter case, that the CONTEXT paragraphs are for reference only and the task applies to the TARGET paragraph alone, and that, **if there is nothing to say about the paragraph, the answer must be empty** (empty answers are not printed);
- that each paragraph is preceded by the number of its first line in the file, in square brackets (`[12]`), to be used to refer to passages;
- for `.txt` files, that the first line is the title and that every other non-empty line is a paragraph;
- for `.tex` files, that a paragraph is a group of consecutive non-empty lines numbered consecutively, that comments start with `%`, and that quotations must keep the markup.

The **user message** contains the text, with each paragraph preceded by its line number. Unlike `grammarcheck`:

- in `.txt` files the first line (the title) is sent too;
- with `--unit chapter`, the message starts with the name of the file (`FILE: 03. Il castello.tex`).

As in `grammarcheck`, there is no conversation: every request carries the whole system prompt, and the second block is marked for prompt caching, so that the following requests pay it at a fraction of the price.

Answers on a whole chapter can be long: requests are **streamed**, as the SDK requires for long answers, and an answer can take up to 64,000 tokens. An answer that reaches the limit is printed with a warning and a `[truncated]` line, and it is not cached.

The current models reason before answering, and by default they don't return their reasoning: while the model reasons, a streamed answer may send no data for a long time, and the SDK gives up after 300 seconds without data. With a long task, such as the translation of a whole chapter, the reasoning can last longer. So `llmtask` asks for a **summary of the reasoning**, which is streamed while the model reasons (it isn't printed, unless `--verbose-thinking` or `--verbose` is given), and allows 1200 seconds without data; `--timeout` changes this limit.

---

## Output

The answers are printed to stdout (or to the file given with `--output`), in the order of the text.

With `--unit chapter` and a single file, the answer is printed **as it is, without a header**, so that it can be redirected to a file (for instance, a translation of the chapter):

```bash
BookAssistant llmtask "31. La città di Dio.tex" --prompt-file english-translation.md > "en/31. La città di Dio.tex"
```

Otherwise (a folder, or `--unit paragraph`) each answer comes after a header with the name of the file and, if only part of it was sent, the lines; empty answers to single paragraphs are not printed:

```
cap01.txt:
<the answer to the whole file>

cap02.txt[12-30]:
<the answer to the paragraphs from line 12 to line 30 (--paragraphs 12-30)>

cap03.txt[14]:
<the answer to the paragraph at line 14 (--unit paragraph)>
```

At the end, a summary on stderr: the number of answers, how many came from the cache, how many failed or were truncated, and the tokens used. If any request failed, the command ends with an error and a non-zero exit status, so that `make` stops.

### Local Cache

The answers are saved in a cache folder, under a hash of everything that can change them: the system prompt (the description of the text and the prompt files), the message (the text and its context), the model and the effort. A request is sent again only if one of these changes; going back to a task already performed finds its answers again.

The default folder is `.llmtask-cache` next to the input, separate from the cache of `grammarcheck`. `--no-cache` neither reads nor writes the cache; deleting the folder empties it.

### Verbose Mode

`--verbose-thinking` shows the summary of the model's reasoning on stderr, **as it arrives**, in green on a terminal, after a header with the name of the file (and the line, with `--unit paragraph`). Requests are sent one at a time, so that the reasoning of different requests doesn't mix.

`--verbose` implies `--verbose-thinking` and also shows the exchanges with the model, as in [`grammarcheck`](GRAMMARCHECK.md#verbose-mode): the system prompt once for each kind of file, then, when each answer has arrived, the message sent and the answer, with the stop reason and the token usage (the reasoning, already shown, is not repeated).

---

## Options

| Option                       | Description                                                                                       |
|------------------------------|---------------------------------------------------------------------------------------------------|
| `--prompt-file <file>`       | The task, and any notes of the author. Required; can be repeated, the files are joined in order. |
| `--unit <unit>`              | `chapter`: each file whole, in one request; `paragraph`: each paragraph separately (default: `chapter`). |
| `--paragraphs <from-to>`     | Only the paragraphs with a line in this range: `12-30`, `12-`, `-30` or `12`. With `--unit paragraph`, the paragraphs before the range are still used as context. |
| `--context-paragraphs <n>`   | With `--unit paragraph`, previous paragraphs sent as context (default: 1).                       |
| `--llm-model <model>`        | Claude model (default: `claude-sonnet-5-5`), or a local model: a Hugging Face id or a folder (see [Local models](GRAMMARCHECK.md#local-models)). |
| `--llm-effort <level>`       | Effort level: `low`, `medium`, `high`, `xhigh`, `max` (default: the model's default). Ignored by local models. |
| `--llm-parallel <n>`         | Concurrent requests (default: 4). Local models: always 1.                                         |
| `--max-requests <n>`         | For debugging: send at most n requests in all, then stop; the paragraphs that follow, cached ones included, are not processed. |
| `--cache <folder>`           | Cache folder (default: `.llmtask-cache` next to the input).                                      |
| `--no-cache`                 | Neither read nor write the cache.                                                                 |
| `--verbose`                  | Show the prompts and the responses as they are exchanged; requests are sent one at a time.        |
| `--verbose-thinking`         | Show the summary of the model's reasoning on stderr as it arrives; requests are sent one at a time (implied by `--verbose`). |
| `--timeout <seconds>`        | Maximum seconds without data from the API while an answer is streamed (default: 1200).            |
| `--output <file>`            | Write the answers to this file instead of stdout.                                                 |
| `--dry-run`                  | Show how many requests would be sent, without calling the API (no API key needed).                |
| `--debug`                    | Enable verbose logging, including the system prompt and the token usage of each request.         |

All the options except `--unit` and `--timeout` are shared with `grammarcheck`; `--timeout` is a global option, whose meaning and default depend on the command.

---

## Notes

- Changing a prompt file, the model or the effort invalidates the cache; so does editing the text that is sent (with `--unit paragraph`, the paragraph or its context).
- Requests that fail (e.g. network errors or timeouts) are reported as errors and counted as `failed`, and the command ends with a non-zero exit status; they are not cached, so the next run sends them again. So are the requests that the model declines (stop reason `refusal`): see the note on safety classifiers in the [README](../README.md#grammarcheck).
- The model sees only what is sent: with `--unit paragraph`, a paragraph and its context; with `--unit chapter`, one file. Tasks that need more than one chapter are not supported yet.

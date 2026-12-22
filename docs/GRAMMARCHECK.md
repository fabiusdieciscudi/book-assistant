# Grammar Checker

BookAssistant's `grammarcheck` command checks each paragraph of a manuscript against a **closed list of grammar rules**, using the Claude API. It reports only violations of the listed rules, each with the id of the rule, so that the same text checked with the same rules always gets the same kind of answer, and nothing outside the rules is reported.

---

## Basic Usage

```bash
export ANTHROPIC_API_KEY=sk-ant-...
BookAssistant grammarcheck <path>
```

The built-in Italian rules are always used, unless `--no-builtin-rules` is given; `--rules` adds more.

`<path>` can be a single `.txt` or `.tex` file, or a folder. When a folder is given, all `.txt` files in it (including subdirectories) are processed in alphabetical order; `.tex` files must be given one by one.

---

## Prerequisites

- An API key for the Claude API, created in the [Claude Console](https://platform.claude.com/), in the `ANTHROPIC_API_KEY` environment variable. API usage is billed separately from Claude subscriptions; Max and Team plans include monthly API credits that can be linked to a Console organization.

### Local models

On Apple Silicon Macs, a model can run locally with MLX, with no API key: `--llm-model` with a `/` is a local model, given by its Hugging Face id (downloaded on first use) or by a folder.

```bash
BookAssistant grammarcheck <path> --llm-model Qwen/Qwen3-30B-A3B-MLX-4bit
```

The model is loaded at every run and answers one request at a time. The JSON schema of `grammarcheck` is enforced token by token, and the model's reasoning is turned off for it; with `llmtask` the reasoning, if the model has one, is kept. The sampling parameters come from the model's `generation_config.json`.

### Demo

`make demo-grammar-check` checks `../test/grammarcheck/grammarcheck-demo-it.txt`, a short text with one known violation or one trap per paragraph, with a cheap model (`claude-haiku-5-5`). The expected findings are listed in `test/grammarcheck/README.md`. Extra options can be passed with `GRAMMAR_OPTS`, e.g. `make demo-grammar-check GRAMMAR_OPTS='--repeat 3'`.

`make demo-grammar-check-registers` checks the same line said by three characters with different registers, described in a notes file passed with `--prompt-file`: the findings are the same, their explanations should differ.

---

## Input Conventions

The format is recognised from the extension. Each paragraph is checked separately.

### Text files (`.txt`)

- The **first line** of each file is the chapter title and is not checked.
- Every other non-empty line is a **paragraph**: each paragraph is on a single line of the source, so a paragraph is identified by the number of its line.

### LaTeX files (`.tex`)

- A **paragraph** is a group of consecutive non-empty lines, up to an empty line, and is identified by the numbers of its lines. Groups made only of comments are skipped.
- Indentation and multiple spaces are not significant: each line is stripped and its multiple spaces are collapsed into one before checking.
- The first line is not treated as a title.
- The prompt tells the model that the text is LaTeX source: it checks only the prose and ignores commands, environments, mathematics and comments, but it checks the prose arguments of commands such as `\emph` or `\footnote`. Commands defined by the author can be explained to the model with `--prompt-file` (see below).
- A finding shows the line of the source where its excerpt starts, and the sentence that contains it. Sentence boundaries take LaTeX into account: a sentence may end with the `}` of an argument after its punctuation (`\sjm{…?}`), and the next one may start with a command (`\sjm{…`). The boundaries are found by the code, not by the model: a command of the author's that stands for punctuation (e.g. one for the ellipsis) is not recognised as the end of a sentence.

---

## Rules Files

A rules file is a YAML document. Schema keys and the values interpreted by the code are in English; rule ids, areas and contents are in the language of the rules. The built-in rules (73 rules for Italian, with their sources in the header of the file) are in `src/book_assistant/grammarchecker/rules/grammarcheck-it.yaml`: they are always used, unless `--no-builtin-rules` is given. To change some of them, put the changed rules, with the same ids, in a file of yours and pass it with `--rules`; to replace them all, copy the file, change it and pass it with `--rules` together with `--no-builtin-rules`.

```yaml
language: it                  # ISO 639-1 code of the rules' language

rules:
  - id: CONG-03               # unique id; the prefix is the area
    area: congiuntivo         # grammatical area (language-specific, informative)
    level: error              # error | warning | note
    enabled: true             # default state (optional, default: true)
    scope: sentence           # sentence | paragraph
    title: Verbi di volontà, richiesta, permesso, divieto
    rule: >
      Le completive con «che» rette dai verbi elencati vogliono il congiuntivo.
    lexicon: [volere, desiderare, …]                  # optional: closed list the rule applies to
    exceptions:                                       # optional: cases NOT to report
      - "«sperare» ammette anche il futuro indicativo."
    examples:                                         # optional
      incorrect:
        - {text: "Voglio che vieni subito.", correction: "Voglio che venga subito."}
      correct: [...]
      false_positives: [...]                          # look wrong, but are not
    source: "Della Valle, Patota, 2011"               # optional, informative
```

| Level     | Meaning                                                                              |
|-----------|--------------------------------------------------------------------------------------|
| `error`   | Contrary to the norm of standard written language.                                   |
| `warning` | Grey zone: common in everyday usage, discouraged in careful writing.                 |
| `note`    | Register variant: reported, the author decides.                                      |

Rules with scope `paragraph` (e.g. the antecedent of a pronoun, the narrative tense) can use the context paragraphs, see `--context-paragraphs`.

`--rules` adds rules files to the built-in rules, and can be repeated; `--no-builtin-rules` excludes the built-in rules (then at least one `--rules` is needed). All the files must declare the same language: with the built-in rules, Italian. A rule whose id was already defined in a previous file **replaces** that rule, in the same position, and a message is logged: this way a built-in rule can be changed without copying the whole file. Within a single file, a duplicated id is an error. `area` and `source` are not sent to the model.

---

## Choosing the Rules

The active rules are computed in this order, later steps winning over earlier ones:

1. the `enabled` field of each rule;
2. the `--rule-settings` files, line by line;
3. `--enable-rule` and `--disable-rule`, in the order they are given;
4. finally, rules less severe than `--min-level` are dropped.

A rule settings file records the author's decisions for a book, so that a grey zone accepted once is not reported again:

```
# my-novel.rules
PRON-03: on        # this book uses egli/ella
CONG-04: off       # the indicative after "credere" is accepted
IPOT-*:  off       # wildcards are allowed
```

Values are `on`/`off` (also `true`/`false`, `yes`/`no`). Patterns are ids or shell-style wildcards; a pattern that matches no rule produces a warning.

---

## Author's Notes

`--prompt-file <file>` appends the content of a text file to the prompt, after the rules, under the heading *NOTES FROM THE AUTHOR*. It can be repeated. It serves to explain the author's conventions, for instance what their own LaTeX commands mean, so that the model treats their arguments correctly. The notes are part of the prompt: changing them sends all the paragraphs again (see *Local Cache*).

What the notes may contain:

- **What the text is.** The model sees one paragraph at a time and doesn't know, for instance, that the text is a novel, nor that its dialogue may be deliberately colloquial or incorrect.
- **The meaning of the author's commands**, and which of their arguments are prose to be checked and which are not (names, indications for a text-to-speech engine, labels…). Commands with descriptive English names are usually understood without explanation; commands that produce text inside a sentence (names of characters or places, abbreviations…) are worth listing, with what they are grammatically (e.g. the gender of a character, for agreement; a city, which wants *a* rather than *in*).
- **The characters**: their gender and the register in which they speak.

Notes can be split into a fixed file, written by hand, and a file generated from the sources, so that it never gets out of date. 

---

## How It Works

Each paragraph is sent in a **separate, independent request**: the rules in the system prompt, the previous paragraphs (as context, never checked) and the paragraph in the user message. The model answers with JSON that must follow a schema in which the rule id is restricted to the active rules. Requests don't depend on each other, so a paragraph gets the same check whatever precedes it in the run, and requests are sent in parallel.

The model is instructed to apply each rule only to the constructions it describes, never by analogy, and to propose corrections that preserve the meaning exactly: the same participants with the same roles, the same events and time relations. When a fix needs a different construction, it should turn an implicit clause into an explicit one rather than rewrite the sentence.

The model is told that **a false positive is much better than a missed violation**: it must report every possible violation of a rule, even when the construction is common or accepted in everyday usage, because the author reviews each finding and the level of the rule says how serious it is.

For each finding the model writes, in this order, the explanation, a consistency check (`violation_confirmed`) and only then the corrections. The check is false only when the model's own explanation concludes that there is no violation, or that an exception applies; it is not a threshold of certainty. Unconfirmed findings are hidden, counted in the summary (`… 2 unconfirmed`) and shown, marked `[unconfirmed]`, with `--show-unconfirmed`. They are cached like the others, so the option needs no new requests.

The rules are serialised in exactly the same way in every request, so that the API caches them (*prompt caching*): after the first request, they are billed at a fraction of the normal input price.

### Local Cache

The findings of each paragraph are saved in a cache folder, under a hash of everything that can change the answer: paragraph, context, active rules, model, effort and the version of the prompt. A paragraph is sent again only if one of these changes: a chapter that has been checked stays checked until it is edited, and it is not paid for twice.

The default folder is `.grammarcheck-cache` in the folder being checked (or next to the file being checked). If the manuscript is under version control, add it to `.gitignore`. `--no-cache` neither reads nor writes the cache; deleting the folder empties it.

---

## Output

Findings are printed to stdout, ordered by their position in the paragraph. Each finding shows the whole sentence that contains it, with the text to be corrected in red; then one numbered line for each alternative correction (up to `--corrections`, default 5, the best first), with the same sentence and the correction in purple; then the explanation, in orange:

```
cap03.txt[42] SUB-09 warning Arrivati alla stazione, Marco propose a Lucia un caffè.
    1 → Quando furono arrivati alla stazione, Marco propose a Lucia un caffè.
    2 → Poiché erano arrivati alla stazione, Marco propose a Lucia un caffè.
    3 → Appena furono arrivati alla stazione, Marco propose a Lucia un caffè.
    Il participio si riferisce a Marco e Lucia, il soggetto della reggente è solo Marco.

cap03.txt[57] PRON-01 warning Ho incontrato Maria e gli ho detto tutto.
    1 → Ho incontrato Maria e le ho detto tutto.
    Il pronome si riferisce a Maria: nello scritto sorvegliato il dativo femminile è «le».
```

The model is asked for alternatives that differ in a meaningful way, and to give fewer than requested rather than pad the list; duplicated alternatives, and those identical to the original, are discarded.

Findings are separated by a blank line.

With `--output <file>` the findings are written to that file instead of stdout (the summary still goes to stderr).

On a terminal the level is coloured too: red for `error`, yellow for `warning`, cyan for `note`. When stdout is not a terminal (e.g. redirected to a file), colours are omitted and the changed text is wrapped in `{braces}`. If the excerpt quoted by the model is not found verbatim in the paragraph, the excerpt and the corrections alone are shown, the excerpt followed by `(?)`.

Findings with no correction left after this (the model quoted text that it found correct) are discarded.

A summary per file, a total and the token usage are written to stderr:

```
cap03.txt: 1 error, 1 warning, 0 note — 38 paragraphs (31 from cache)
Total: 1 error, 1 warning, 0 note — 38 paragraphs (31 from cache)
Requests: 7 — tokens: input 2310, cache write 5120, cache read 30720, output 1890
```

With `--report <file>` the findings are also written in JSON Lines format, one per line, with the fields `file`, `line`, `rule_id`, `level`, `sentence`, `corrected_sentences` (a list), `excerpt`, `corrections` (a list), `explanation`, `excerpt_found`, `confirmed`, `cached`, `hits` and `runs` (in how many of the accumulated runs the finding was reported).

### Verbose Mode

`--verbose` shows on stderr the exchanges with the model as they happen: the system prompt (once for each kind of file), then for each request the message sent (context and paragraph) and the raw response, with the stop reason and the token usage; paragraphs taken from the cache are reported as such. The system prompt is printed once only to keep the output readable: there is no conversation, and every request carries the whole system prompt again. A line at the top of each request recalls it, with its length and what the server's prompt cache did with it: *stored* (the first request, or the first after five minutes without requests, or after a change of the rules or of the notes), *reused* (the following ones: the prompt is still sent, but the server doesn't process it again and its tokens cost a fraction of the normal price) or *not cached*. The local cache of the findings (see above) is a different thing: a paragraph found there isn't sent at all. On a terminal, what is sent to the model (system prompt and requests) is in blue and the responses are in green; the headers that separate the exchanges keep the default colour. In this mode the requests are sent one at a time, whatever `--llm-parallel` says, so that the exchanges appear in order. The model is asked for a summary of its reasoning, shown in the response.

`--verbose-thinking` shows only the summary of the model's reasoning for each paragraph, on stderr, when its answer arrives (requests are not streamed: unlike `llmtask`, the reasoning is not shown as it arrives, and requests are still sent in parallel); it is implied by `--verbose`. Without either option the reasoning is not requested (the current models don't return it by default), so the requests are the same as before.

### Accumulated Runs

The model doesn't always give the same answer for the same paragraph: borderline cases may be reported in one run and not in another. `--runs <n>` makes sure that at least *n* runs have been accumulated for each paragraph and reports the **union** of their findings, so that a finding is missed only if every run misses it. Each finding shows in how many runs it was reported:

```
cap03.txt[31] [2/3] SUB-02 error   Poi, osservando l'uscio spalancato sulla campagna, le vennero in mente…
```

Runs are accumulated in the cache, which is never emptied by this option: if a paragraph has one run in the cache and `--runs 3` is given, only two requests are sent, and their findings are merged with the cached ones. Running again with `--runs 3` (or less) sends nothing. Findings are the same when they have the same rule and excerpt; their alternative corrections are merged, and a finding is confirmed if any run confirmed it. Entries written before this option existed count as one run.

### Consistency Test

`--repeat <n>` sends each paragraph *n* times (without cache), showing the progress request by request (`cap03.txt: request 7/15 — cap03.txt[42] run 2/5`), and compares the results: two runs agree when they report the same rules on the same excerpts, whatever the wording of the corrections and of the explanations. When they differ, a warning is printed and each distinct result is shown with how many times it occurred:

```
WARNING: cap03.txt[42]: inconsistent results over 5 runs (2 variants)
cap03.txt[42] [variant 1: 4/5] CONG-04 warning Poi aggiunse: «Credo che ha ragione».
    1 → Poi aggiunse: «Credo che abbia ragione».
    …

cap03.txt[42] [variant 2: 1/5] no findings
```

---

## Options

| Option                       | Description                                                                                       |
|------------------------------|---------------------------------------------------------------------------------------------------|
| `--rules <file>`             | YAML rules file, added to the built-in rules; a rule with the same id replaces the previous one. Can be repeated. |
| `--no-builtin-rules`         | Don't use the built-in rules.                                                                     |
| `--prompt-file <file>`       | Text appended to the prompt, after the rules (e.g. to explain the author's LaTeX commands). Can be repeated. |
| `--rule-settings <file>`     | Rule settings file (`ID: on\|off` lines). Can be repeated.                                        |
| `--enable-rule <id>`         | Enable rules: an id, a wildcard (`CONG-*`) or a comma-separated list. Can be repeated.            |
| `--disable-rule <id>`        | Disable rules, as above. Can be repeated.                                                         |
| `--min-level <level>`        | Least severe level to check: `error`, `warning` or `note` (default: `note`).                      |
| `--paragraphs <from-to>`     | Only check the paragraphs with a line in this range: `12-30`, `12-`, `-30` or `12`. In a `.txt` file each paragraph is on its own line; in a `.tex` file a paragraph is selected if any of its lines is in the range. The paragraphs before the range are still used as context. |
| `--context-paragraphs <n>`   | Previous paragraphs sent as context (default: 1).                                                 |
| `--corrections <n>`          | Maximum alternative corrections for each finding (default: 5).                                   |
| `--llm-model <model>`        | Claude model (default: `claude-sonnet-5-5`), or a local model: a Hugging Face id or a folder (see [Local models](GRAMMARCHECK.md#local-models)). |
| `--llm-effort <level>`       | Effort level: `low`, `medium`, `high`, `xhigh`, `max` (default: the model's default). Ignored by local models. |
| `--llm-parallel <n>`         | Concurrent requests (default: 4). Local models: always 1.                                         |
| `--show-unconfirmed`         | Also show the findings that the model itself found not to be violations, marked `[unconfirmed]`. |
| `--report <file>`            | Also write the findings to this JSON Lines file (overwritten).                                    |
| `--max-requests <n>`         | For debugging: send at most n requests in all, then stop; the paragraphs that follow, cached ones included, are not processed. |
| `--cache <folder>`           | Cache folder (default: `.grammarcheck-cache` next to the input).                                 |
| `--no-cache`                 | Neither read nor write the cache.                                                                 |
| `--runs <n>`                 | Accumulate at least *n* runs for each paragraph, adding to the cache, and report the union of their findings (default: 1). |
| `--verbose`                  | Show the prompts and the responses as they are exchanged; requests are sent one at a time.        |
| `--verbose-thinking`         | Show only the summary of the model's reasoning for each paragraph, on stderr (implied by `--verbose`). |
| `--timeout <seconds>`        | Maximum seconds of waiting for the answer to each request (default: the SDK's, 600).              |
| `--output <file>`            | Write the findings to this file instead of stdout.                                                |
| `--repeat <n>`               | Send each paragraph *n* times and report inconsistent results (implies `--no-cache`; can't be combined with `--runs`).             |
| `--dry-run`                  | Show the active rules and how many paragraphs would be sent, without calling the API (no API key needed). |
| `--debug`                    | Enable verbose logging, including the system prompt and the token usage of each request.         |

`--prompt-file`, `--paragraphs`, `--context-paragraphs`, `--llm-model`, `--llm-effort`, `--llm-parallel`, `--max-requests`, `--cache`, `--no-cache`, `--verbose` and `--verbose-thinking` are shared with [`llmtask`](LLMTASK.md), which performs a task described in a prompt on the same files.

---

## Notes

- The checker is an aid: the model can miss violations or report false ones, and the final judgement is the author's.
- Changing the rules, the active rules, the author's notes, the model, the effort or `--corrections` invalidates the cache for the affected paragraphs; so does editing a paragraph or the paragraphs used as its context.
- Requests that fail (e.g. network errors) are reported as errors and counted as `failed`; they are not cached, so the next run sends them again.

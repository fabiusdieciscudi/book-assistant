# Spell Checker

BookAssistant's `spellcheck` command scans `.txt` files for spelling errors and typos using [LanguageTool](https://languagetool.org/). 
It supports multilingual documents, letting you annotate passages with language tags so each section is checked against the right language.

---

## Basic Usage

```bash
BookAssistant spellcheck <path>
```

`<path>` can be a single `.txt` file or a folder. When a folder is given, all `.txt` files in it (including subdirectories) are processed in alphabetical order.

---

## Supported Languages

Tag any passage with `@<language>` to switch the active language for everything that follows. The tag must appear as a standalone word, separated by whitespace on both sides: it runs from the `@` to the next whitespace, so `@english's` is an unsupported language, while in `(@english` the `@` is not at the start of a word and it is just text. For a genitive after a tag, add a space: `@english 's car`.

| Tag           | Language                    |
|---------------|-----------------------------|
| `@catalan`    | Catalan                     |
| `@dutch`      | Dutch                       |
| `@english`    | English (default)           |
| `@french`     | French                      |
| `@german`     | German                      |
| `@irish`      | Irish                       |
| `@italian`    | Italian                     |
| `@latin`      | Latin (custom dictionaries) |
| `@portuguese` | Portuguese                  |
| `@spanish`    | Spanish                     |
| `@swedish`    | Swedish                     |
| `@turkish`    | Turkish                     |

Each file starts in the language given with `--language`, which takes the names in the table above without the `@` (default: **English**). A tag with an unsupported language, or a bare `@` with no name, is reported as an error, and the language doesn't change.

```bash
BookAssistant spellcheck my_novel/ --language italian
```

### Example

```
Nel mezzo del cammin di nostra vita 
@english In the middle of the journey of our life
@italian mi ritrovai per una selva oscura
```

With `--language italian`, the first and third line are checked as Italian, the second as English. Without it, the first line is checked as English.

---

## Custom Dictionaries

You can provide one or more custom dictionary files to suppress false positives for domain-specific words, proper nouns, or other known terms.

```bash
BookAssistant spellcheck <path> --dict my_dictionary.txt
BookAssistant spellcheck <path> --dict base.txt --dict extra.txt
```

### Dictionary File Format

A dictionary file is a plain UTF-8 text file. A `#` starts a comment, which goes on to the end of the line: it can fill the line, or follow a word or a section. Words are grouped under language sections declared with `@<language>`:

```
# My custom dictionary

@italian
Bolgheri          # place names
Calafuria
brontidi
calette
camenèrio

@french
Bessillon
Boscodon
Brégançon
inforçable
patou
```

- Each `@language` line starts a new section; all words below it belong to that language until the next `@language` tag.
- Words before the first `@language` line belong to the language given with `--language` (default: English).
- One word per line.
- The language name must match the supported language names in the table above. An unsupported language, or a bare `@` with no name, is reported as an error, naming the dictionary file and the line; the words in that section are ignored.

### Latin

LanguageTool doesn't support Latin, so Latin passages are checked against the `@latin` sections of the custom dictionaries only: every word that isn't there is reported, with the category `NOT_IN_DICTIONARY`. A word is a run of letters: numbers and punctuation are not checked, and a hyphenated word is checked as two words. A word with a capital initial is also accepted when the dictionary has it with a lowercase initial (a capital at the start of a sentence), but not the other way round.

---

## Output

Errors are printed to the console in the format:

```
filename.txt[line]: 'language' 'misspelled_word' CATEGORY
```

For example:

```
chapter01.txt[42]: 'italian' 'aquisto' TYPOS
```

Progress is shown inline as each line is processed:

```
chapter01.txt[1/312]
```

---

## Options

| Option          | Description                                                                               |
|-----------------|-------------------------------------------------------------------------------------------|
| `--language <l>`| Language at the start of each file, before any `@language` tag (default: `english`).      |
| `--dict <file>` | Load a custom dictionary file. Can be repeated to load multiple files.                    |
| `--timeout <s>` | Max. seconds LanguageTool may spend checking a single chunk of text (default: 10).        |
| `--debug`       | Enable verbose logging.                                                                   |

---

## Notes

- Curly apostrophes (`'`) are normalised to straight apostrophes (`'`) before checking.
- The text between the tags is checked as written, punctuation included, so that LanguageTool sees whole sentences.

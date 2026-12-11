# llmtask demo

`promessi-sposi-capitolo-1-it.txt` is the first chapter of *I promessi sposi* by Alessandro Manzoni (definitive
edition, 1840), in the public domain, in the format of the plain text files of BookAssistant: the title on the first
line, then one paragraph per line. The text comes from Wikisource
(<https://it.wikisource.org/wiki/I_promessi_sposi_(1840)/Capitolo_I>); only the leftovers of the page layout were
fixed: the decorated initial, the paragraphs split at the end of a page, a straight quote.

`riassunto-prompt-it.md` asks for a summary and the list of the characters, with the line where each of them first
appears. Run it with:

```bash
make demo-llmtask                                  # cheap model, cached in build/demo-llmtask-cache
make demo-llmtask LLMTASK_OPTS='--no-cache --verbose'
make demo-llmtask DEMO_MODEL=claude-opus-5-5       # a better model
```

The answer is free text, so there is no expected output to compare with. It should mention don Abbondio, the two
bravi, don Rodrigo (who only sends his greetings), Renzo and Lucia (only named) and Perpetua.

# grammarcheck demo

`grammarcheck-demo-it.txt` contains one known violation, or one trap, per paragraph. Run it with:

```bash
make demo-grammar-check                          # cheap model, cached in build/demo-grammar-cache
make demo-grammar-check GRAMMAR_OPTS='--no-cache'
make demo-grammar-check GRAMMAR_OPTS='--repeat 3'
```

Expected findings with the built-in rules (the first line is the title and is not checked):

| Line | Expected                                                      |
|------|---------------------------------------------------------------|
| 2    | CONG-01 error (*era* → *fosse*)                               |
| 3    | PRON-01 warning (*gli* → *le*)                                |
| 4    | CONG-03 error (*restavamo* → *restassimo*)                    |
| 5    | IPOT-01 error (*avrei saputo* → *avessi saputo*)              |
| 6    | CONG-02 error (*fosse arrivato* → indicative)                 |
| 7    | CONS-02 error (*passerebbe* → *sarebbe passato*)              |
| 8    | ACC-03 error (*lasciato* → *lasciate*)                        |
| 9    | SUB-01 error (*che gli* → *a cui*); not PRON-01 as well       |
| 10   | SUB-02 error (gerund with a different subject)                |
| 11   | nothing (traps: *è evidente che*, *spero che… arriveremo*, causal *perché*) |
| 12   | nothing (interrogative *se* with the conditional)             |
| 13   | LESS-01 warning                                               |
| 14   | CONG-04 warning                                               |
| 15   | nothing (agreement *a senso*, accepted)                       |
| 16   | CONS-03 warning (*scorre* → *scorreva*)                       |
| 17   | PRON-02 note                                                  |

## Registers

`grammarcheck-demo-registers-it.txt` contains the same line said by three characters, whose registers are described in
`grammarcheck-demo-registers-notes-it.md`: Alberto and Benedetto are very cultivated, Carlo speaks colloquially. Run it
with:

```bash
make demo-grammar-check-registers
make demo-grammar-check-registers DEMO_GRAMMAR_MODEL=claude-opus-5-5
```

The line contains four constructions covered by the rules:

| Construction              | Rule    | Level   |
|---------------------------|---------|---------|
| *a me mi*                 | PRON-05 | note    |
| *mi sembra che è*         | CONG-04 | warning |
| *ma però*                 | LESS-02 | note    |
| *se lo sapevo prendevo*   | IPOT-02 | warning |

Expected: all four are reported for each of the three characters (lines 3, 4 and 5), since a false positive is better
than a missed violation, and the level is the rule's. What should change is the explanation: for Carlo, a choice of
register, plausibly intentional; for Alberto and Benedetto, at odds with how they speak, hence probably an error.
Line 2 has no dialogue and nothing to report.

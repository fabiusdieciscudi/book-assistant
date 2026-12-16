# Audio effects demo

`fx-demo-it.txt` tries the audio effects on the voices, described in *Audio effects* in [docs/TTS.md](../../docs/TTS.md):
the narrator announces each test, then the same sentence is said without and with the effect. The voices are in
`fx-demo-voices.conf`. Run it with:

```bash
make demo-fx
```

It writes `build/demo-fx/fx-demo-it.flac`, with a chapter for each test and for each line to compare.

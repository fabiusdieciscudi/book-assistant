# Speaker positions demo

`positions-demo-it.txt` tries the positions of the voices in a dialogue, described in *Speaker positions* in
[docs/TTS.md](../../docs/TTS.md): the narrator announces each test, and the people move. The voices are in
`positions-demo-voices.conf`. Run it with:

```bash
make demo-positions
```

It writes `build/demo-positions/positions-demo-it.flac`, with a chapter for each test.

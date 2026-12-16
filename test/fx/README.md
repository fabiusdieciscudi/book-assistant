# Audio effects demo

`fx-demo-it.txt` tries the audio effects on the voices (see *Audio effects* in [docs/TTS.md](../../docs/TTS.md)): the
narrator announces each test, then the same sentence is usually said first without effects, then with them. The voices
are in `fx-demo-voices.conf`: macOS voices (`Siri`, `Federica (Premium)`, `Luca (Enhanced)`), which are fast and the same
at every run, so that only the effects change; replace them there if they aren't installed. Run it with:

```bash
make demo-fx
```

It writes `build/demo-fx/fx-demo-it.wav`, and `build/demo-fx/fx-demo-it-labels.txt` with the position of each line:
in Audacity, *File ▸ Import ▸ Labels…* shows the lines over the waveform, so that each test can be found and compared.

What to listen for:

| Lines   | Test                                   | Expected                                                                 |
|---------|----------------------------------------|--------------------------------------------------------------------------|
| 4–5     | `[Claire, telefono]`                   | The second line through a phone: thinner, no deep tones, a bit of grit.  |
| 7–8     | `phone`, `TÉLÉPHONE`                   | The same as line 5: English and French names, case and accents don't matter. |
| 11–12   | `ricetrasmittente`                     | Narrower and much more distorted than the phone, with hiss, and a squelch at the start and at the end. |
| 15–20   | `eco1`, `eco2`, `eco3`                 | Repetitions closer and fewer with 1, farther apart and longer with 3; each fades out in the pause that follows. |
| 23      | `eco`                                  | The same as line 18 (`eco2`).                                            |
| 26–31   | `riverbero1`, `riverbero2`, `riverbero3` | Room, hall, church: the tail gets longer and louder, and fades out in the pause. |
| 34–35   | `riverbero3` with no pause after       | The church tail goes on under the narrator's line 35: tails don't make the audio longer. |
| 38      | `radio+eco1`                           | The echo repeats the radio sound, squelches included.                    |
| 41      | `eco1+radio`                           | The repetitions are distorted too, and the only closing squelch comes after the echo. |
| 44      | `Centralino` (`fx=telefono` in the config) | On the phone, without anything in the line.                          |
| 46      | `Pilota` (`fx=radio+eco1` in the config) | Radio with a light echo, without anything in the line.                 |
| 48      | `[Pilota, riverbero3]`                 | The pilot's radio and echo, then the church reverb: the effects of the line come after those of the config. |
| 51      | `[Honorat, telefono]` with an `Honorat.telefono` variant | Not a phone: a slower radio, as in the variant, which wins over the effect. |
| 54      | `[Claire, eco4]`                       | No effect: there's no level 4. The log shows a warning for line 54 (also with `--dry-run`). |
| 57–62   | `altra stanza1`, `altra stanza2`, `altra stanza3` | From another room, with the door open, ajar, closed: each level quieter and more muffled; no reverb. |
| 65      | `altra stanza`                         | The same as line 58 (`altra stanza1`).                                   |

The log shows, at each change of speaker, the effects applied, e.g. `instruct: eco1+radio (as effect), params: fx=echo1+radio`.

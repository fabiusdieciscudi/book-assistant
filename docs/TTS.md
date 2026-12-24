# Text-to-Speech (TTS)

BookAssistant's `tts` command converts `.txt` files into audio, supporting multiple voices, multi-speaker narration, voice instructions, and word-level pronunciation patches.

---

## Basic Usage

```bash
python BookAssistant.py tts <path> --output <file.wav>
```

`<path>` can be a single `.txt` file or a folder. When a folder is given, all `.txt` files in it (including subdirectories) are processed in alphabetical order.

If `--output` is omitted, the audio is written to **stdout** (useful for piping).

The language of the text is given with `--language` (default: `english`): it is passed to the Qwen3 voices, which can speak any of their languages. The other voices speak the language they were made for, whatever `--language` says (see [Voices](#voices)).

```bash
python BookAssistant.py tts chapter01.txt --language italian --output chapter01.wav
```

---

## Input File Format

### Plain narration

Lines without any special markup are read by the default voice:

```
Nel mezzo del cammin di nostra vita mi ritrovai per una selva oscura.
```

### Speaker tags

To assign lines to a specific speaker, prefix them with a speaker tag:

```
[Narrator]: Nel mezzo del cammin di nostra vita.
[Beatrice]: Temo che tu non voglia udir le nuove.
[Virgilio, grave]: Seguimi, e lascia dir le genti.
```

The format is:

```
[<speaker>]: <line>
[<speaker>, <instruct>]: <line>
```

- `<speaker>` maps to a voice defined in the voices config file.
- `<instruct>` is an optional modifier that maps to an entry in the instruct config file, allowing you to adjust delivery (e.g. `grave`, `whisper`, `excited`) per line without changing the speaker.

### Pauses

Blank lines and lines containing only `***` produce a silence pause in the output:

```
Virgilio si fermò.

***

Poi riprese a parlare.
```

Pauses can also be placed anywhere in a line with the `[pause]` tag, which produces the same silence as a blank line, or `[pause:<seconds>]` for an explicit duration:

```
[Virgilio]: Aspetta. [pause:2] Ecco, ora sì.
[pause:3]
[Beatrice]: Andiamo. [pause] Subito.
```

- The line is split at each tag: the parts are rendered separately with the same voice and the silence is inserted between them, so the tag never reaches the TTS.
- A line containing only pause tags needs no speaker.
- The tag is case-insensitive; `[pause:1.5s]` and `[pause: 1.5]` are also accepted. A malformed tag (e.g. `[pause:abc]`) stops the run during validation, with the file name and line number.
- Other bracketed text inside a line (e.g. `[laugh]`) is not interpreted and is passed to the TTS as it is.

### Speaker positions

A line containing only `[speaker-positions: …]` places the voices it lists, from left to right, until a new
`[speaker-positions: …]` moves them again; it can be repeated anywhere, also inside a scene, when people move:

```
[speaker-positions: Claire, Roberto]
[Claire]: Sei arrivato.
[Roberto]: Appena ora.
[speaker-positions: Claire, Honorat, Roberto]
[Honorat]: Eccomi anch'io.
[speaker-positions: Roberto=-0.2]
[Roberto]: Mi avvicino.
```

- The voices are spread evenly from −0.5 (left) to +0.5 (right), in the order written; a single voice goes in the
  centre. `name=<position>`, from −1 (all left) to +1 (all right), places a voice there instead.
- Only the voices listed move: the others stay where they are. `[speaker-positions:]`, with no voices, puts all of them back
  as in the voices config.
- A voice that isn't placed by any `[speaker-positions: …]` uses the `pan` of the voices config, or the centre. A direction
  among the effects of a line wins over both (e.g. `[Roberto, centro]:` for that line only).
- The names are those of the speaker tags; a line with an instruct (`[Claire, telefono]:`) uses Claire's position.
- The tag must be alone on its line, and its voices must exist: otherwise the run stops during validation.
- A voice placed to one side makes the output stereo (see [Ambience and sound effects](#ambience-and-sound-effects)).

### Comments

Lines starting with `#` are ignored entirely:

```
# TODO: re-record this section
[Narrator]: Tanto gentile e tanto onesta pare.
```

### Long lines

Lines exceeding a voice's word limit are automatically split on sentence boundaries (`.`, `;`, `:`, `!`, `?`, `…`) before rendering.

---

## Voices

The following voices are available by name in config files.

### macOS voices (Italian)

| Name             | Voice                 |
|------------------|-----------------------|
| `MacOS:Federica` | Federica (Premium)    |
| `MacOS:Luca`     | Luca (Enhanced)       |
| `MacOS:Paola`    | Paola (Enhanced)      |
| `MacOS:Emma`     | Emma (Premium)        |
| `MacOS:Alice`    | Alice (Enhanced)      |
| `MacOS:Siri`     | Siri (system default) |

### Piper voices (Italian)

| Name             | Voice                |
|------------------|----------------------|
| `Piper:Riccardo` | it_IT-riccardo-x_low |
| `Piper:Paola`    | it_IT-paola-medium   |
| `Piper:Aurora`   | it_IT-aurora-medium  |

### Qwen3 voices (any language: `--language`)

Neural voices running locally via MLX (Apple Silicon) or PyTorch. See [Qwen3 Generation Parameters](#qwen3-generation-parameters) for tuning options. They speak the language given with `--language`: `chinese`, `english` (the default), `french`, `german`, `italian`, `japanese`, `korean`, `portuguese`, `russian` or `spanish`. The same holds for the cloned voices (`--qwen3-clone-config`) and the extra checkpoints (`--qwen3-model-config`). Each preset speaker has a native language, which gives the best results, but can speak all of them.

| Name             | Character |
|------------------|-----------|
| `Qwen3`          | Default   |
| `Qwen3:Aiden`    | Aiden     |
| `Qwen3:Dylan`    | Dylan     |
| `Qwen3:Eric`     | Eric      |
| `Qwen3:Ono Anna` | Ono Anna  |
| `Qwen3:Ryan`     | Ryan      |
| `Qwen3:Serena`   | Serena    |
| `Qwen3:Sohee`    | Sohee     |
| `Qwen3:Uncle Fu` | Uncle Fu  |
| `Qwen3:Vivian`   | Vivian    |
| `Qwen3:Design`   | see below |

`Qwen3:Design` uses the Qwen3 *VoiceDesign* model: there is no preset speaker, and the voice is described in natural language by the instruct string (see *Instruct config* below). Instruct keys are shared by all Qwen3 voices (`Qwen3.<instruct>`), so give voice descriptions their own instruct names, e.g. `Qwen3.narratrice: A warm, low female voice in her fifties, speaking slowly.` Lines without an explicit instruct use `Qwen3.default`.

#### Example: designed voices

The following script creates a voices config, an instruct config and a short text with two characters, each with its own designed voice, and renders them:

```bash
#!/bin/bash
mkdir -p design-example && cd design-example

cat > voices.conf <<'EOF'
Narratrice:   Qwen3:Design
Vecchio:      Qwen3:Design
EOF

cat > instruct.conf <<'EOF'
Qwen3.narratrice:  A warm, low female voice in her fifties, calm and slow, like an audiobook narrator.
Qwen3.vecchio:     An old man with a hoarse, slightly trembling voice, speaking slowly.
EOF

cat > test.txt <<'EOF'
[Narratrice, narratrice]: La sera scendeva lenta sulla valle, e nessuno aveva voglia di parlare.
[Vecchio, vecchio]: Ai miei tempi queste cose non succedevano, ve lo dico io.
EOF

BookAssistant tts test.txt --voices-config voices.conf --instruct-config instruct.conf --output design.wav
afplay design.wav    # macOS; elsewhere, use any audio player
```

Each tag names the character, which the voices config maps to `Qwen3:Design`, and the instruct whose text describes the voice. Lines without a tag belong to the `default` speaker, which must then be mapped as well. Every line is generated independently, so the same description gives similar but not necessarily identical voices from one line to the next. The VoiceDesign model (1.7B) is downloaded on first use, separately from the model used by the preset voices.


### Voxtral voices

Voxtral-4B-TTS (Mistral), running locally via MLX: **Apple Silicon only**. The model (about 3.5 GB) is released under CC BY-NC 4.0, i.e. for non-commercial use only.

| Name                    | Preset voice      | Accent  |
|-------------------------|-------------------|---------|
| `Voxtral:Male`          | `it_male`         | Italian |
| `Voxtral:Female`        | `it_female`       | Italian |
| `Voxtral:FrMale`        | `fr_male`         | French  |
| `Voxtral:FrFemale`      | `fr_female`       | French  |
| `Voxtral:CasualMale`    | `casual_male`     | English |
| `Voxtral:CasualFemale`  | `casual_female`   | English |
| `Voxtral:NeutralMale`   | `neutral_male`    | English |
| `Voxtral:NeutralFemale` | `neutral_female`  | English |
| `Voxtral:Cheerful`      | `cheerful_female` | English |

Any preset voice can read text in any language: a French voice reading Italian text speaks Italian with a French accent, which is useful for foreign characters. Voxtral ignores instruct strings, and custom voice cloning is not available.

### Other voices

| Name           | Engine           |
|----------------|------------------|
| `AzzurraVoice` | AzzurraVoice TTS |
| `Sibilia`      | Sibilia TTS      |

---

## Configuration Files

All configuration files are plain text key-value files (one `key: value` per line). Multiple files of the same type can be provided and are merged in order.

### Voices config (`--voices-config`)

Maps speaker names (as used in `[speaker]:` tags) to voice names:

```
Narrator:   Qwen3:Serena
Beatrice:   Qwen3:Vivian
Virgilio:   MacOS:Luca
default:    Qwen3:Serena
```

The special speaker name `default` is used for lines without a speaker tag.

A speaker+instruct variant can also be mapped directly:

```
Virgilio.grave:  Qwen3:Uncle Fu
```

This takes precedence over the plain `Virgilio` mapping when the instruct is `grave`.

#### Per-voice parameters

A voice name can be followed by generation parameters that apply only to that speaker, each introduced by `;` and written as `key=value`:

```
Claire:     Qwen3:008F;temperature=0.9;speed=0.9
Honorat:    Qwen3:039M;temp=0.7;top_p=0.9
```

- The keys are the same as in [Qwen3 Generation Parameters](#qwen3-generation-parameters); `temp` is accepted as a short form of `temperature`.
- They override the session-wide `--qwen3-params` values for that speaker only; the other parameters keep the session values.
- `speed`, `fx` (see [Audio effects](#audio-effects)), `loudness` and `pan` work with every voice, because BookAssistant applies them after generation. All the other keys are Qwen3 sampling parameters and are rejected for non-Qwen3 voices.
- `loudness` (short form `l`) is a volume correction in dB, applied before the effects: `l=-4.5` lowers the voice by 4.5 dB (about 60% of the amplitude), `loudness=+3dB` raises it by 3 dB. Accepted range: −40 to +20 dB. If a positive value makes the audio clip, a warning is shown and the peaks are clipped.
- `pan` is where the voice comes from, from −1 (all left) to +1 (all right): `pan=-0.5` puts the speaker half to the left in all their lines. It makes the output stereo (see [Ambience and sound effects](#ambience-and-sound-effects)); `[speaker-positions: …]` in the text (see [Speaker positions](#speaker-positions)) and a direction among the effects of a line win over it (e.g. `[Claire, centro]:`).

  To compute it, measure the integrated loudness of a sample generated with each voice, e.g. `ffmpeg -nostats -i sample.wav -af ebur128=peak=true -f null -`, then use *target − measured*, where the target is the level you want all voices to have (e.g. −21 LUFS).
- A speaker+instruct variant (`Virgilio.grave`) can carry its own parameters.

#### Audio effects

The `fx` parameter applies post-processing effects to a speaker; several effects are chained with `+` and applied in the order written:

```
Centralino:       Qwen3:F-eA-pN-tG-vN-008;fx=phone
Pilota:           Qwen3:M-eA-pN-tG-vN-009;fx=radio+echo1
Claire.telefono:  Qwen3:F-eA-pN-tG-vS-008;speed=0.9;fx=telefono
```

| Effect           | Synonyms (IT, FR)                              | Description                                                                         |
|------------------|------------------------------------------------|-------------------------------------------------------------------------------------|
| `phone`          | `telefono`, `telephone`, `téléphone`           | Good-quality phone line: 280–4000 Hz band with gentle slopes, earpiece presence around 2 kHz, a hint of saturation. |
| `radio`          | `trasmittente`, `ricetrasmittente`, `transmitter`, `walkie-talkie`, `émetteur` | Two-way radio: 500–2500 Hz band, strong saturation, hiss, squelch at both ends. |
| `echo1`…`echo3`  | `eco`, `écho`                                  | Repeating echo: 1 = large room (120 ms), 2 = courtyard (250 ms), 3 = valley (400 ms). |
| `reverb1`…`reverb3` | `riverbero`, `reverberation`, `réverbération` | Reverb: 1 = room (0.4 s), 2 = hall (1.2 s), 3 = church (2.5 s).                     |
| `otherroom1`…`otherroom3` | `next room`, `altra stanza`, `stanza accanto`, `autre pièce`, `pièce voisine` | A voice from another room, through a door or a wall: a few short reflections off the walls (no reverb tail), the high frequencies more and more attenuated going up, as through a wall (6 dB per octave, the low ones kept: unlike a phone), and a lower volume. 1 = door open (from 1500 Hz, −4 dB), 2 = door ajar or thin wall (from 700 Hz, −7 dB), 3 = door closed (from 300 Hz, −10 dB). |
| `left1`…`left3`  | `sinistra`, `gauche`                           | The voice comes from the left: 1 = a little, 2 = half way, 3 = all left (only the left channel). |
| `right1`…`right3` | `destra`, `droite`                            | The voice comes from the right, as for `left`.                                      |
| `center`         | `centro`, `centre`                             | The voice comes from the centre, also for a speaker with a `pan`.                   |

- Names are case-insensitive, and accents, spaces and dashes are optional (`altra stanza`, `altrastanza`); `echo`, `reverb`, `left` and `right` without a level mean level 2, `otherroom` level 1.
- The key can also be written as `effect`, `effetto` or `effet`.
- Effects work with every voice, not only Qwen3, and are applied after `speed`.
- The directions (`left`, `right`, `center`) are applied after all the other effects, wherever they are in the chain, and make the output stereo; if there are several, the last one counts. They win over the `pan` of the speaker and over `[speaker-positions: …]`: `[Claire, altra stanza+sinistra]:` is Claire from another room on the left.
- Echo and reverb tails don't make the output longer: they are mixed over the pause that follows the line.
- An effect can also be used for single lines, by putting its name (or a chain like `radio+eco1`) in place of the instruct: `[Claire, telefono]:` renders Claire's voice, with her own parameters, through the phone. No voices config entry is needed; the line is rendered with the `default` instruct, and any effect already set for Claire is applied first.
- If an explicit speaker+instruct variant exists (e.g. `Claire.telefono` in the voices config), it takes precedence and is used as it is.

### Instruct config (`--instruct-config`)

Maps `<voice_prefix>.<instruct>` keys to instruction strings passed to the TTS engine:

```
Qwen3.grave:     Speak in a deep, solemn tone.
Qwen3.whisper:   Speak very softly, almost whispering.
Qwen3.excited:   Speak with energy and enthusiasm.
```

The key prefix must match the TTS engine prefix (e.g. `Qwen3`, `MacOS`, `Piper`).

### Qwen3 clone config (`--qwen3-clone-config`)

Defines custom Qwen3 voices cloned from a reference audio file:

```
MyVoice:         path/to/reference.wav
MyVoice@ref:     The reference text spoken in the audio file.
```

This registers the voice as `Qwen3:MyVoice` and makes it available in the voices config like any built-in voice.

A relative path is resolved against the folder of the config file that contains it, not against the current directory, so a config can be kept next to its audio files. The option can be repeated with configs in different folders: each one resolves its own paths. The `@ref` entries are texts, never paths.

This form is used on Apple Silicon Macs (MLX backend). On the other platforms (PyTorch backend) the value must instead be a `.pkl` voice-clone prompt, and no `@ref` entry is needed:

```
MyVoice:         path/to/MyVoice.pkl
```

A `.pkl` prompt can be created with the `CloneVoice` script in the repository root, which always uses the PyTorch backend:

```bash
./CloneVoice clone --csv samples/catalog.csv --csv-ref-audio voice01.wav --voice-name MyVoice.pkl --text "Testo di prova." --output test.wav
./CloneVoice test --voice-name MyVoice.pkl --text "Un'altra prova." --output test2.wav
```

The `--csv` catalog has one line per recording, with `|`-separated fields: the line mentioning the `--csv-ref-audio` file is used, its third field is the transcript, and the audio path is relative to the catalog's folder. If the transcript is empty, the recording is transcribed automatically with Qwen3-ASR. `clone` saves the prompt and renders `--text` as a test; `test` only renders the test. The script requires the `qwen-asr` package, which is not installed by `make venv-prepare`.

### Extra Qwen3 models (`--qwen3-model-config`)

Registers additional HuggingFace checkpoints compatible with Qwen3-TTS-CustomVoice (for example fine-tuned versions) as new voices:

```
MyFineTune:      someuser/Qwen3-TTS-CustomVoice-finetune
```

This registers the voice as `Qwen3:MyFineTune`, which speaks with the checkpoint's default speaker. The same repository id is used for both the MLX and the PyTorch backends, so the checkpoint must be in the format of the backend in use, and it must expose the same API as the official CustomVoice models.

### Word patches (`--word-patches`)

Substitutions applied to every line before rendering, useful for correcting mispronunciations:

```
LOTR:           Lord of the Rings
J.R.R.:         J R R
```

Patches are applied in definition order.

### Speaker name patches (`--speaker-name-patches`)

The names that `--subtitle-speakers` shows in the subtitles, in place of the names used in the text, for instance to
translate them for the subtitles in another language:

```
Padre John:                 Père John
Uomo di Entrepierres:       Homme d'Entrepierres
```

A name without a patch is shown as it is. They only change the subtitles: the voices are still chosen with the names
used in the text.

---

## Qwen3 Generation Parameters

The `--qwen3-params` flag controls how the Qwen3 model samples audio tokens. It applies uniformly to all Qwen3 voices in the session, including cloned and designed voices; single speakers can override it in the voices config (see [Per-voice parameters](#per-voice-parameters)).

On the MLX backend the SubTalker parameters below are not supported and are ignored.

### Quick start: the `audiobook` preset

```bash
python BookAssistant.py tts chapter.txt --qwen3-params audiobook --output chapter.wav
```

This is the recommended starting point for narration. It enables sampling with community-tested values:

| Parameter            | Value   |
|----------------------|---------|
| `temperature`        | 0.9     |
| `top_p`              | 1.0     |
| `top_k`              | 50      |
| `repetition_penalty` | 1.05    |

### Individual parameters

Parameters can be set individually using `key:value` pairs:

```bash
python BookAssistant.py tts chapter.txt \
    --qwen3-params temperature:0.8 \
    --qwen3-params repetition_penalty:1.05 \
    --output chapter.wav
```

#### Talker parameters (semantic stage)

These control the first stage of generation, which converts text into prosody and rhythm tokens.

| Key                  | Type  | Description                                                                                                                                                                                                                                                                   agar         |
|----------------------|-------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `temperature`        | float | Sampling temperature. Lower values (e.g. `0.3`) produce more predictable, monotone speech; higher values (e.g. `1.2`) add expressiveness but risk instability. `0.9` is a good starting point. Without this flag, the model defaults to greedy (deterministic) decoding for preset voices. |
| `top_p`              | float | Nucleus sampling threshold. Only tokens whose cumulative probability reaches this value are considered. `1.0` disables filtering; `0.9` trims the long tail of unlikely tokens.                                                                                                            |
| `top_k`              | int   | Limits sampling to the top-k most probable tokens at each step. `50` is a typical value.                                                                                                                                                                                                   |
| `repetition_penalty` | float | Penalises recently generated tokens, reducing the chance of repeated syllables or stuck loops. `1.05`–`1.1` is recommended; `1.0` disables it.                                                                                                                                             |
| `max_tokens`         | int   | Maximum number of tokens the model may generate for a single chunk. Rarely needs changing; the default is 2048.                                                                                                                                                                            |

#### SubTalker parameters (acoustic stage)

Qwen3-TTS has a second stage that converts semantic tokens into acoustic tokens. By default it mirrors the talker settings above. Override only if you want the two stages to behave differently.

| Key                     | Type  | Description                                    |
|-------------------------|-------|------------------------------------------------|
| `subtalker_temperature` | float | Temperature for the acoustic stage only.       |
| `subtalker_top_p`       | float | Nucleus threshold for the acoustic stage only. |
| `subtalker_top_k`       | int   | Top-k for the acoustic stage only.             |

#### Speed

| Key     | Type  | Description                                                                                                                                                   |
|---------|-------|---------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `speed` | float | Speed multiplier. `1.0` is normal; `1.2` is 20% faster; `0.9` is 10% slower. Pitch is preserved. Works on both backends and, as a per-voice parameter, with every voice. |

The Qwen3 models don't support speed natively (mlx-audio accepts the argument but ignores it), so BookAssistant time-stretches each generated chunk instead, using [Sonic](https://github.com/waywardgeek/sonic), a pitch-synchronous algorithm designed for speech, through the [libsonic](https://pypi.org/project/libsonic/) package (Apache-2.0). The larger the change, the more likely audible artefacts become.

### Notes on sampling

When no `--qwen3-params` flag is given, the behaviour depends on the voice type:

- **Preset voices** (`Qwen3:Serena`, etc.): greedy decoding — deterministic but tends to sound flat.
- **Cloned voices** (`.wav` / `.pkl`): the PyTorch backend uses sampling with `temperature=0.65, top_p=0.90` by default; the MLX backend defers to the library default.

Passing any sampling parameter (e.g. `temperature:0.9`) switches all Qwen3 voices to sampling mode for that session.

### Checking the generated segments

Qwen3 occasionally fails on a segment: it skips the text (typically a short one, ending right away), or a cloned
voice switches to a different speaker, sometimes even of the other gender
(see [Taming Long-form Text-to-Speech](https://arxiv.org/abs/2609.16989)). Each segment is checked after generation:

| Check            | Fails when                                                                                   | Voices                   |
|------------------|----------------------------------------------------------------------------------------------|--------------------------|
| Duration         | the audio lasts less than `--min-seconds-per-word` (default 0.15) times the words of the text | all the Qwen3 voices     |
| Pitch            | the median pitch (F0) differs from the one of the reference by more than the ratio `--max-pitch-ratio` (default 1.6) | cloned voices |
| Speaker identity | the cosine similarity between the speaker embeddings of the segment and of the reference is below `--min-speaker-similarity` (default 0.4); segments shorter than `--min-similarity-seconds` (default 3) aren't checked | cloned voices, MLX backend only |

A failed segment is generated again, up to `--retries` times (default 2), with a warning; if all the attempts fail,
the best one is kept. `--retries 0` disables the checks. Without sampling the same text always gives the same audio,
so there are no retries. The measurements of each segment are in the debug log, useful to tune the thresholds.

The speaker embedding is computed by the speaker encoder of the Qwen3 Base model, the one cloning the voices.

---

## Output Formats

All the formats that libsndfile can write are supported, with their default encoding (e.g. 16-bit PCM for WAV and FLAC,
Vorbis for OGG); `BookAssistant tts --help` lists them. The most useful ones:

| Format        | Option          |
|---------------|-----------------|
| WAV (default) | `--format WAV`  |
| FLAC          | `--format FLAC` |
| MP3           | `--format MP3`  |
| OGG Vorbis    | `--format OGG`  |

For MP3 and OGG, use `--compression` to set the quality level (0–99, default 0 = highest quality).
If you need more advanced encoding options, output a WAV and convert with `ffmpeg`.

With FLAC output and `--subtitles`, the text of each line is also written, with its start time, in the `LYRICS` Vorbis
comment, in the LRC format used by the players that show synced lyrics (`[01:05.12]Siamo in ritardo.`; long paragraphs
aren't split). The `[pause]` and `[sfx:…]` tags are removed from the subtitles. When a sentence is split between dialogue
and narration, the line that continues it is marked with an ellipsis: a line starting with a comma loses the comma
(`«Ciao!», disse Roberto.` -> `… disse Roberto.`), and a line starting with a lowercase letter is a continuation too
(`«Allora?» le domandò.` -> `… le domandò.`). With `--subtitle-speakers`, the lines spoken by a speaker start with the name used in the text, e.g.
`(Claire) Siamo in ritardo.` also for `[Claire, telefono]:`; the narrator's lines have no name. ffmpeg keeps the tag when
converting the FLAC to MP3, and can turn it into subtitles, e.g. SRT:

```
ffprobe -v error -show_entries format_tags=LYRICS -of default=nw=1:nk=1 chapter.flac > chapter.lrc
ffmpeg -i chapter.lrc chapter.srt
```

---

## Options

| Option                        | Description                                                             |
|-------------------------------|-------------------------------------------------------------------------|
| `--output <file>`             | Output file path. Defaults to stdout.                                   |
| `--language <language>`       | Language of the text, for the Qwen3 voices: `chinese`, `english`, `french`, `german`, `italian`, `japanese`, `korean`, `portuguese`, `russian`, `spanish` (default: `english`). The other voices speak their own language. |
| `--format <fmt>`              | Output format: any format libsndfile can write, e.g. `WAV`, `FLAC`, `MP3`, `OGG` (default: `WAV`). |
| `--compression <n>`           | Compression level 0–99 for MP3 (default: `0`).                          |
| `--voices-config <file>`      | Speaker-to-voice mapping. Repeatable.                                   |
| `--instruct-config <file>`    | Voice instruction mapping. Repeatable.                                  |
| `--qwen3-clone-config <file>` | Qwen3 cloned voice definitions. Repeatable.                             |
| `--qwen3-model-config <file>` | Extra Qwen3 checkpoints (name: HF repo id). Repeatable.                 |
| `--qwen3-params <key:value>`  | Qwen3 generation parameter or `audiobook` preset. Repeatable.           |
| `--word-patches <file>`       | Word-level pronunciation patches. Repeatable.                           |
| `--max-loaded-models <n>`     | Maximum number of voices to keep in memory simultaneously (default: 5). |
| `--max-lines <n>`             | Stop after processing this many lines (default: all).                   |
| `--dry-run`                   | Validate speaker/voice assignments without rendering audio.             |
| `--sounds-config <file>`         | Sounds used in the text, mapped to sound files mnemonics. Can be repeated. See [Ambience and sound effects](#ambience-and-sound-effects). |
| `--sound-files-config <file>`    | Sound files, by mnemonic. Can be repeated. See [Ambience and sound effects](#ambience-and-sound-effects). |
| `--timestamps <file>`         | Write the position of each line in the generated audio to *file*, in the Audacity label format (start and end in seconds, then the line's text, separated by tabs), and show each line's start time in the log. See [Labels](#labels). |
| `--subtitles`                 | Embed the lines, with their start times, as LRC subtitles in the `LYRICS` tag; requires `--format FLAC`. See [Output Formats](#output-formats). |
| `--subtitle-speakers`         | Prepend the speaker's name, as `(name)`, to the subtitles of the lines not read by the narrator; requires `--subtitles`. |
| `--speaker-name-patches <file>` | The names shown by `--subtitle-speakers` in place of the names in the text, e.g. translated. Repeatable; requires `--subtitle-speakers`. See [Speaker name patches](#speaker-name-patches---speaker-name-patches). |
| `--paragraph-pause <s>`       | Silence in seconds between a paragraph (a line) and the next one (default: `0.1`). |
| `--end-pause <s>`             | Silence in seconds at the end of the chapter, i.e. of the output, after any ambience (default: `0`). |
| `--retries <n>`               | Times a Qwen3 segment that fails the checks is generated again; `0` disables the checks (default: `2`). See [Checking the generated segments](#checking-the-generated-segments). |
| `--min-seconds-per-word <s>`  | Minimum duration per word of a Qwen3 segment (default: `0.15`).         |
| `--max-pitch-ratio <r>`       | Maximum pitch ratio between a cloned voice segment and its reference (default: `1.6`). |
| `--min-speaker-similarity <s>`| Minimum speaker similarity between a cloned voice segment and its reference (default: `0.4`). |
| `--min-similarity-seconds <s>`| Segments shorter than this aren't checked for speaker similarity (default: `3`). |
| `--list-unused`               | List the available voices that no speaker uses in the voices config, grouped by engine, plus the assigned voices that don't exist. No file to process is needed. |
| `--debug`                     | Enable verbose logging.                                                 |

---

## Notes

- All audio is resampled to a common sample rate (22050 Hz) before being concatenated.
- A short silence is inserted between every line (`--paragraph-pause`, default 0.1 seconds); longer pauses are inserted for blank lines and `***` lines.
- The input file is always validated before rendering begins, so speaker/voice errors are caught upfront.
- Character translations are applied automatically: curly quotes become straight quotes, `…` becomes `...`.
- Models are downloaded from HuggingFace on first use and cached locally; subsequent runs work fully offline.

## Ambience and sound effects

Like the radio dramas of the 1930s, a text can have a background ambience and sound effects.

### Sounds config

Sounds are configured on two levels, as voices are configured with the voices config and the Qwen3 clone config.

The **sound files config** (`--sound-files-config`, like the clone config) maps a mnemonic to an audio file:

```
FS.123456:  freesound/123456-heavy-rain.flac
FS.234567:  freesound/234567-busy-cafe.wav
FS.98765:   freesound/98765-door-knock.wav
```

- The file can be WAV, FLAC, OGG or MP3; it is converted to the output sample rate when first used. A stereo file is kept stereo,
  files with any other number of channels are converted to mono.
- The voices are mono, so the output starts as mono. If a stereo sound is used (as an effect or as an ambience),
  the whole output becomes stereo, with the voices in the centre (the same signal in both channels), and a warning
  names the first stereo sound. It also becomes stereo when a voice is placed to one side, with `pan` or a direction
  among the effects (see [Audio effects](#audio-effects)), or a sound effect with `pan`; the log says so. In MP3 this costs very little: two identical channels take about as much as one.
- A relative path is resolved against the folder of the config file.

The **sounds config** (`--sounds-config`, like the voices config) maps the names used in the text to a mnemonic, with optional parameters:

```
pioggia:    FS.123456;loudness=-24
caffè:      FS.234567;l=-28
bussare:    FS.98765
```

- `loudness=<dB>` (alias `l`) is a correction applied every time the sound is used. Ambiences usually need a strongly negative value, so that they stay well below the voices.
- A mnemonic that isn't in the sound files config stops the run at startup.
- As a speaker can be a voice name, a name used in the text can also be a mnemonic directly (`[sfx:FS.98765]`), with no correction.

Both options can be repeated. In both configs names and mnemonics can contain dots and colons, e.g. to group them
(`freesound.bells`, `freesound:bells`): with a colon in the name, write a space after the colon that separates it from the
value (`freesound:bells: freesound/bells.wav`), since in a line without one the name ends at the first colon.

### Ambiences

A line containing only `[ambient:<name>]` starts a background sound, which is repeated in a loop (with a short crossfade at each repetition) until the next `[ambient:…]` line, or until the end of the file:

```
[ambient:pioggia]
[Anna;loudness=-6;fade=3]
[ambient:off]
```

- `fade=<seconds>` (default 1) is the fade-in of the new ambience, and also the crossfade with the one it replaces. `[ambient:off]` fades the ambience out.
- `loudness=<dB>` (alias `l`) is added to the loudness set in the sounds config.
- `delay=<seconds>` starts the change that many seconds after the point of the tag, while the narration goes on; it also works with `[ambient:off]`.
- `repeat=off` plays the ambience only once, instead of looping it: if the sound is shorter than the text it accompanies, it ends before the next change. The default is `repeat=on`.
- `skip`, `cut` and `duration` select the part of the file to use (see below); the loop repeats only that part.
- Ambiences are mixed under everything, voices and pauses alike, after all the lines have been rendered.

### Sound effects

`[sfx:<name>]` plays a sound effect at that point of a line, or on a line of its own:

```
[Narratore]: Bussarono alla porta.[sfx:bussare] Nessuno si mosse.
[sfx:tuono;overlay;loudness=-3;fade=0.5]
```

- By default the effect is played **in sequence**: the narration stops, the effect plays, then the narration goes on.
- With `overlay` the effect is **mixed over** what follows, without stopping the narration.
- `delay=<seconds>` starts the effect that many seconds after the point of the tag: in sequence the narration waits in silence for the delay too, with `overlay` the effect starts that far into what follows.
- `fade=<seconds>` adds a fade-in and a fade-out of that length to the effect (at most half of its duration each). By default the effect is played as it is, with no fades.
- `loudness=<dB>` (alias `l`) is added to the base loudness of the sound.
- `pan=<position>` is where the effect comes from, from −1 (all left) to +1 (all right), as the `pan` of the voices:
  `[sfx:porta;pan=-0.5]`. It can also be a direction, as among the [audio effects](#audio-effects) of the voices:
  `left`/`sinistra`/`gauche` or `right`/`destra`/`droite`, with a level from 1 to 3 (1 = a little, 2 = half way, the
  default, 3 = all on one side), or `center`/`centro`/`centre`: `[sfx:porta;pan=sinistra3]`. A mono sound is placed there; a stereo one keeps its image, with the balance moved towards
  that side. It makes the output stereo. Without `pan` the sound is played as it is: a mono sound in the centre.
- A line containing only sound effects and pauses needs no speaker.

### Selecting part of a sound

Both `[ambient:…]` and `[sfx:…]` accept three options, in seconds, that select the part of the file to use:

```
[sfx:tuono;skip=1.5;duration=4]
[ambient:caffè;skip=10;cut=5]
```

- `skip=<seconds>` drops the start of the file.
- `cut=<seconds>` drops the end of the file.
- `duration=<seconds>` keeps at most that much, starting after `skip`.

They are applied before the fades. If `skip` and `cut` together leave nothing of the file, the run stops during validation.

Unknown sounds, unknown options and ambient tags inside a line stop the run during validation, with the file name and line number. In LaTeX these tags are produced by `\ambient` and `\sfx`.

## Scenes and chapters

A line containing only `[scene:<name>]` marks the start of a scene, and `[beat:<name>]` the start of a beat inside it:

```
[scene:Il treno]
[beat:La partenza]
[Claire]: Siamo in ritardo.
[beat:Il controllore]
[scene:L'arrivo]
```

- With MP3 output, scenes and beats become chapters in the file's ID3v2.3 tag (`CHAP` frames plus a top-level `CTOC` table of contents titled with the input file name).
- They are numbered progressively, so that a flat chapter list still shows the structure: `1. Il treno`, `1.1. La partenza`, `1.2. Il controllore`, `2. L'arrivo`. The beat numbering restarts at each scene, and the scene numbering at each input file.
- A scene lasts until the next scene, so it spans its beats; a beat lasts until the next beat or scene. When a beat starts together with its scene, both chapters start at the same time, the scene first.
- The audio before the first scene tag is not part of any chapter. A beat before the first scene stops the run during validation.
- With FLAC output they become Vorbis comments following the "Chapter Extension" convention (`CHAPTER001=00:01:23.456`, `CHAPTER001NAME=1. Il treno`). Few players show them, but ffmpeg reads them, so they are preserved when the FLAC is converted, e.g. to MP3 with ID3 chapters: `ffmpeg -i chapter.flac -c:a libmp3lame -q:a 2 -id3v2_version 3 chapter.mp3`.
- With the other formats scenes and beats are only logged, with a warning that chapters require FLAC or MP3.
- The tags must be alone on their line, and the name can't be empty: otherwise the run stops during validation.
- The name can contain any character except `]`.
- On macOS, the chapters are shown by IINA (in the playlist sidebar, *Chapters* tab) and by the Finder's Quick Look; Apple Music and QuickTime Player ignore them.

## Labels

With `--labels <file>`, BookAssistant writes one line per rendered text line:

```
15.920000	31.305000	Claire Goodwill, cacciatrice di teste. In senso puramente professionale, s'intende.
```

- Start and end delimit the speech of that line only: the pauses before and after it are excluded, while inline pauses (`[pause]`) are included. Echo and reverb tails, which spill into the following pause, are outside the range.
- Lines containing only pauses are not listed.
- The file can be imported in Audacity (*File → Import → Labels*) to check or adjust the cut points.
- The lines can be cut automatically with ffmpeg; with WAV output the cut is sample-accurate:

```bash
n=0
while IFS=$'\t' read -r start end text; do
    n=$((n + 1))
    ffmpeg -nostdin -loglevel error -ss "$start" -to "$end" -i out.wav -c copy "$(printf '%03d' $n).wav"
done < labels.txt
```

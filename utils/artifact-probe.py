#!/usr/bin/env python3
"""Profilo nel tempo di un file audio, per capire se un difetto (es. effetto "vocoder") è rilevabile.

Calcola su finestre scorrevoli:
  - UTMOS (naturalezza stimata del parlato, 1–5), senza riferimento;
  - con --ref, la somiglianza del parlante rispetto al riferimento, con l'encoder di Qwen3 Base (MLX).

Uso (nel venv di BookAssistant, dopo `pip install onnxruntime`):
  python artifact-probe.py campione.flac [--ref riferimento.wav] [--win 1.0] [--hop 0.25] [--sim-win 2.0]

Stampa una riga per finestra; le finestre con il valore più basso sono marcate con '<<<'.
"""
import argparse
import numpy as np
import soundfile as sf
import librosa

UTMOS_REPO = "TigreGotico/utmos-onnx"
QWEN3_BASE = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"


def load(path: str, sr: int) -> np.ndarray:
    y, file_sr = sf.read(path, dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    return librosa.resample(y, orig_sr=file_sr, target_sr=sr) if file_sr != sr else y


def windows(n: int, sr: int, win: float, hop: float):
    size, step = int(win * sr), int(hop * sr)
    for start in range(0, max(1, n - size + 1), step):
        yield start / sr, slice(start, start + size)


def utmos_profile(path: str, win: float, hop: float) -> dict[float, float]:
    import onnxruntime as ort
    from huggingface_hub import hf_hub_download, list_repo_files
    onnx_file = next(f for f in list_repo_files(UTMOS_REPO) if f.endswith(".onnx"))
    session = ort.InferenceSession(hf_hub_download(UTMOS_REPO, onnx_file), providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if len(inputs) != 1:
        raise SystemExit(f"UTMOS: input inattesi: {[(i.name, i.shape) for i in inputs]}")
    y = load(path, 16000)
    return {t: float(np.ravel(session.run(None, {inputs[0].name: y[None, s]})[0])[0])
            for t, s in windows(len(y), 16000, win, hop)}


def similarity_profile(path: str, ref: str, win: float, hop: float) -> dict[float, float]:
    import mlx.core as mx
    from mlx_audio.utils import get_model_path
    from mlx_audio.tts.utils import load_model
    model = load_model(get_model_path(QWEN3_BASE))

    def embedding(audio: np.ndarray) -> np.ndarray:
        e = np.asarray(model.extract_speaker_embedding(mx.array(audio), sr=24000), dtype=np.float32).reshape(-1)
        return e / (np.linalg.norm(e) + 1e-12)

    reference = embedding(load(ref, 24000))
    y = load(path, 24000)
    return {t: float(np.dot(embedding(y[s]), reference)) for t, s in windows(len(y), 24000, win, hop)}


def show(title: str, profile: dict[float, float], win: float, lowest: int = 3) -> None:
    print(f"\n{title} (finestre di {win:g} s; l'ora è l'inizio della finestra)")
    worst = sorted(profile, key=profile.get)[:lowest]
    values = list(profile.values())
    lo, hi = min(values), max(values)
    for t, v in profile.items():
        bar = "#" * int(1 + 40 * (v - lo) / (hi - lo + 1e-12))
        print(f"  {t:6.2f}-{t + win:5.2f} s  {v:6.3f}  {bar}{'  <<<' if t in worst else ''}")
    print(f"  mediana {np.median(values):.3f}, minimo {lo:.3f} a {min(profile, key=profile.get):.2f} s")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio")
    p.add_argument("--ref", help="audio di riferimento della voce clonata (abilita la somiglianza del parlante)")
    p.add_argument("--win", type=float, default=1.0, help="finestra UTMOS in secondi (default 1.0)")
    p.add_argument("--hop", type=float, default=0.25, help="passo delle finestre in secondi (default 0.25)")
    p.add_argument("--sim-win", type=float, default=2.0, help="finestra della somiglianza in secondi (default 2.0)")
    a = p.parse_args()
    show("UTMOS", utmos_profile(a.audio, a.win, a.hop), a.win)
    if a.ref:
        show("Somiglianza del parlante", similarity_profile(a.audio, a.ref, a.sim_win, a.hop), a.sim_win)


if __name__ == "__main__":
    main()

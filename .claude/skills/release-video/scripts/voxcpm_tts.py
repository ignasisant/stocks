"""Local voice-clone narration (VoxCPM2 on MLX) with Whisper word timings.

Run with the python of an env that has mlx-audio and mlx-whisper:
    python voxcpm_tts.py "<spoken text>" out.wav ref.mp3 words.json
"""

import json
import sys

import numpy as np
import soundfile as sf


def _norm(t: str) -> list[str]:
    import re

    return re.findall(r'[^\W_]+', t.lower())


def _liveliness(x: np.ndarray, sr: int) -> float:
    """Pitch movement of a take in semitones (std + 5-95 % range), 0 when too little voiced audio."""
    hop, win = int(sr * 0.01), int(sr * 0.04)
    lo, hi = int(sr / 400), int(sr / 70)
    f = []
    for i in range(0, len(x) - win, hop):
        w = x[i : i + win] - x[i : i + win].mean()
        if np.sqrt((w**2).mean()) < 0.02:
            continue
        c = np.correlate(w, w, 'full')[win - 1 :]
        k = lo + int(np.argmax(c[lo:hi]))
        if c[k] > 0.4 * c[0]:
            f.append(sr / k)
    if len(f) < 10:
        return 0.0
    st = 12 * np.log2(np.array(f) / np.median(f))
    return float(st.std() + (np.percentile(st, 95) - np.percentile(st, 5)) / 3)


def _best_take(m, mlx_whisper, text: str, ref: str, takes: int, lang: str = 'es') -> np.ndarray:
    """
    Several takes of one sentence; keep the one Whisper hears as the text without stutters and with most pitch movement.
    """
    import difflib

    want = _norm(text)
    cands = []
    for _ in range(takes):
        a = np.concatenate([np.array(r.audio).reshape(-1) for r in m.generate(text=text, ref_audio=ref)])
        a = a / (float(np.abs(a).max()) or 1.0) * 0.89
        sf.write('/tmp/_take.wav', a, m.sample_rate)
        got = _norm(mlx_whisper.transcribe('/tmp/_take.wav', path_or_hf_repo='mlx-community/whisper-large-v3-turbo', language=lang)['text'])
        stutter = any(got[i] == got[i + 1] for i in range(len(got) - 1)) or any(
            len(got[i]) <= 3 and got[i + 1].startswith(got[i]) and got[i + 1] != got[i] for i in range(len(got) - 1)
        )
        ratio = difflib.SequenceMatcher(None, want, got).ratio()
        cands.append((not stutter, round(ratio, 2), _liveliness(a, m.sample_rate), a))
    top = max(c[1] for c in cands if c[0]) if any(c[0] for c in cands) else 0
    pool = [c for c in cands if c[0] and c[1] >= top - 0.05] or cands
    return max(pool, key=lambda c: c[2])[3]


def main(text: str, out: str, ref: str, words_json: str, lang: str = 'es') -> None:
    """
    Clone the reference voice onto `text`, one sentence per call, and time the words.

    :param text: str, spoken text
    :param out: str, output wav
    :param ref: str, reference audio of the voice to clone
    :param words_json: str, output JSON [{'spoken', 'start', 'end'}]
    :param lang: str, ISO code of the spoken language (Whisper timing): es, en, it
    """
    import re

    import mlx_whisper
    from mlx_audio.tts.utils import load_model

    import os

    takes = int(os.environ.get('VOXCPM_TAKES', '1'))
    m = load_model('mlx-community/VoxCPM2-bf16')
    sr = m.sample_rate
    gap = np.zeros(int(0.35 * sr), dtype=np.float32)
    parts = [p for p in re.split(r'(?<=[.!?…])\s+', text.strip()) if p]
    audio = []
    for i, p in enumerate(parts):
        if takes > 1:
            audio.append(_best_take(m, mlx_whisper, p, ref, takes, lang))
        else:
            segs = [np.array(r.audio).reshape(-1) for r in m.generate(text=p, ref_audio=ref)]
            audio.append(np.concatenate(segs))
        if i < len(parts) - 1:
            audio.append(gap)
    a = np.concatenate(audio)
    peak = float(np.abs(a).max()) or 1.0
    sf.write(out, a / peak * 0.89, sr)
    r = mlx_whisper.transcribe(
        out,
        path_or_hf_repo='mlx-community/whisper-large-v3-turbo',
        language=lang,
        word_timestamps=True,
    )
    words = [
        {'spoken': w['word'].strip(), 'start': w['start'], 'end': w['end']}
        for s in r['segments']
        for w in s['words']
    ]
    with open(words_json, 'w') as f:
        json.dump(words, f)


if __name__ == '__main__':
    main(*sys.argv[1:6])

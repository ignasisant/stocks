"""Forced alignment: when each word of a KNOWN spoken text is said in a clip.

Whisper is not asked what it hears (it may drop a word, or write «20%» and «MyBrainstock» where the voice
said three words each): the text it must find is the one that was sent to the voice, and only the times
come out. Same cross-attention + DTW that `word_timestamps=True` uses, fed with our own tokens.

Runs with any python that has `mlx-whisper` (both the skill venv and the voice venv); needs `ffmpeg` on PATH.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np

MODEL = 'mlx-community/whisper-large-v3-turbo'
WORD = re.compile(r"[\wÀ-ÿ'’]+")  # same as tts.WORD: the unit `tts.align` counts
SR = 16000
MAX_SECONDS = 29.0  # one Whisper window; scenes and phrases are far shorter


def _voiced(audio: np.ndarray, hop: float = 0.01, floor: float = 0.02) -> np.ndarray:
    """
    Which 10 ms frames hold voice: RMS above `floor` of the clip's loudest frame.

    :param audio: np.ndarray, mono float waveform at 16 kHz
    :param hop: float, frame length in seconds
    :param floor: float, fraction of the peak RMS under which a frame is silence
    :return: np.ndarray, bool per frame
    """
    n = int(SR * hop)
    k = len(audio) // n
    if k == 0:
        return np.zeros(0, dtype=bool)
    rms = np.sqrt(np.mean(audio[: k * n].reshape(k, n).astype(np.float64) ** 2, axis=1))
    return rms > floor * max(float(rms.max()), 1e-9)


def snap(words: list[dict], voiced: np.ndarray, hop: float = 0.01) -> list[dict]:
    """
    Pull each word's edges out of silence: the DTW path leaves a word's start or end anywhere inside a pause.

    A start that falls in silence moves forward to the next voiced frame; an end that falls in silence
    moves back to the last voiced frame, and one cut short is stretched over the voice that follows it.
    Words never cross each other and keep at least 40 ms.

    :param words: list[dict], [{'spoken', 'start', 'end', ...}] in order
    :param voiced: np.ndarray, bool per `hop` frame (from `_voiced`)
    :param hop: float, frame length in seconds
    :return: list[dict], same words with adjusted times
    """
    out, n = [], len(voiced)
    prev_end = 0.0
    for w in words:
        a, b = int(round(w['start'] / hop)), int(round(w['end'] / hop))
        a, b = max(0, min(a, n - 1)), max(0, min(b, n))
        while a < b - 1 and not voiced[a]:
            a += 1
        while b > a + 1 and not voiced[b - 1]:
            b -= 1
        start = max(a * hop, prev_end)
        end = max(b * hop, start + 0.04)
        out.append({**w, 'start': round(start, 3), 'end': round(end, 3)})
        prev_end = end
    # A breath the path left inside a word: when only a sliver of voice lies beyond it, the word ends (or
    # starts) at the breath and the sliver goes to its neighbour. Voice on both sides = a dip in the word.
    gap, sliver = int(round(0.12 / hop)), 0.12
    for i, w in enumerate(out):
        a, b = int(round(w['start'] / hop)), min(int(round(w['end'] / hop)), n)
        quiet = ~voiced[a:b]
        k = 0
        while k < len(quiet):
            if not quiet[k]:
                k += 1
                continue
            j = k
            while j < len(quiet) and quiet[j]:
                j += 1
            if j - k >= gap:
                before, after = voiced[a : a + k].sum() * hop, voiced[a + j : b].sum() * hop
                if after < sliver <= before:
                    w['end'] = round((a + k) * hop, 3)
                    if i + 1 < len(out) and out[i + 1]['start'] - (a + j) * hop < 0.15:
                        out[i + 1]['start'] = round((a + j) * hop, 3)
                    break
                if before < sliver <= after:
                    w['start'] = round((a + j) * hop, 3)
                    if i and w['start'] - out[i - 1]['end'] < 0.5 and before > 0:
                        out[i - 1]['end'] = round(max(out[i - 1]['end'], (a + k) * hop), 3)
                    break
            k = j
    # The path often ends a word early: it keeps the voice that follows, up to the next word (or 0.35 s).
    for i, w in enumerate(out):
        limit = out[i + 1]['start'] if i + 1 < len(out) else n * hop
        a, b = int(round(w['end'] / hop)), min(int(round(min(limit, w['end'] + 0.35) / hop)), n)
        loud = np.nonzero(voiced[a:b])[0]
        if len(loud):
            w['end'] = round(min((a + int(loud[-1]) + 1) * hop, limit), 3)
    return out


def align(audio, spoken: str, lang: str = 'es', model: str = MODEL) -> list[dict]:
    """
    Time every word of `spoken` in the clip, in order, one entry per `WORD` match.

    :param audio: str | Path | np.ndarray, a media file, or a mono float waveform already at 16 kHz
    :param spoken: str, the text exactly as it was sent to the voice (after numbers and lexicon)
    :param lang: str, ISO code of the spoken language
    :param model: str, mlx-whisper repo id
    :return: list[dict], [{'spoken', 'start', 'end', 'p'}]; `p` is Whisper's probability of that word there
        (low = the voice probably did not say it)
    """
    import mlx.core as mx
    from mlx_whisper.audio import HOP_LENGTH, N_FRAMES, N_SAMPLES, load_audio, log_mel_spectrogram, pad_or_trim
    from mlx_whisper.timing import find_alignment
    from mlx_whisper.tokenizer import get_tokenizer
    from mlx_whisper.transcribe import ModelHolder

    if isinstance(audio, (str, Path)):
        audio = load_audio(str(audio))
    audio = np.asarray(audio, dtype=np.float32)
    if len(audio) / SR > MAX_SECONDS:
        raise ValueError(f'clip of {len(audio) / SR:.1f}s: align one scene or phrase at a time (max {MAX_SECONDS:.0f}s)')
    pieces = [p for p in spoken.split() if WORD.search(p)]
    if not pieces or len(audio) < SR * 0.1:
        return []

    whisper = ModelHolder.get_model(model, mx.float16)
    tok = get_tokenizer(whisper.is_multilingual, num_languages=whisper.num_languages, language=lang, task='transcribe')
    per_piece = [tok.encode(' ' + p) for p in pieces]
    tokens = [t for ts in per_piece for t in ts]

    mel = log_mel_spectrogram(audio, n_mels=whisper.dims.n_mels, padding=N_SAMPLES)
    frames = min(mel.shape[-2] - N_FRAMES, N_FRAMES)
    segment = pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16)
    found = find_alignment(whisper, tok, tokens, segment, frames)

    # Whisper regroups tokens into its own "words" (punctuation apart); fold them back into our pieces.
    words, i = [], 0
    limit = frames * HOP_LENGTH / SR
    for piece, ts in zip(pieces, per_piece):
        need, group = len(ts), []
        while need > 0 and i < len(found):
            group.append(found[i])
            need -= len(found[i].tokens)
            i += 1
        if need != 0 or not group:
            raise RuntimeError(f'alignment lost its place at «{piece}»')
        start, end = float(group[0].start), min(float(group[-1].end), limit)
        p = float(np.mean([g.probability for g in group]))
        parts = WORD.findall(piece)
        span, acc, total = max(end - start, 0.0), start, sum(len(x) for x in parts)
        for x in parts:  # a piece is one word, unless it holds a hyphen or a slash
            d = span * len(x) / total
            words.append({'spoken': x, 'start': acc, 'end': acc + d, 'p': round(p, 3)})
            acc += d
    return snap(words, _voiced(audio))


def main() -> None:
    """
    CLI: `python alinear.py clip.wav "texto hablado" [lang]` prints one word per line.

    :return: None
    """
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    for w in align(Path(sys.argv[1]), sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'es'):
        print(f'{w["start"]:6.2f} {w["end"]:6.2f}  p={w["p"]:.2f}  {w["spoken"]}')


if __name__ == '__main__':
    main()

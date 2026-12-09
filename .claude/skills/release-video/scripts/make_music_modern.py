"""Synthesize modern, neutral background beds (original, license-free): three styles to pick from."""

import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_music import SR, add, bass, env, hz, kick, noise_hit  # noqa: E402


def lowpass(x: np.ndarray, k: int) -> np.ndarray:
    """
    Cheap moving-average low-pass.

    :param x: np.ndarray, mono signal
    :param k: int, window in samples (bigger = darker)
    :return: np.ndarray, filtered signal
    """
    return np.convolve(x, np.ones(k) / k, mode='same')


def epiano(note: float, dur: float) -> np.ndarray:
    """
    Soft electric-piano: FM bell on a sine, mellow decay.

    :param note: float, MIDI note
    :param dur: float, length in seconds
    :return: np.ndarray, mono signal
    """
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(note)
    mod = 1.2 * np.sin(2 * np.pi * f * t) * np.exp(-t / 0.25)
    sig = np.sin(2 * np.pi * f * t + mod) * env(n, 0.004, 0.9)
    return sig + 0.12 * np.sin(2 * np.pi * f * 2 * t) * env(n, 0.002, 0.2)


def pluck(note: float, dur: float) -> np.ndarray:
    """
    Clean synth pluck: two detuned saws, low-passed, short decay.

    :param note: float, MIDI note
    :param dur: float, length in seconds
    :return: np.ndarray, mono signal
    """
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(note)
    saw = sum(2 * ((f * d * t) % 1) - 1 for d in (0.997, 1.003)) / 2
    return lowpass(saw, 14) * env(n, 0.003, 0.18)


def airpad(notes: list[int], dur: float) -> np.ndarray:
    """
    Airy sustained pad (triangle-ish, slow swell).

    :param notes: list[int], MIDI notes
    :param dur: float, length in seconds
    :return: np.ndarray, mono signal
    """
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for note in notes:
        for det in (-0.08, 0.08):
            sig += np.sin(2 * np.pi * hz(note + det) * t)
    shape = np.minimum(1, t / 1.0) * np.minimum(1, (dur - t) / 1.0).clip(0, 1)
    return sig * shape / (len(notes) * 2)


def soft_snare(rng: np.random.Generator) -> np.ndarray:
    """
    Dry, muted snare/rim: short band noise plus a tone.

    :param rng: np.random.Generator, noise source
    :return: np.ndarray, mono signal
    """
    n = int(0.16 * SR)
    t = np.arange(n) / SR
    body = np.sin(2 * np.pi * 190 * t) * env(n, 0.001, 0.04)
    return body * 0.6 + lowpass(noise_hit(0.16, 0.035, rng), 3) * 0.7


# (bpm, chords as MIDI lists, roots)
PROG = {
    'pulse': (108, [[62, 65, 69, 72], [58, 62, 65, 69], [55, 58, 62, 65], [57, 61, 64, 67]], [38, 34, 31, 33]),
    'chill': (84, [[60, 64, 67, 71], [57, 60, 64, 67], [53, 57, 60, 64], [55, 59, 62, 65]], [36, 33, 29, 31]),
    'tech': (100, [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]], [33, 29, 36, 31]),
}


def render(style: str = 'pulse', bars: int = 32) -> np.ndarray:
    """
    Arrange one of the styles: a 4-bar intro, then groove with a lift every 8 bars.

    :param style: str, pulse | chill | tech
    :param bars: int, number of 4/4 bars
    :return: np.ndarray, stereo float signal
    """
    bpm, chords, roots = PROG[style]
    beat = 60 / bpm
    bar = 4 * beat
    rng = np.random.default_rng(11)
    buf = np.zeros((int((bars * bar + 2) * SR), 2))
    for b in range(bars):
        t0 = b * bar
        ch = chords[b % 4]
        root = roots[b % 4]
        intro = b < 4
        lift = (b // 8) % 2 == 1
        add(buf, t0, airpad(ch, bar + 0.6) * (0.20 if style == 'tech' else 0.12))
        if style == 'pulse':
            for hit, dur in ((0, 1.5), (1.5, 1.0), (2.5, 1.5)):
                for note in ch:
                    add(buf, t0 + hit * beat, epiano(note, dur * beat) * 0.07, pan=0.15)
            if not intro:
                for k in range(4):
                    add(buf, t0 + k * beat, kick() * 0.30)
                add(buf, t0 + beat, soft_snare(rng) * 0.10)
                add(buf, t0 + 3 * beat, soft_snare(rng) * 0.10)
                for k in range(8):
                    add(buf, t0 + k * beat / 2 + beat / 4, noise_hit(0.05, 0.012, rng) * 0.03, pan=0.4)
                add(buf, t0, bass(root, beat * 1.8) * 0.30)
                add(buf, t0 + 2.5 * beat, bass(root, beat * 1.2) * 0.26)
        elif style == 'chill':
            for k, note in enumerate(ch):
                add(buf, t0 + k * beat * 0.5 * 1.0, epiano(note, 2.2 * beat) * 0.09, pan=-0.2 + 0.15 * k)
            add(buf, t0 + 2 * beat, epiano(ch[-1] + 12, 1.5 * beat) * 0.06, pan=0.3)
            if not intro:
                add(buf, t0, kick() * 0.30)
                add(buf, t0 + 2.5 * beat, kick() * 0.22)
                add(buf, t0 + beat, soft_snare(rng) * 0.11)
                add(buf, t0 + 3 * beat, soft_snare(rng) * 0.11)
                for k in range(8):
                    sw = beat / 2 * (1.18 if k % 2 else 1.0)
                    add(buf, t0 + k * beat / 2 + (sw - beat / 2), noise_hit(0.05, 0.012, rng) * 0.035, pan=0.4)
                add(buf, t0, bass(root, beat * 2.2) * 0.32)
        else:
            order = [0, 1, 2, 1] * 4 if len(ch) == 3 else [0, 1, 2, 3] * 4
            for k, idx in enumerate(order):
                note = ch[idx % len(ch)] + (12 if lift else 0)
                add(buf, t0 + k * beat / 4, pluck(note, 0.5) * 0.10, pan=-0.3 if k % 2 else 0.3)
            if not intro:
                add(buf, t0, kick() * 0.24)
                add(buf, t0 + 2 * beat, kick() * 0.24)
                for k in range(4):
                    add(buf, t0 + k * beat + beat / 2, noise_hit(0.05, 0.012, rng) * 0.03, pan=0.4)
                add(buf, t0, bass(root, beat * 3.5) * 0.28)
    fade = int(2 * SR)
    buf[-fade:] *= np.linspace(1, 0, fade)[:, None]
    return buf / np.max(np.abs(buf)) * 0.7


def main(style: str, out: str) -> None:
    """
    Render a style to a 16-bit stereo wav.

    :param style: str, pulse | chill | tech
    :param out: str, output path
    :return: None
    """
    sig = (render(style) * 32767).astype(np.int16)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(out, 'wb') as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(sig.tobytes())
    print(out, f'{len(sig) / SR:.1f}s')


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])

"""Voice a job of phrases with the local clone (VoxCPM2 on MLX): takes, gate, forced alignment, one wav per scene.

Run with the python of the voice env (mlx-audio, mlx-whisper, soundfile); `frases.py` writes the job:
    python frases_voz.py <audio dir>/frases_job.json

Per phrase: `tomas` takes, each with its own fixed seed. A take passes when Whisper heard every word of
the phrase and none more, it has no dip longer than `silencio_max` (a breath at a comma may last
`pausa_coma_max`), it is not faster than `ritmo_max` and a written word said as several (the brand) has no
cut inside, and the other listeners (`oyentes`) do not all hear another word at the same place. Among the
takes that pass, the one with most pitch movement is kept. When none passes, more
takes follow up to `tomas_max`, stopping at the first that does at the voice's usual pitch. **If none passes even then, the phrase
fails: nothing is picked from the rejected ones**, the scene is not written, its earlier wav is deleted and the exit code is 3.

The chosen take of each phrase is kept in `<audio dir>/frases/<scene>/<key>.wav`: a rerun only voices the
phrases whose text, voice, seed or settings changed.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))

import alinear  # noqa: E402
from frases import agreed_doubt, judge, weak_stretches  # noqa: E402
from voxcpm_tts import _liveliness  # noqa: E402

VOICE_MODEL = 'mlx-community/VoxCPM2-bf16'


def trim(a: np.ndarray, sr: int, thr: float = 0.01, keep: float = 0.03) -> np.ndarray:
    """
    Drop the silence around a take, keeping 30 ms each side.

    :param a: np.ndarray, mono waveform, peak-normalised
    :param sr: int, sample rate
    :param thr: float, amplitude under which a sample is silence
    :param keep: float, seconds kept before the first and after the last loud sample
    :return: np.ndarray, trimmed waveform
    """
    idx = np.where(np.abs(a) > thr)[0]
    if len(idx) == 0:
        return a
    return a[max(0, idx[0] - int(keep * sr)) : min(len(a), idx[-1] + int(keep * sr))]


def fade(a: np.ndarray, sr: int, ms: float = 8) -> np.ndarray:
    """
    Short fade in and out, so a joined phrase does not click.

    :param a: np.ndarray, mono waveform
    :param sr: int, sample rate
    :param ms: float, fade length in milliseconds
    :return: np.ndarray, faded copy
    """
    n = min(int(sr * ms / 1000), len(a) // 2)
    a = a.copy()
    if n:
        a[:n] *= np.linspace(0, 1, n)
        a[-n:] *= np.linspace(1, 0, n)
    return a


def dips(a: np.ndarray, sr: int, longer: float = 0.0, thr: float = 0.02) -> list[tuple[float, float]]:
    """
    Runs of near-silent samples longer than `longer`, as (start, end) seconds.

    :param a: np.ndarray, mono waveform, peak-normalised
    :param sr: int, sample rate
    :param longer: float, shortest run reported, seconds
    :param thr: float, amplitude under which a sample is silence
    :return: list[tuple[float, float]], silent runs in order
    """
    quiet = np.abs(a) < thr
    if not quiet.any():
        return []
    edges = np.diff(np.concatenate(([0], quiet.astype(np.int8), [0])))
    runs = zip(np.where(edges == 1)[0] / sr, np.where(edges == -1)[0] / sr)
    return [(float(s), float(e)) for s, e in runs if e - s > longer]


def longest_dip(a: np.ndarray, sr: int) -> float:
    """
    Longest run of near-silent samples, in seconds.

    :param a: np.ndarray, mono waveform, peak-normalised
    :param sr: int, sample rate
    :return: float, seconds
    """
    return max((e - s for s, e in dips(a, sr)), default=0.0)


def breath_after(spoken: str) -> list[bool]:
    """
    For each spoken word, whether the text allows a breath after it (it ends at a comma or other punctuation).

    :param spoken: str, text sent to the voice
    :return: list[bool], one per word, in `alinear.WORD` order
    """
    out = []
    for piece in spoken.split():
        n = len(alinear.WORD.findall(piece))
        if n:
            out += [False] * (n - 1) + [piece[-1] in ',;:.!?…»”")']
    return out


def broken_pauses(a: np.ndarray, sr: int, words: list[dict], spoken: str, inner: float, comma: float, weak: float = 0.0, frac: float = 0.25) -> list[str]:
    """
    Dips that break the phrase: inside a word, between two words the text runs together, or a breath at a
    comma that lasts too long.

    :param a: np.ndarray, the take, trimmed and peak-normalised
    :param sr: int, sample rate
    :param words: list[dict], forced alignment of the take
    :param spoken: str, text sent to the voice
    :param inner: float, longest dip allowed where the text has no punctuation, seconds
    :param comma: float, longest breath allowed at punctuation, seconds
    :param weak: float, longest faint stretch (voice trailing off, not silent) allowed where the text has no punctuation; 0 = not checked
    :param frac: float, share of the median speech level under which a frame is faint
    :return: list[str], reasons in Spanish
    """
    why, breath = [], breath_after(spoken)
    silent = dips(a, sr, inner)
    for s, e in silent:
        mid = (s + e) / 2
        i = max((k for k, w in enumerate(words) if w['start'] <= mid), default=0)
        if mid < words[i]['end'] - 0.03:
            why.append(f'silencio de {e - s:.2f} s dentro de «{words[i]["spoken"]}»')
        elif not breath[i]:
            why.append(f'silencio de {e - s:.2f} s tras «{words[i]["spoken"]}», sin coma')
        elif e - s > comma:
            why.append(f'pausa de {e - s:.2f} s tras «{words[i]["spoken"]}»')
    end = len(a) / sr
    for s, e in weak_stretches(a, sr, frac, weak) if weak else []:
        if any(s - 0.05 < ds < e + 0.05 for ds, _ in silent) or e > end - 0.05:
            continue  # already a dip above, or the phrase's own closing fade
        mid = (s + e) / 2
        i = max((k for k, w in enumerate(words) if w['start'] <= mid), default=0)
        if not breath[i] and mid < words[i]['end'] - 0.03:
            why.append(f'hueco flojo de {e - s:.2f} s en «{words[i]["spoken"]}» (la voz se apaga, parece una pausa sin coma)')
        elif not breath[i]:
            why.append(f'hueco flojo de {e - s:.2f} s tras «{words[i]["spoken"]}», sin coma')
        elif e - s > comma:
            why.append(f'pausa floja de {e - s:.2f} s tras «{words[i]["spoken"]}»')
    return why


def pitch(a: np.ndarray, sr: int) -> float:
    """
    Median pitch of the voiced 40 ms frames, in Hz (0 when there is too little voice).

    :param a: np.ndarray, mono waveform
    :param sr: int, sample rate
    :return: float, Hz
    """
    n, hi = int(0.04 * sr), int(sr / 70)
    low, wide = [], []  # read with a 350 Hz ceiling (speech) and with a 500 Hz one (a shout)
    for i in range(0, len(a) - n, n // 2):
        x = a[i : i + n] - a[i : i + n].mean()
        if np.sqrt(np.mean(x**2)) < 0.02:
            continue
        c = np.correlate(x, x, 'full')[n - 1 :]
        for top, out in ((350, low), (500, wide)):
            lo = int(sr / top)
            k = lo + int(np.argmax(c[lo:hi]))
            if c[k] > 0.3 * c[0]:
                out.append(sr / k)
    if len(low) < 5:
        return 0.0
    base, high = float(np.median(low)), float(np.median(wide)) if wide else 0.0
    # Above the speech ceiling a voice reads at half its pitch (a shout at 400 Hz came out as 201, measured on
    # «¡Date prisa!», 2026-12-15): when the wider reading is about an octave up, that one is the pitch.
    return high if high >= 1.8 * base else base


def to16k(a: np.ndarray, sr: int) -> np.ndarray:
    """
    Resample to Whisper's 16 kHz (linear: enough to transcribe and align).

    :param a: np.ndarray, mono waveform
    :param sr: int, its sample rate
    :return: np.ndarray, float32 at 16 kHz
    """
    if sr == alinear.SR:
        return a.astype(np.float32)
    n = int(len(a) * alinear.SR / sr)
    return np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)


class Voice:
    """The clone and the listener, loaded once for the whole job."""

    def __init__(self, lang: str, lexicon: dict, opt: dict, ffmpeg: str = 'ffmpeg'):
        import mlx.core as mx
        import mlx_whisper
        from mlx_audio.tts.utils import load_model

        self.mx, self.whisper = mx, mlx_whisper
        self.model = load_model(VOICE_MODEL)
        self.sr = self.model.sample_rate
        self.lang, self.lexicon, self.opt, self.ffmpeg = lang, lexicon, opt, ffmpeg
        self.ref_pitch: dict[str, float] = {}

    def away(self, a: np.ndarray, ref: str) -> tuple[int, float]:
        """
        Median pitch of a take and how far it sits from its reference voice.

        :param a: np.ndarray, the take
        :param ref: str, reference audio of the voice
        :return: tuple[int, float], (Hz, semitones from the reference; 0.0 when either has no clear pitch)
        """
        if ref not in self.ref_pitch:
            with tempfile.TemporaryDirectory() as tmp:
                wav = Path(tmp) / 'ref.wav'
                subprocess.run([self.ffmpeg, '-y', '-v', 'error', '-i', ref, '-ac', '1', str(wav)], check=True)
                r, rsr = sf.read(wav, dtype='float32')
            self.ref_pitch[ref] = pitch(r / (float(np.abs(r).max()) or 1.0) * 0.89, rsr)
        hz, base = pitch(a, self.sr), self.ref_pitch[ref]
        return round(hz), (round(12 * math.log2(hz / base), 1) if hz and base else 0.0)

    def take(self, spoken: str, ref: str, seed: int, joined: list, how: str = '') -> dict:
        """
        One take of a phrase and its verdict.

        :param spoken: str, text sent to the voice
        :param ref: str, reference audio of the voice to clone
        :param seed: int, random seed of this take
        :param joined: list, [first, last) spans of spoken words that are one written word
        :param how: str, how the line is said (the phrase's `emocion`); '' = as the reference reads
        :return: dict, {'seed', 'ok', 'motivos', 'oido', 'duracion', 'ritmo', 'viveza', 'audio', 'words'}
        """
        self.mx.random.seed(seed)
        a = np.concatenate([np.array(r.audio).reshape(-1) for r in self.model.generate(text=spoken, ref_audio=ref, instruct=how or None)])
        a = (a / (float(np.abs(a).max()) or 1.0) * 0.89).astype(np.float32)
        a = trim(a, self.sr)
        dur = len(a) / self.sr
        a16 = to16k(a, self.sr)
        why, heard = [], ''
        rate = len(spoken) / max(dur, 0.01)
        if rate > self.opt['ritmo_max']:
            why.append(f'acelerada ({rate:.1f} car/s)')
        hz, st = self.away(a, ref)
        # A line with emotion may go 2.5 times as far (20 semitones): the shouts of analiza-acción v9 sit at +17 and +18.7.
        # Not approved by ear yet; tighten or loosen with that verdict.
        if abs(st) > self.opt['tono_max'] * (2.5 if how else 1):
            why.append(f'tono a {st:+.1f} semitonos de su voz ({hz} Hz)')
        if not why:  # a take already out by pace or pitch is not worth listening to
            heard = self.whisper.transcribe(a16, path_or_hf_repo=alinear.MODEL, language=self.lang,
                                            condition_on_previous_text=False, temperature=0.0)['text'].strip()
            why = judge(spoken, heard, self.lexicon)
        words = []
        if not why:  # the words are all there: see where each one falls
            words = alinear.align(a16, spoken, self.lang)
            why += broken_pauses(a, self.sr, words, spoken, self.opt['silencio_max'], self.opt['pausa_coma_max'],
                                  self.opt['hueco_flojo'], self.opt['hueco_frac'])
            for i0, i1 in joined:
                seg = a[int(words[i0]['start'] * self.sr) : int(words[i1 - 1]['end'] * self.sr)]
                cut = longest_dip(seg, self.sr)
                if cut > self.opt['corte_palabra']:
                    why.append(f'corte de {cut:.2f} s dentro de «{" ".join(w["spoken"] for w in words[i0:i1])}»')
        if not why:  # good by every measure: ask the other listeners before keeping it
            others = [self.whisper.transcribe(a16, path_or_hf_repo=m, language=self.lang, condition_on_previous_text=False,
                                              temperature=0.0)['text'].strip() for m in self.opt.get('oyentes') or []]
            doubt = agreed_doubt(spoken, others, self.lexicon)
            if doubt:
                why.append(doubt)
        return {'seed': seed, 'ok': not why, 'motivos': why, 'oido': heard, 'duracion': round(dur, 3), 'ritmo': round(rate, 1),
                'viveza': round(_liveliness(a, self.sr), 2), 'tono': hz, 'semitonos': st, 'audio': a, 'words': words}

    def said(self, spoken: str, ref: str, seed: int) -> dict:
        """
        One take judged only on its words, by every listener: the bank of hard words asks whether a
        spelling is said right, not whether the take is good enough to use.

        :param spoken: str, text sent to the voice
        :param ref: str, reference audio of the voice
        :param seed: int, random seed of this take
        :return: dict, {'seed', 'ok', 'motivos', 'oido': [one transcript per listener]}
        """
        self.mx.random.seed(seed)
        a = np.concatenate([np.array(r.audio).reshape(-1) for r in self.model.generate(text=spoken, ref_audio=ref)])
        a16 = to16k(trim((a / (float(np.abs(a).max()) or 1.0) * 0.89).astype(np.float32), self.sr), self.sr)
        heard = [self.whisper.transcribe(a16, path_or_hf_repo=m, language=self.lang, condition_on_previous_text=False, temperature=0.0)['text'].strip()
                 for m in [alinear.MODEL, *(self.opt.get('oyentes') or [])]]
        why = judge(spoken, heard[0], self.lexicon)
        doubt = agreed_doubt(spoken, heard[1:], self.lexicon)
        return {'seed': seed, 'ok': not why and not doubt, 'motivos': why + ([doubt] if doubt else []), 'oido': heard}

    def phrase(self, item: dict) -> dict:
        """
        Takes of one phrase until the gate is satisfied, or the phrase fails. Among the passing takes, the
        ones at the voice's usual pitch go first, and of those the liveliest wins.

        :param item: dict, phrase of the job (spoken, ref, seeds, joined)
        :return: dict, {'ok', 'seed', 'tomas', 'motivos', 'audio', 'words', ...}
        """
        takes, stop, base = [], int(self.opt.get('parar_con') or 0), int(self.opt['tomas'])
        for k, seed in enumerate(item['seeds']):
            how = item.get('emocion') or ''
            takes.append(self.take(item['spoken'], item['ref'], seed, item['joined'], how))
            passing = sum(t['ok'] for t in takes)
            # A passing take far from the voice's usual pitch is kept only if no closer one turns up;
            # a line with emotion is meant to leave it, so any passing take counts.
            usual = sum(t['ok'] and (bool(how) or abs(t['semitonos']) <= self.opt['tono_usual']) for t in takes)
            if (stop and passing >= stop) or (k + 1 >= base and usual):
                break
        good = [t for t in takes if t['ok']]
        log = [{k: t[k] for k in ('seed', 'ok', 'motivos', 'oido', 'duracion', 'ritmo', 'viveza', 'tono', 'semitonos')} for t in takes]
        if not good:
            return {'ok': False, 'tomas': log, 'motivos': sorted({m for t in takes for m in t['motivos']})}
        best = max(good, key=lambda t: (bool(how) or abs(t['semitonos']) <= self.opt['tono_usual'], t['viveza']))
        audio = fade(best['audio'], self.sr)
        return {'ok': True, 'seed': best['seed'], 'tomas': log, 'audio': audio, 'words': best['words'], 'duracion': best['duracion'],
                'ritmo': best['ritmo'], 'tono': best['tono'], 'semitonos': best['semitonos'], 'pasan': len(good)}


def level(raw: Path, out: Path, ffmpeg: str, lufs: float) -> float:
    """
    Write the scene at `lufs` as 48 kHz mono and return the gain applied.

    :param raw: Path, scene wav at the model's rate
    :param out: Path, wav the mix reads
    :param ffmpeg: str, ffmpeg binary
    :param lufs: float, target integrated loudness
    :return: float, gain in dB
    """
    meas = subprocess.run([ffmpeg, '-hide_banner', '-i', str(raw), '-af', 'ebur128', '-f', 'null', '-'], capture_output=True, text=True).stderr
    found = re.findall(r'I:\s+(-?[\d.]+) LUFS', meas)
    gain = lufs - float(found[-1]) if found else 0.0
    subprocess.run([ffmpeg, '-y', '-v', 'error', '-i', str(raw), '-af', f'volume={gain}dB,alimiter=limit=0.9', '-ar', '48000', '-ac', '1', str(out)], check=True)
    return gain


def run(job: dict) -> int:
    """
    Voice every scene of the job; write `<id>.wav` and `<id>.frases.json` for each one.

    :param job: dict, job written by frases.build_job
    :return: int, 0 when every scene was written, 3 when a phrase had no passing take
    """
    out, opt = Path(job['out']), job['opt']
    voice, failed, t0 = None, 0, time.time()
    for sc in job['scenes']:
        cache = out / 'frases' / sc['id']
        cache.mkdir(parents=True, exist_ok=True)
        parts, words, report, t, sr = [], [], [], 0.0, None
        for i, item in enumerate(sc['frases'], 1):
            wav, meta = cache / f'{item["key"]}.wav', cache / f'{item["key"]}.json'
            if wav.exists() and meta.exists():
                a, sr = sf.read(wav, dtype='float32')
                res = {**json.loads(meta.read_text()), 'audio': a, 'cache': True}
            else:
                voice = voice or Voice(job['lang'], job['lexicon'], opt, job['ffmpeg'])
                sr = voice.sr
                res = {**voice.phrase(item), 'cache': False}
                if res['ok']:
                    sf.write(wav, res['audio'], sr)
                    meta.write_text(json.dumps({k: v for k, v in res.items() if k not in ('audio', 'cache')}, ensure_ascii=False))
                    res['audio'] = sf.read(wav, dtype='float32')[0]  # the samples a rerun will read: same scene wav both times
            line = {'texto': item['texto'], 'spoken': item['spoken'], **{k: v for k, v in res.items() if k not in ('audio', 'words')}}
            report.append(line)
            if not res['ok']:
                print(f'  [{sc["id"]} {i}] FALLA «{item["texto"]}»: {"; ".join(res["motivos"])}', flush=True)
                for tk in res['tomas']:
                    print(f'        oído «{tk["oido"]}» ({"; ".join(tk["motivos"])})', flush=True)
                continue
            n = len(res['tomas'])
            note = 'guardada' if res['cache'] else f'{res["pasan"]}/{n} tomas pasan'
            print(f'  [{sc["id"]} {i}] {res["duracion"]:.2f}s {res["ritmo"]:4.1f} car/s {res["tono"]:3d} Hz {res.get("semitonos", 0):+.1f} st  {note}  «{item["texto"]}»', flush=True)
            words += [{'spoken': w['spoken'], 'start': round(t + w['start'], 3), 'end': round(t + w['end'], 3)} for w in res['words']]
            loud = res['audio'][np.abs(res['audio']) > 0.02]
            # Same loudness for every phrase, whoever says it: a shout and a calm line peak alike but do not sound alike.
            parts.append(res['audio'] * (0.12 / (float(np.sqrt(np.mean(loud**2))) if len(loud) else 0.12)))
            t += len(res['audio']) / sr
            if item['pausa']:
                parts.append(np.zeros(int(item['pausa'] * sr), dtype=np.float32))
                t += item['pausa']
        keep = {f'{it["key"]}{ext}' for it in sc['frases'] for ext in ('.wav', '.json')}
        for old in cache.iterdir():
            if old.name not in keep:
                old.unlink()
        ok = all(r['ok'] for r in report)
        result = {'id': sc['id'], 'ok': ok, 'frases': report}
        if ok:
            x = np.concatenate(parts)
            with tempfile.TemporaryDirectory() as tmp:
                raw = Path(tmp) / 'scene.wav'
                sf.write(raw, x / (float(np.abs(x).max()) or 1.0) * 0.89, sr)
                gain = level(raw, out / f'{sc["id"]}.wav', job['ffmpeg'], opt['lufs'])
            result.update(duration=round(len(x) / sr, 3), words=words, gain_db=round(gain, 1))
            print(f'{sc["id"]}: {len(x) / sr:.2f}s, {len(words)} palabras alineadas, {gain:+.1f} dB', flush=True)
        else:
            failed += 1
            (out / f'{sc["id"]}.wav').unlink(missing_ok=True)  # an earlier wav says an earlier text: never left to be built
        (out / f'{sc["id"]}.frases.json').write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(f'voz: {len(job["scenes"]) - failed}/{len(job["scenes"])} escenas en {time.time() - t0:.0f}s', flush=True)
    return 3 if failed else 0


def run_bank(job: dict) -> int:
    """
    Say every spelling of the bank `tomas` times and write what the listeners heard to `banco.json`.

    :param job: dict, job written by frases.bank_job
    :return: int, 0
    """
    out, results, t0 = Path(job['out']), [], time.time()
    for it in job['items']:
        voice = Voice(job['lang'], it['lexicon'], job['opt'], job['ffmpeg']) if not results else voice
        voice.lexicon = it['lexicon']
        takes = [voice.said(it['spoken'], job['ref'], seed) for seed in it['seeds']]
        clean = sum(t['ok'] for t in takes)
        results.append({**{k: it[k] for k in ('palabra', 'grafia', 'frase', 'spoken')}, 'limpias': clean, 'tomas': takes})
        print(f'  {it["palabra"]:18} como «{it["grafia"]}»: {clean}/{len(takes)} limpias', flush=True)
        for t in takes:
            if not t['ok']:
                print(f'        oído «{t["oido"][0]}» ({"; ".join(t["motivos"])})', flush=True)
        (out / 'banco.json').write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f'banco: {len(results)} grafías en {time.time() - t0:.0f}s', flush=True)
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    _job = json.loads(Path(sys.argv[1]).read_text())
    sys.exit(run_bank(_job) if 'items' in _job else run(_job))

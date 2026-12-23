"""Narration built phrase by phrase: one source of text in escenas.yaml, pauses placed by hand.

A scene that carries `frases:` is voiced one short phrase per call (several takes, the best one that
passes a gate), joined with the pauses written beside each phrase:

    frases:
      - ['¡Compra Nvidia ya o te quedas fuera!', 0.45]     # text, pause after it (s)
      - {texto: '¿Y si cae?', pausa: 0.5, voz: juan}       # another reference voice (voice.local.voces)
      - Antes de decidir, se hace cuatro preguntas.        # default pause; none after the last one

`narration` is then the phrases joined (subtitles, claims and word budget read it as before); writing
both is allowed only when they say the same.

This file is the logic that needs no model: reading phrases, turning them into the spoken text, judging
what Whisper heard of a take, and turning the voiced result into `timings.json`. The model work is in
`frases_voz.py`, run with the voice env's python. Self-tests: `python frases.py --selftest`.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zlib
from pathlib import Path

DEFAULTS = {
    'pausa': 0.4,  # s after a phrase that gives none (never after the last one)
    'tomas': 4,  # takes per phrase
    'tomas_max': 12,  # when none of those passes, keep trying up to this many and stop at the first that does
    'parar_con': 0,  # stop once this many takes pass the gate; 0 = always do all `tomas`
    'silencio_max': 0.17,  # s; a longer dip inside a word, or between words with no comma, is a broken phrase
    'pausa_coma_max': 0.4,  # s; longest breath allowed at a comma or other punctuation inside the phrase
    # A word that trails off into a whisper before the next one reads as a pause the text does not have
    # (respaldo «quién la», 2026-12-20: 0.1 s of silence plus a 0.2 s tail, under both limits above).
    'hueco_flojo': 0.2,  # s; a stretch this long under `hueco_frac` of the usual speech level, with no comma, fails the take
    'hueco_frac': 0.25,  # share of the median speech level (10 ms RMS) under which a stretch counts as weak
    'ritmo_max': 21.0,  # characters per second; faster is a rushed take
    # Spoken sequences that are one word to the listener: no cut longer than `corte_palabra` inside them.
    'sin_corte': ['mái brein stoc'],
    'corte_palabra': 0.1,  # s; the /t/ of «stoc» closes for 0.07-0.08 s in every take, a real break is 0.12 s or more
    # Median pitch of a take against its reference voice, in semitones. Approved narration runs from -5 to +7
    # (p90 +4.8): past `tono_max` the take is another voice and fails; within `tono_usual` it is preferred.
    # Second opinion on a take the first listener accepted: when every one of these hears something else
    # at the same word, the take fails («¡Date prisa!» heard «Dádate» and «Cállate»). One alone proves
    # nothing: each model has its own slips («Enfrió», «MyBrainStalk»). Fewer than two = no second opinion.
    'oyentes': ['mlx-community/whisper-medium-mlx', 'mlx-community/whisper-small-mlx'],
    'tono_max': 8.0,
    'tono_usual': 5.0,
    'lufs': -17.0,  # level of each scene before the mix
}
PUNCT = re.compile(r'^([«“"(¿¡]*)(.*?)([»”").,;:!?…]*)$')  # same split as tts.to_spoken


def parse(scene: dict, default_pause: float = DEFAULTS['pausa']) -> list[dict]:
    """
    Read a scene's `frases:` into [{'texto', 'pausa', 'voz', 'semilla', 'emocion'}]; [] when the scene has none.

    `emocion` is how the line is said («impatient, raising his voice»): it goes to the voice as an
    instruction beside the reference, so a character's shout does not sound like the narrator reading it.

    :param scene: dict, storyboard scene
    :param default_pause: float, pause after a phrase that gives none (the last one gets 0)
    :return: list[dict], phrases in order
    """
    raw = scene.get('frases') or []
    out = []
    for i, it in enumerate(raw):
        last = i == len(raw) - 1
        if isinstance(it, str):
            it = {'texto': it}
        elif isinstance(it, (list, tuple)):
            it = {'texto': it[0], 'pausa': it[1]} if len(it) > 1 else {'texto': it[0]}
        elif not isinstance(it, dict):
            it = {'texto': ''}
        pause = it.get('pausa')
        out.append(
            {
                'texto': ' '.join(str(it.get('texto') or '').split()),
                'pausa': (0.0 if last else default_pause) if pause is None else pause,
                'voz': it.get('voz'),
                'emocion': ' '.join(str(it.get('emocion') or '').split()),
                'semilla': int(it.get('semilla') or 0),
            }
        )
    return out


def narration(scene: dict) -> str:
    """
    The scene's narration as one string: its phrases joined.

    :param scene: dict, storyboard scene with `frases:`
    :return: str, text shown in subtitles
    """
    return ' '.join(p['texto'] for p in parse(scene))


def problems(scene: dict, lexicon: dict, voices: dict | None = None) -> list[str]:
    """
    What is wrong with a scene's `frases:` before any voice is made.

    :param scene: dict, storyboard scene
    :param lexicon: dict, pronunciation lexicon of the release language
    :param voices: dict | None, names under `voice.local.voces` (None = do not check `voz:`)
    :return: list[str], errors (empty when the scene is fine or has no phrases)
    """
    from tts import to_spoken

    errs, sid = [], scene.get('id')
    if 'frases' in scene and not isinstance(scene['frases'], list):
        return [f'{sid}: `frases:` must be a list']
    for i, p in enumerate(parse(scene), 1):
        if not p['texto']:
            errs.append(f'{sid}: phrase {i} has no text')
            continue
        if not isinstance(p['pausa'], (int, float)) or isinstance(p['pausa'], bool) or not 0 <= p['pausa'] <= 3:
            errs.append(f'{sid}: phrase {i} pause must be seconds between 0 and 3, got {p["pausa"]!r}')
        left = re.findall(r'\d\S*', to_spoken(p['texto'], lexicon)[0])
        if left:
            errs.append(f'{sid}: phrase {i} would send raw digits to the voice ({" ".join(left)}); write the number so the rules say it')
        if p['voz'] and voices is not None and p['voz'] not in voices:
            errs.append(f'{sid}: phrase {i} asks for voice {p["voz"]!r}, not under voice.local.voces ({sorted(voices) or "none"})')
    return errs


def voiced(spoken: str) -> str:
    """
    The text as the voice gets it: a colon is said as a comma (the clone stops 0.3-0.4 s at «:»), and one
    that ends the phrase as a full stop. The written text keeps its colon for the subtitle.

    :param spoken: str, phrase after numbers and lexicon
    :return: str, same words, colon-free
    """
    return re.sub(r':$', '.', re.sub(r':(?=\s)', ',', spoken.strip()))


def joined_words(spoken: str, whole: list[str]) -> list[tuple[int, int]]:
    """
    Where the phrase says a sequence that must sound as one word (the brand): no pause belongs inside.

    :param spoken: str, text sent to the voice
    :param whole: list[str], spoken sequences to protect (`voice.frases.sin_corte`)
    :return: list[tuple[int, int]], [first, last) indexes into the phrase's spoken words
    """
    from escuchar import tokens

    words = [''.join(tokens(w)) for w in re.findall(r"[\wÀ-ÿ'’]+", spoken)]
    spans = []
    for seq in whole:
        want = tokens(seq)
        spans += [(i, i + len(want)) for i in range(len(words) - len(want) + 1) if want and words[i : i + len(want)] == want]
    return sorted(spans)


def heard_tokens(heard: str, lexicon: dict) -> list[str]:
    """
    What Whisper wrote, brought to the same form as the spoken text so the two can be compared word by word.

    Whisper writes «20%», «1.000 €» and «MyBrainstock» where the voice said «veinte por ciento», «mil euros»
    and «mái brein stoc»: each is put back through the number rules and the lexicon (any casing).

    :param heard: str, Whisper transcript of a take
    :param lexicon: dict, pronunciation lexicon
    :return: list[str], normalised words (lowercase, no accents)
    """
    from escuchar import tokens
    from tts import to_spoken

    low = {str(k).lower(): str(v) for k, v in lexicon.items() if v}
    text = re.sub(r'(\d)\s*([%€])', r'\1 \2', heard)
    text = re.sub(r'\s+\.(?=\w)', '.', text)  # word-level output splits «mybrainstock .com»
    out = []
    for tok in text.split():
        lead, core, trail = PUNCT.match(tok).groups()
        rep = low.get(core.lower())
        out.append(f'{lead}{rep}{trail}' if rep else tok)
    return tokens(to_spoken(' '.join(out), {})[0])


def weak_stretches(a, sr: int, frac: float = 0.25, longer: float = 0.2, frame: float = 0.01) -> list[tuple[float, float]]:
    """
    Stretches where the voice is faint rather than silent: 10 ms RMS under `frac` of the median speech level.
    A sample-by-sample silence test misses them (a whispered tail is never under the threshold).

    :param a: np.ndarray, mono waveform, peak-normalised and trimmed
    :param sr: int, sample rate
    :param frac: float, share of the median speech RMS under which a frame is weak
    :param longer: float, shortest stretch reported, seconds
    :param frame: float, frame length, seconds
    :return: list[tuple[float, float]], (start, end) seconds of each weak stretch
    """
    import numpy as np

    n = max(1, int(frame * sr))
    rms = np.array([np.sqrt(np.mean(a[i : i + n] ** 2)) for i in range(0, len(a) - n + 1, n)])
    speech = rms[rms > 0.02]
    if len(speech) < 5:
        return []
    weak = rms < float(np.median(speech)) * frac
    out, start = [], None
    for i, w in enumerate(list(weak) + [False]):
        if w and start is None:
            start = i
        elif not w and start is not None:
            if (i - start) * frame >= longer:
                out.append((start * frame, i * frame))
            start = None
    return out


def heard_breaths(spoken: str, heard: str) -> list[str]:
    """
    Words after which Whisper wrote a comma, a period or a question mark that the phrase does not have there:
    the take was read with a pause the text does not ask for (respaldo «quién, la respalda», 2026-12-20).
    A hint to listen to, never a reason to reject (Whisper adds commas on its own at natural boundaries).
    Only when both texts have the same words: figures written as digits make the count differ, and then nothing is said.

    :param spoken: str, text sent to the voice
    :param heard: str, Whisper transcript of the chosen take
    :return: list[str], the words, as written in the phrase
    """
    def split(t: str) -> list[tuple[str, bool]]:
        out = []
        for piece in t.replace('¿', ' ').replace('¡', ' ').split():
            word = re.sub(r'[^\wÀ-ÿ]', '', piece).lower()
            if word:
                out.append((word, bool(re.search(r'[,;:.!?…]$', piece))))
        return out

    want, got = split(spoken), split(heard)
    if len(want) != len(got) or any(a[0] != b[0] for a, b in zip(want, got)):
        return []
    return [a[0] for a, b in list(zip(want, got))[:-1] if b[1] and not a[1]]


def judge(spoken: str, heard: str, lexicon: dict) -> list[str]:
    """
    Reasons a take is rejected from its transcript alone; empty = the take said the phrase.

    Every word of the phrase must be heard, in order, with none added. A «¿» Whisper adds to a sentence
    that is not a question means the take was intoned as one.

    :param spoken: str, text sent to the voice
    :param heard: str, Whisper transcript of the take
    :param lexicon: dict, pronunciation lexicon
    :return: list[str], reasons in Spanish
    """
    from escuchar import tokens, wer, written_forms

    errors, issues = wer(tokens(spoken), heard_tokens(heard, lexicon), written_forms(lexicon))
    why = [f'{it["tipo"]} «{it["esperada"] or it["oída"]}»' + (f' (oído «{it["oída"]}»)' if it['tipo'] == 'mal oída' else '')
           for it in issues if it['tipo'] != 'forma escrita (no cuenta)']
    if errors == 0:
        why = []
    if '¿' in heard and '¿' not in spoken:
        why.append('entonada como pregunta')
    return why


def doubts(spoken: str, heard: str, lexicon: dict) -> dict[int, str]:
    """
    The words of the phrase a listener did not hear as written: index of the word → what was heard there.
    Words heard that the phrase does not have count on the word they come before.

    :param spoken: str, text sent to the voice
    :param heard: str, the listener's transcript
    :param lexicon: dict, pronunciation lexicon
    :return: dict[int, str], empty when the listener heard the phrase
    """
    from escuchar import tokens, wer, written_forms

    ref, out = tokens(spoken), {}
    for it in wer(ref, heard_tokens(heard, lexicon), written_forms(lexicon))[1]:
        if it['tipo'] != 'forma escrita (no cuenta)':
            for i in range(it['pos'], it['pos'] + max(len(it['esperada'].split()), 1)):
                out[min(i, len(ref) - 1)] = it['oída'] or '(nada)'
    return out


def agreed_doubt(spoken: str, heards: list[str], lexicon: dict) -> str:
    """
    The reason a take fails its second opinion: a word every extra listener heard as something else.

    :param spoken: str, text sent to the voice
    :param heards: list[str], one transcript per extra listener
    :param lexicon: dict, pronunciation lexicon
    :return: str, reason in Spanish, '' when they do not agree on any word (or there are fewer than two)
    """
    from escuchar import tokens

    if len(heards) < 2:
        return ''
    each = [doubts(spoken, h, lexicon) for h in heards]
    both = sorted(set(each[0]).intersection(*each[1:]))
    if not both:
        return ''
    ref = tokens(spoken)
    return f'otros oyentes no oyen «{" ".join(ref[i] for i in both)}» (oyen {", ".join("«" + d[both[0]] + "»" for d in each)})'


def seed_for(scene_id: str, spoken: str, base: int, take: int) -> int:
    """
    Seed of one take: fixed by the phrase's own text, so the same script gives the same audio and a
    phrase can be redone (`semilla:`) without moving the others.

    :param scene_id: str, scene id
    :param spoken: str, text sent to the voice
    :param base: int, the phrase's `semilla` plus the run's `--semilla`
    :param take: int, take number from 0
    :return: int, seed
    """
    return (zlib.crc32(f'{scene_id}:{spoken}'.encode()) + 1000 * base + take) % (2**31 - 1)


def build_job(scenes: list[dict], cfg: dict, lexicon: dict, out_dir: Path, seed: int = 0, takes: int | None = None) -> dict:
    """
    Everything the voice helper needs, as plain data: phrases already turned into spoken text.

    :param scenes: list[dict], storyboard scenes that carry `frases:`
    :param cfg: dict, full skill config (`voice.local`, optional `voice.frases`)
    :param lexicon: dict, pronunciation lexicon
    :param out_dir: Path, audio directory of the build
    :param seed: int, added to every phrase's seed (new takes for the whole run)
    :param takes: int | None, takes per phrase (default `voice.frases.tomas`)
    :return: dict, job for frases_voz.py
    """
    from common import ffmpeg
    from tts import to_spoken

    local = cfg['voice']['local']
    opt = {**DEFAULTS, **(cfg['voice'].get('frases') or {})}
    if takes:
        opt['tomas'] = takes
    opt['tomas_max'] = max(int(opt['tomas']), int(opt['tomas_max']))
    voices = {k: str(Path(v).expanduser()) for k, v in (local.get('voces') or {}).items()}
    ref = str(Path(local['ref']).expanduser())
    job = {'ffmpeg': ffmpeg(), 'lang': local.get('lang', 'es'), 'lexicon': lexicon, 'out': str(out_dir), 'opt': opt, 'scenes': []}
    for sc in scenes:
        items = []
        for p in parse(sc, opt['pausa']):
            spoken = voiced(to_spoken(p['texto'], lexicon)[0])
            voice_ref = voices[p['voz']] if p['voz'] else ref
            base = p['semilla'] + seed
            how = p['emocion']
            key = hashlib.sha1(json.dumps([spoken, voice_ref, job['lang'], base, opt] + ([how] if how else []), sort_keys=True).encode()).hexdigest()[:12]
            items.append({
                'texto': p['texto'], 'spoken': spoken, 'pausa': float(p['pausa']), 'ref': voice_ref, 'key': key, 'emocion': how,
                'seeds': [seed_for(sc['id'], spoken, base, k) for k in range(opt['tomas_max'])],
                'joined': joined_words(spoken, opt['sin_corte']),
            })
        job['scenes'].append({'id': sc['id'], 'frases': items})
    return job


def to_timing(scene: dict, result: dict, lexicon: dict) -> dict:
    """
    The scene's entry of timings.json from the helper's result: every written token gets the time of its words.

    :param scene: dict, storyboard scene
    :param result: dict, the helper's `<id>.frases.json` (duration, words, frases)
    :param lexicon: dict, pronunciation lexicon
    :return: dict, {'id', 'duration', 'spoken', 'words', 'alineado', 'frases'}
    """
    from tts import align, to_spoken

    spoken, mapping = [], []
    for p in parse(scene):
        s, m = to_spoken(p['texto'], lexicon)
        spoken.append(s)
        mapping += m
    want, got = sum(n for _, n in mapping), len(result['words'])
    if want != got:
        raise RuntimeError(f'{scene["id"]}: {got} timed words for {want} spoken ones; the audio was made from another text')
    return {
        'id': scene['id'],
        'duration': result['duration'],
        'spoken': ' '.join(spoken),
        'words': align(mapping, result['words'], result['duration']),
        'alineado': True,
        'frases': [{k: f.get(k) for k in ('texto', 'seed', 'tomas', 'duracion', 'ritmo', 'tono', 'cache')} for f in result['frases']],
    }


def voice_turn(lock: Path, wait: float = 15.0, say=print):
    """
    One voice job at a time on this machine: two at once swap and each phrase takes ten times longer
    (measured 2026-12-15: 3732 s against about 900 s for the same 24 phrases). Waits for the job that
    holds the turn; a turn left by a dead process is taken over. Only jobs of this skill take turns.

    :param lock: Path, lock file shared by every release
    :param wait: float, seconds between looks
    :param say: callable, where the waiting line goes
    :return: context manager holding the turn
    """
    import contextlib
    import os
    import time

    @contextlib.contextmanager
    def turn():
        told = False
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    os.kill(int(lock.read_text().strip() or 0), 0)
                except (ValueError, ProcessLookupError, FileNotFoundError):
                    lock.unlink(missing_ok=True)  # its owner is gone
                    continue
                except PermissionError:
                    pass
                if not told:
                    say(f'voz: otro trabajo de voz en marcha (pid {lock.read_text().strip()}); espero mi turno')
                    told = True
                time.sleep(wait)
        try:
            yield
        finally:
            lock.unlink(missing_ok=True)

    return turn()


def synth(scenes: list[dict], cfg: dict, lexicon: dict, out_dir: Path, seed: int = 0, takes: int | None = None) -> tuple[dict, list[str]]:
    """
    Voice the scenes that carry `frases:` and return their timings; a scene with a phrase no take could
    say is left out and reported; its earlier wav, if any, is deleted by the helper.

    :param scenes: list[dict], storyboard scenes with `frases:`
    :param cfg: dict, full skill config
    :param lexicon: dict, pronunciation lexicon
    :param out_dir: Path, audio directory of the build
    :param seed: int, added to every phrase's seed
    :param takes: int | None, takes per phrase
    :return: tuple[dict, list[str]], timings by scene id and the failures
    """
    job = build_job(scenes, cfg, lexicon, out_dir, seed, takes)
    job_path = out_dir / 'frases_job.json'
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1))
    helper = Path(__file__).with_name('frases_voz.py')
    python = str(Path(cfg['voice']['local']['python']).expanduser())
    from common import CACHE

    with voice_turn(CACHE / 'voz.lock'):
        code = subprocess.run([python, str(helper), str(job_path)]).returncode
    if code not in (0, 3):
        raise SystemExit(f'voice helper failed (exit {code})')
    timings, failed = {}, []
    for sc in scenes:
        path = out_dir / f'{sc["id"]}.frases.json'
        result = json.loads(path.read_text()) if path.exists() else None
        if not result or not result.get('ok'):
            bad = [f for f in (result or {}).get('frases', []) if not f.get('ok')]
            failed += [f'{sc["id"]}: «{f["texto"]}» ninguna toma pasó ({"; ".join(f.get("motivos") or [])})' for f in bad] or [f'{sc["id"]}: sin resultado']
            continue
        timings[sc['id']] = to_timing(sc, result, lexicon)
    return timings, failed


def bank(cfg: dict, lexicon: dict, entries: list[dict], out_dir: Path, takes: int = 5) -> list[dict]:
    """
    Bank of hard words: say each spelling of each entry `takes` times and let three listeners hear it.
    A spelling earns its place in the lexicon only when every take is clean.

    :param cfg: dict, full skill config
    :param lexicon: dict, pronunciation lexicon in use
    :param entries: list[dict], [{'palabra', 'frase', 'grafias'}] (references/banco_fonetico.yaml)
    :param out_dir: Path, where the job and `banco.json` go
    :param takes: int, takes per spelling
    :return: list[dict], [{'palabra', 'grafia', 'limpias', 'tomas'}]
    """
    from common import CACHE, ffmpeg
    from tts import to_spoken

    local = cfg['voice']['local']
    out_dir.mkdir(parents=True, exist_ok=True)
    items = []
    for e in entries:
        for g in e['grafias']:
            # The lexicon as it would be with this spelling: the judge then accepts the written word when heard.
            lex = {k: v for k, v in lexicon.items() if k != e['palabra']}
            if str(g) != str(e['palabra']):
                lex[str(e['palabra'])] = str(g)
            spoken = voiced(to_spoken(e['frase'], lex)[0])
            items.append({'palabra': str(e['palabra']), 'grafia': str(g), 'frase': e['frase'], 'spoken': spoken, 'lexicon': lex,
                          'seeds': [seed_for('banco', spoken, 0, k) for k in range(takes)]})
    job = {'out': str(out_dir), 'lang': local.get('lang', 'es'), 'ref': str(Path(local['ref']).expanduser()), 'ffmpeg': ffmpeg(),
           'opt': {**DEFAULTS, **(cfg['voice'].get('frases') or {})}, 'items': items}
    path = out_dir / 'banco_job.json'
    path.write_text(json.dumps(job, ensure_ascii=False, indent=1))
    with voice_turn(CACHE / 'voz.lock'):
        code = subprocess.run([str(Path(local['python']).expanduser()), str(Path(__file__).with_name('frases_voz.py')), str(path)]).returncode
    if code:
        raise SystemExit(f'voice helper failed (exit {code})')
    return json.loads((out_dir / 'banco.json').read_text())


def bank_lines(results: list[dict]) -> list[str]:
    """
    The bank's verdict per spelling. A take can fail on another word of its sentence, so the word itself
    is counted apart: it is wrong when a listener's complaint names one of its tokens.

    :param results: list[dict], banco.json
    :return: list[str], one line per spelling
    """
    from escuchar import tokens

    lines = []
    for r in results:
        own = set(tokens(r['grafia'])) | set(tokens(r['palabra']))
        said = sum(not any(own & set(tokens(q)) for m in t['motivos'] for q in re.findall(r'«([^»]*)»', m)[:1]) for t in r['tomas'])
        n = len(r['tomas'])
        verdict = 'sin quejas de los oyentes' if said == n else 'escuchar'  # a place to listen, never a decision
        lines.append(f'{r["palabra"]:18} «{r["grafia"]}»  palabra bien dicha {said}/{n} · frase limpia {r["limpias"]}/{n}  {verdict}')
    return lines


def report(scenes: list[dict], out_dir: Path) -> list[str]:
    """
    One line per voiced phrase: who says it, length, pace, pitch against its voice, how many takes passed
    and the pause after it. What an ear should check first is marked at the end of the line.

    :param scenes: list[dict], storyboard scenes
    :param out_dir: Path, audio directory of the build (`<id>.frases.json`)
    :return: list[str], report lines (empty when nothing was voiced phrase by phrase)
    """
    rows = []
    for sc in scenes:
        path = out_dir / f'{sc["id"]}.frases.json'
        if 'frases' not in sc or not path.exists():
            continue
        done = json.loads(path.read_text()).get('frases', [])
        for i, (p, f) in enumerate(zip(parse(sc), done), 1):
            rows.append((sc['id'], i, p, f))
    paces = sorted(f['ritmo'] for _, _, p, f in rows if f.get('ok') and not p['emocion'] and len(p['texto'].split()) > 2)
    mid = paces[len(paces) // 2] if paces else 0.0
    lines = []
    for sid, i, p, f in rows:
        who = (p['voz'] or 'narrador') + (' +emoción' if p['emocion'] else '')
        if not f.get('ok'):
            lines.append(f'{sid:9} {i}  {who:20} SIN TOMA  «{p["texto"]}»  ({"; ".join(f.get("motivos") or [])})')
            continue
        marks = []
        if abs(f['semitonos']) > DEFAULTS['tono_usual'] and not p['emocion']:
            marks.append('tono lejos de su voz')
        if mid and not p['emocion'] and len(p['texto'].split()) > 2 and abs(f['ritmo'] - mid) > 0.2 * mid:
            marks.append(f'ritmo lejos del resto ({mid:.1f})')
        if f.get('pasan') == 1:
            marks.append('pasó una sola toma')
        heard = next((t.get('oido', '') for t in f.get('tomas') or [] if t.get('seed') == f.get('seed')), '')
        extra = heard_breaths(f.get('spoken', ''), heard)
        if extra:
            marks.append(f'Whisper oye pausa tras «{"», «".join(extra)}» sin coma en el texto')
        lines.append(
            f'{sid:9} {i}  {who:20} {f["duracion"]:4.2f}s {f["ritmo"]:4.1f} car/s {f["tono"]:3d} Hz {f["semitonos"]:+5.1f} st  '
            f'{f.get("pasan", 0)}/{len(f.get("tomas") or [])} tomas  pausa {p["pausa"]:.2f}  «{p["texto"]}»' + (f'  <-- {", ".join(marks)}' if marks else '')
        )
    return lines


def _selftest() -> None:
    """
    Checks that need no model: phrase reading, the transcript gate on real transcripts, seeds.

    :return: None
    """
    from tts import load_lexicon, to_spoken

    import os
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        lock, said = Path(d) / 'voz.lock', []
        lock.write_text('999999')  # a turn left by a dead process is taken over
        with voice_turn(lock, 0.01, said.append):
            assert lock.read_text() == str(os.getpid())
        assert not lock.exists() and not said
    lex = load_lexicon()
    sc = {'id': 's', 'frases': [['¡Compra ya!', 0.45], {'texto': '¿Y  si cae?', 'voz': 'juan', 'semilla': 2}, 'Cuatro preguntas.']}
    ps = parse(sc)
    assert [p['pausa'] for p in ps] == [0.45, 0.4, 0.0], ps
    assert ps[1] == {'texto': '¿Y si cae?', 'pausa': 0.4, 'voz': 'juan', 'semilla': 2, 'emocion': ''}, ps[1]
    assert parse({'frases': [{'texto': '¡Vende ya!', 'emocion': 'panicking,  shouting'}]})[0]['emocion'] == 'panicking, shouting'
    assert narration(sc) == '¡Compra ya! ¿Y si cae? Cuatro preguntas.'
    assert parse({'id': 'x'}) == []

    def ok(text: str, heard: str) -> bool:
        return not judge(to_spoken(text, lex)[0], heard, lex)

    # Transcripts logged by real runs (release_2026-12-analiza-accion/phrases*.log).
    assert not ok('Tres, ¿y las del mismo sector?', 'y las del mismo sector'), 'a dropped word must not pass'
    assert ok('Cuatro, ¿qué haré si cae un 20 %?', 'Cuatro, ¿qué haré si cae un 20%?'), 'digits Whisper writes are the number said'
    assert ok('MyBrainStock te hace estas cuatro preguntas antes de que compres.', 'MyBrainstock te hace estas cuatro preguntas antes de que compres.')
    assert ok('Gratis, en mybrainstock.com', 'gratis en MyBrainstock.com')
    assert ok('Gratis, en mybrainstock.com', 'gratis en MyBrainstock .com')
    assert ok('Marcos grita, ¡vende ya!', 'Marcos grita. ¡Vende ya!'), 'punctuation and case are not words'
    assert ok('Compáralo con su propia historia.', 'compáralo con su propia historia.')
    assert not ok('Si compran con su dinero, pesa más.', 'Si compran con su dinero, pesa pesa más.'), 'a repeated word is an added one'
    assert not ok('Juan lo escribe ahora, en frío.', '¿Juan lo escribe ahora, en frío?'), 'a question it is not'
    assert ok('Juan guardó 12.000 € en el banco en 2016.', 'Juan guardó 12.000€ en el banco en 2016.')
    assert ok('Paga un 1,98 % al año.', 'Paga un 1,98% al año.')
    assert not ok('Paga un 1,98 % al año.', 'Paga un 1,89% al año.'), 'another figure is another word'
    assert ok('Frente al S&P 500, con tu dinero.', 'Frente al S&P 500 con tu dinero.')

    assert voiced('No vendo por miedo: reviso mi regla.') == 'No vendo por miedo, reviso mi regla.'
    assert voiced('Marcos grita:') == 'Marcos grita.' and voiced('A las 10:30.') == 'A las 10:30.'
    assert 'date' in agreed_doubt('¡Date prisa!', ['¡Dádate prisa!', '¡Cállate prisa!'], lex)
    assert not agreed_doubt('¡Date prisa!', ['¡Dádate prisa!', 'Date prisa.'], lex)
    closing = to_spoken('MyBrainStock te hace estas cuatro preguntas. Gratis, en mybrainstock.com.', lex)[0]
    assert not agreed_doubt(closing, ['MyBrainStalk te hace estas cuatro preguntas. Gratis en MyBrainStalk.com.',
                                      'My Brain Stock te hace estas cuatro preguntas. Gratis en mybrainstock.com.'], lex)
    assert not agreed_doubt('Juan lo escribe ahora, en frío.', ['Juan lo escribe ahora. Enfrió.', '¿Cuán lo escribe ahora? En frío.'], lex)
    assert not agreed_doubt('¡Compra ya!', ['¡Comprá ya!', '¡Compraya!'][:1], lex)
    brand = DEFAULTS['sin_corte']
    assert joined_words(to_spoken('Gratis, en mybrainstock.com', lex)[0], brand) == [(2, 5)]
    assert joined_words(to_spoken('MyBrainStock avisa. Abre MyBrainStock.', lex)[0], brand) == [(0, 3), (5, 8)]
    assert joined_words(to_spoken('Cae un 20 % hoy.', lex)[0], brand) == []
    errs = problems({'id': 's', 'frases': [['Vale 3x más', 0.2], ['', 0.1], ['Hola', 'x'], {'texto': 'Hola', 'voz': 'nadie'}]}, lex, {})
    assert len(errs) == 4, errs
    assert problems({'id': 's', 'frases': [['Cae un 20 %.', 0.3], 'Fin.']}, lex, {}) == []

    a = seed_for('gancho', 'hola', 0, 0)
    assert a == seed_for('gancho', 'hola', 0, 0) and a != seed_for('gancho', 'hola', 0, 1) and a != seed_for('gancho', 'hola', 1, 0)

    mapping_text = 'Cae un 20 %. MyBrainStock avisa.'
    spoken, mapping = to_spoken(mapping_text, lex)
    words = [{'spoken': w, 'start': i * 0.3, 'end': i * 0.3 + 0.25} for i, w in enumerate(re.findall(r"[\wÀ-ÿ'’]+", spoken))]
    t = to_timing({'id': 's', 'frases': ['Cae un 20 %.', 'MyBrainStock avisa.']},
                  {'duration': 3.0, 'words': words, 'frases': [], 'ok': True}, lex)
    assert [w['text'] for w in t['words']] == mapping_text.split() and t['spoken'] == spoken
    by = {w['text']: w for w in t['words']}
    assert by['20']['end'] - by['20']['start'] > 0.8 and by['%.']['start'] == by['%.']['end'], by  # 3 spoken words, unit rides on them
    assert abs(by['MyBrainStock']['end'] - by['MyBrainStock']['start'] - 0.85) < 1e-6, by
    try:
        to_timing({'id': 's', 'frases': ['Cae un 20 %.']}, {'duration': 1.0, 'words': words[:2], 'frases': [], 'ok': True}, lex)
        raise AssertionError('a word-count mismatch must not pass silently')
    except RuntimeError:
        pass
    assert heard_breaths('Luego miras quién la respalda.', 'Luego miras quién, la respalda.') == ['quién']
    assert heard_breaths('Luego miras quién la respalda.', 'Luego miras quién la respalda.') == []
    assert heard_breaths('Hoy cumple tres de cuatro, y le falta una.', 'Hoy cumple tres de cuatro y le falta una.') == []
    assert heard_breaths('Paga ocho coma nueve veces.', 'Paga 8,9 veces.') == [], 'a figure written as digits: the counts differ, nothing is said'

    import numpy as np

    sr, rng = 16000, np.random.default_rng(1)

    def voice(levels: list[float]) -> np.ndarray:  # 20 ms frames of noise at the given RMS
        return np.concatenate([rng.standard_normal(int(0.02 * sr)) * lv for lv in levels]).astype(np.float32)

    speech = [0.2] * 30
    # «quién» trailing off into a whisper (rms 0.07 down to 0.015 over 0.2 s), 0.1 s of silence, then speech again:
    # under both the 0.17 s dip limit and the 0.4 s comma one, yet it reads as a pause.
    tail = np.concatenate([voice(speech), voice([0.07, 0.047, 0.05, 0.046, 0.035, 0.029, 0.026, 0.022, 0.02, 0.015]), voice([0.0] * 5), voice(speech)])
    found = weak_stretches(tail, sr)
    assert len(found) == 1 and 0.2 <= found[0][1] - found[0][0] <= 0.5, found
    assert weak_stretches(np.concatenate([voice(speech), voice([0.0] * 5), voice(speech)]), sr) == [], 'a 0.1 s closure is not a pause'
    assert weak_stretches(voice(speech * 2), sr) == []
    print('frases selftest OK')


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if '--selftest' in sys.argv:
        _selftest()
    else:
        sys.exit(__doc__)

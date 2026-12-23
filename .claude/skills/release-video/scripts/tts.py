"""Narration per scene: neural TTS → wav + word timings mapped back to the written script."""

import asyncio
import base64
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import yaml

from common import SKILL_DIR, ffmpeg, media_duration, run, write_json

TOKEN = re.compile(r'\S+')
WORD = re.compile(r"[\wÀ-ÿ'’]+")


def load_lexicon(name: str | None = 'pronunciacion.yaml') -> dict:
    """
    Load the language's pronunciation dictionary (written form → spoken form).

    :param name: str | None, file under references/ (`languages.<lang>.lexicon`); None = no lexicon
    :return: dict, replacements keyed by the written token
    """
    if not name:
        return {}
    path = SKILL_DIR / 'references' / name
    return yaml.safe_load(path.read_text()) or {}


NUMBER = re.compile(r'^(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?$')  # 3.000 · 1,98 · 25
UNIT = re.compile(r'^(%|€)(.*)$')  # "1,98 %" and "59 €": the unit is its own token
UNIT_WORDS = {'%': 'por ciento', '€': 'euros'}


def number_words(core: str, unit: str = '') -> str | None:
    """
    Say a written number the way a Spanish narrator would: 0,20 % → "cero coma veinte por ciento".

    A decimal that starts with 0 is read digit by digit ("0,05" → "cero coma cero cinco"), since the
    whole number would be read as 5. Returns None when `core` is not a plain number.

    :param core: str, token without punctuation, e.g. '0,20' or '3.000'
    :param unit: str, '%' | '€' | '' (spoken after the number)
    :return: str | None, Spanish words
    """
    from num2words import num2words

    m = NUMBER.match(core)
    if not m:
        return None
    whole, dec = m.group(1), m.group(2)
    words = num2words(int(whole.replace('.', '')), lang='es')
    if dec:
        if dec.startswith('0'):
            digits = ' '.join(num2words(int(d), lang='es') for d in dec)
        else:
            digits = num2words(int(dec), lang='es')
        words += f' coma {digits}'
    if unit:
        words += f' {UNIT_WORDS[unit]}'
    return words


def to_spoken(text: str, lexicon: dict) -> tuple[str, list[tuple[str, int]]]:
    """
    Apply the number rules and the lexicon token by token, remembering how many spoken words each token became.

    Numbers and their units are said in words, so the voice never reads digits itself.

    :param text: str, narration as written (and as subtitled)
    :param lexicon: dict, written → spoken replacements
    :return: tuple[str, list[tuple[str, int]]], spoken text and (display token, spoken word count)
    """
    spoken, mapping = [], []
    toks = TOKEN.findall(text)
    i = 0
    while i < len(toks):
        tok = toks[i]
        m = re.match(r'^([«“"(¿¡]*)(.*?)([»”").,;:!?…]*)$', tok)
        lead, core, trail = m.groups()
        unit, unit_trail = '', ''
        nxt = UNIT.match(toks[i + 1]) if i + 1 < len(toks) else None
        if nxt and number_words(core):
            unit, unit_trail = nxt.group(1), nxt.group(2)
        rep = number_words(core, unit) if NUMBER.match(core) else None
        if not rep:
            rep = (
                lexicon.get(core) or lexicon.get(core.upper()) or lexicon.get(core.lower())
            )
        said = f'{lead}{rep}{trail}' if rep else tok
        spoken.append(said)
        mapping.append((tok, len(WORD.findall(rep or core))))
        i += 1
        if unit:
            # the unit token was spoken inside the number: keep its punctuation, no extra words
            if unit_trail:
                spoken[-1] += unit_trail
            mapping.append((toks[i], 0))
            i += 1
    return ' '.join(spoken), mapping


def align(
    mapping: list[tuple[str, int]], words: list[dict], total: float
) -> list[dict]:
    """
    Give every display token a start/end from the provider's spoken-word timings.

    :param mapping: list[tuple[str, int]], display token and its spoken word count
    :param words: list[dict], provider timings [{'start', 'end'}] in spoken order
    :param total: float, audio duration (fallback span)
    :return: list[dict], [{'text', 'start', 'end'}] per display token
    """
    out = []
    if sum(n for _, n in mapping) == len(words) and words:
        i = 0
        last_end = words[0]['start']
        for tok, n in mapping:
            if n == 0:
                out.append({'text': tok, 'start': last_end, 'end': last_end})
                continue
            chunk = words[i : i + n]
            i += n
            last_end = chunk[-1]['end']
            out.append(
                {'text': tok, 'start': chunk[0]['start'], 'end': chunk[-1]['end']}
            )
        return out
    # Counts disagree (numbers, symbols): spread the spoken span by character weight.
    start = words[0]['start'] if words else 0.05
    end = words[-1]['end'] if words else total - 0.05
    weights = [max(len(tok), 1) + 1 for tok, _ in mapping]
    acc = start
    for (tok, _), w in zip(mapping, weights):
        d = (end - start) * w / sum(weights)
        out.append({'text': tok, 'start': acc, 'end': acc + d * 0.92})
        acc += d
    return out


async def _edge(text: str, cfg: dict, mp3: Path) -> list[dict]:
    """
    Synthesize with edge-tts (free Microsoft neural voices) and collect word boundaries.

    :param text: str, spoken text
    :param cfg: dict, voice.edge config
    :param mp3: Path, output mp3
    :return: list[dict], spoken word timings
    """
    import edge_tts

    com = edge_tts.Communicate(
        text,
        cfg['voice'],
        rate=cfg.get('rate', '+0%'),
        pitch=cfg.get('pitch', '+0Hz'),
        boundary='WordBoundary',
    )
    words = []
    with open(mp3, 'wb') as f:
        async for chunk in com.stream():
            if chunk['type'] == 'audio':
                f.write(chunk['data'])
            elif chunk['type'] == 'WordBoundary':
                s = chunk['offset'] / 1e7
                words.append(
                    {
                        'spoken': chunk['text'],
                        'start': s,
                        'end': s + chunk['duration'] / 1e7,
                    }
                )
    return [w for w in words if WORD.search(w['spoken'])]


def _local(text: str, cfg: dict, mp3: Path) -> list[dict]:
    """
    Clone a reference voice locally (VoxCPM2 + Whisper timings) through voxcpm_tts.py.

    :param text: str, spoken text
    :param cfg: dict, voice.local config: python (env with mlx-audio) and ref (audio to clone)
    :param mp3: Path, output path; the helper writes a wav beside it and it is converted here
    :return: list[dict], spoken word timings
    """
    wav = mp3.with_suffix('.raw.wav')
    wj = mp3.with_suffix('.words.json')
    helper = Path(__file__).with_name('voxcpm_tts.py')
    run([str(Path(cfg['python']).expanduser()), str(helper), text, str(wav), str(Path(cfg['ref']).expanduser()), str(wj), cfg.get('lang', 'es')])
    run([ffmpeg(), '-y', '-v', 'error', '-i', str(wav), str(mp3)])
    words = json.loads(wj.read_text())
    wav.unlink(missing_ok=True)
    wj.unlink(missing_ok=True)
    return [w for w in words if WORD.search(w['spoken'])]


def _elevenlabs(text: str, cfg: dict, mp3: Path) -> list[dict]:
    """
    Synthesize with ElevenLabs /with-timestamps and rebuild word timings from characters.

    :param text: str, spoken text
    :param cfg: dict, voice.elevenlabs config
    :param mp3: Path, output mp3
    :return: list[dict], spoken word timings
    """
    key = os.environ.get('ELEVENLABS_API_KEY')
    if not key or not cfg.get('voice_id'):
        sys.exit('ElevenLabs needs ELEVENLABS_API_KEY and voice.elevenlabs.voice_id')
    body = {
        'text': text,
        'model_id': cfg['model_id'],
        'voice_settings': {
            k: cfg[k] for k in ('stability', 'similarity_boost', 'style')
        },
    }
    req = urllib.request.Request(
        f'https://api.elevenlabs.io/v1/text-to-speech/{cfg["voice_id"]}/with-timestamps',
        data=json.dumps(body).encode(),
        headers={'xi-api-key': key, 'Content-Type': 'application/json'},
    )
    with urllib.request.urlopen(req, timeout=120) as res:
        data = json.loads(res.read())
    mp3.write_bytes(base64.b64decode(data['audio_base64']))
    al = data['alignment']
    words, cur = [], None
    for ch, s, e in zip(
        al['characters'],
        al['character_start_times_seconds'],
        al['character_end_times_seconds'],
    ):
        if WORD.match(ch):
            cur = cur or {'spoken': '', 'start': s}
            cur['spoken'] += ch
            cur['end'] = e
        elif cur:
            words.append(cur)
            cur = None
    if cur:
        words.append(cur)
    return words


def tighten_gaps(wav: Path, words: list[dict], gap: float) -> list[dict]:
    """
    Shorten every silence longer than `gap` seconds to `gap` (a natural breath, not a TTS full stop).

    Rewrites the wav in place and returns the word timings moved to the shortened audio.

    :param wav: Path, mono wav to edit in place
    :param words: list[dict], provider timings [{'start', 'end'}] of the untouched audio
    :param gap: float, longest silence kept, seconds
    :return: list[dict], timings on the shortened audio
    """
    import wave

    import numpy as np

    with wave.open(str(wav)) as w:
        sr, params = w.getframerate(), w.getparams()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    hop = int(sr * 0.01)
    n = len(x) // hop
    rms = np.sqrt(np.mean(x[: n * hop].reshape(n, hop).astype(np.float64) ** 2, axis=1))
    quiet = rms < 0.02 * max(rms.max(), 1)
    cuts, i = [], 0
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            if (j - i) * 0.01 > gap and i > 0 and j < n:
                cuts.append((i * 0.01 + gap / 2, j * 0.01 - gap / 2))
            i = j
        else:
            i += 1
    if not cuts:
        return words
    keep, prev = [], 0
    for a, b in cuts:
        keep.append(x[prev : int(a * sr)])
        prev = int(b * sr)
    keep.append(x[prev:])
    with wave.open(str(wav), 'wb') as w:
        w.setparams(params)
        w.writeframes(np.concatenate(keep).tobytes())

    def shift(t: float) -> float:
        return t - sum(min(max(t - a, 0), b - a) for a, b in cuts)

    return [{**wd, 'start': shift(wd['start']), 'end': shift(wd['end'])} for wd in words]


def trim_tail(wav: Path, last_end: float, pad: float = 0.12, fade: float = 0.04) -> None:
    """
    Cut the wav right after the last spoken word, with a short fade.

    The local voice clone sometimes adds a burst of noise 0.1-0.3 s after the final word; it is not speech,
    so anything past `last_end + pad` is dropped. Rewrites the wav in place.

    :param wav: Path, mono wav to edit in place
    :param last_end: float, end of the last spoken word, seconds
    :param pad: float, silence kept after the last word, seconds
    :param fade: float, fade-out at the cut, seconds
    """
    import wave

    import numpy as np

    with wave.open(str(wav)) as w:
        sr, params = w.getframerate(), w.getparams()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float64)
    cut = min(len(x), int((last_end + pad) * sr))
    x = x[:cut]
    f = min(len(x), int(fade * sr))
    if f:
        x[-f:] *= np.linspace(1, 0, f)
    with wave.open(str(wav), 'wb') as w:
        w.setparams(params)
        w.writeframes(x.astype(np.int16).tobytes())


def synth_scene(scene: dict, cfg: dict, lexicon: dict, out_dir: Path) -> dict:
    """
    Produce <id>.wav and the word timings for one scene, retrying flaky providers.

    :param scene: dict, storyboard scene with `id` and `narration`
    :param cfg: dict, full skill config
    :param lexicon: dict, pronunciation replacements
    :param out_dir: Path, audio directory of the release
    :return: dict, {'id', 'duration', 'words'}
    """
    spoken, mapping = to_spoken(scene['narration'].strip(), lexicon)
    provider = cfg['voice']['provider']
    mp3, wav = out_dir / f'{scene["id"]}.mp3', out_dir / f'{scene["id"]}.wav'
    for attempt in range(3):
        try:
            if provider == 'edge':
                words = asyncio.run(_edge(spoken, cfg['voice']['edge'], mp3))
            elif provider == 'elevenlabs':
                words = _elevenlabs(spoken, cfg['voice']['elevenlabs'], mp3)
            elif provider == 'local':
                words = _local(spoken, cfg['voice']['local'], mp3)
            elif provider == 'files':
                # Audio voiced elsewhere (ElevenLabs studio, a recording): <dir>/<scene id>.mp3|wav, words aligned below
                src = next((Path(cfg['voice']['files']['dir']).expanduser() / f'{scene["id"]}{ext}' for ext in ('.mp3', '.wav') if (Path(cfg['voice']['files']['dir']).expanduser() / f'{scene["id"]}{ext}').exists()), None)
                if src is None:
                    sys.exit(f'voice.files: no audio for scene {scene["id"]} in {cfg["voice"]["files"]["dir"]}')
                run([ffmpeg(), '-y', '-v', 'error', '-i', str(src), str(mp3)])
                words = []
            else:
                sys.exit(
                    f'Unknown voice provider {provider!r} (edge | elevenlabs | local | files)'
                )
            break
        except Exception as e:  # noqa: BLE001 - network providers fail in many ways
            if attempt == 2:
                raise
            print(f'TTS retry {scene["id"]}: {e}', file=sys.stderr)
            time.sleep(2 + attempt * 3)
    run(
        [
            ffmpeg(),
            '-y',
            '-v',
            'error',
            '-i',
            str(mp3),
            '-ar',
            '48000',
            '-ac',
            '1',
            str(wav),
        ]
    )
    mp3.unlink(missing_ok=True)
    if cfg['voice'].get('tighten_gap'):
        words = tighten_gaps(wav, words, float(cfg['voice']['tighten_gap']))
    if words:
        trim_tail(wav, words[-1]['end'])
    dur = media_duration(wav)
    aligned = bool(words) and sum(n for _, n in mapping) == len(words)
    if not aligned:
        # The provider counted the words another way («20%», the brand): place ours on the audio itself.
        try:
            from alinear import align as place

            forced = place(wav, spoken, str((cfg['voice'].get('local') or {}).get('lang') or cfg.get('language', 'es'))[:2])
            if len(forced) == sum(n for _, n in mapping):
                words, aligned = forced, True
        except Exception as e:  # noqa: BLE001 - no aligner in this env, or audio too long: keep the estimate and say so
            print(f'{scene["id"]}: word times estimated, not aligned ({e})', file=sys.stderr)
    return {
        'id': scene['id'],
        'duration': dur,
        'spoken': spoken,
        'words': align(mapping, words, dur),
        # False = the times above are spread by word length, not read from the audio (qa warns).
        'alineado': aligned,
    }


def synth_all(
    work: Path, board: dict, cfg: dict, only: list[str] | None = None, seed: int = 0, takes: int | None = None
) -> dict:
    """
    Narrate every scene (or a subset) and write audio/timings.json.

    A scene with `frases:` is voiced phrase by phrase when the voice is the local clone (frases.py);
    any other scene, or any other provider, is voiced whole as before.

    :param work: Path, release work directory
    :param board: dict, storyboard
    :param cfg: dict, full skill config
    :param only: list[str] | None, scene ids to regenerate
    :param seed: int, phrase scenes: added to every seed, so the whole run gives new takes
    :param takes: int | None, phrase scenes: takes per phrase (default `voice.frases.tomas`)
    :return: dict, timings keyed by scene id
    """
    out_dir = work / 'audio'
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / 'timings.json'
    timings = json.loads(path.read_text()) if path.exists() else {}
    lexicon = load_lexicon(cfg.get('lexicon', 'pronunciacion.yaml'))
    todo = [s for s in board['scenes'] if not only or s['id'] in only]
    by_phrase = [s for s in todo if s.get('frases') and cfg['voice']['provider'] == 'local']
    failed: list[str] = []
    if by_phrase:
        from frases import synth

        done, failed = synth(by_phrase, cfg, lexicon, out_dir, seed, takes)
        for s in by_phrase:
            timings.pop(s['id'], None)  # a scene that failed keeps no earlier timing: `build` then refuses to run
        timings.update(done)
    for scene in todo:
        if scene in by_phrase:
            continue
        timings[scene['id']] = synth_scene(scene, cfg, lexicon, out_dir)
    for scene in todo:
        t = timings.get(scene['id'])
        if t and not any(f.startswith(f'{scene["id"]}:') for f in failed):
            print(f'{scene["id"]:<14} {t["duration"]:5.1f}s  {len(scene["narration"].split())} words')
    timings = {s['id']: timings[s['id']] for s in board['scenes'] if s['id'] in timings}
    write_json(path, timings)
    if failed:
        print('\n'.join(f'ERROR {f}' for f in failed), file=sys.stderr)
        sys.exit('Ninguna toma dijo esas frases: cambia el texto o da otra `semilla:` a la frase. Las demás escenas están hechas.')
    total = sum(t['duration'] for t in timings.values())
    print(f'narration total {total:.1f}s')
    return timings

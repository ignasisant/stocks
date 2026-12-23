"""Quality gate before delivery: duration, format, loudness, silences, sync, PII and a contact sheet to review."""

import json
import re
import subprocess
from pathlib import Path

from common import CLIPS, OUT_H, OUT_W, SUFFIX, VERTICAL, ffmpeg, read_json, run, write_json

TILE = '540:960' if VERTICAL else '960:540'

PII = {
    'email': re.compile(r'[\w.+-]+@[\w-]+\.[\w.-]+'),
    'phone': re.compile(
        r'(?<![\w.])(?:\+?\d{2,3}[\s-]?)?[6789]\d{2}[\s-]?\d{3}[\s-]?\d{3}(?![\w.])'
    ),
    'iban': re.compile(r'\b[A-Z]{2}\d{2}(?:\s?\d{4}){4,7}\b'),
    'dni_nie': re.compile(r'\b[XYZ]?\d{7,8}[A-HJ-NP-TV-Z]\b'),
    'jwt': re.compile(r'\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}'),
    'secret': re.compile(r'\b(?:sk|pk|xox[abp]|ghp|gho|AKIA)[_-]?[A-Za-z0-9]{16,}\b'),
    'card': re.compile(r'\b(?:\d{4}[\s-]?){3}\d{4}\b'),
}
ERROR_HINTS = re.compile(
    r'(Something went wrong|Ha ocurrido un error|Error \d{3}|(?<![\d,.$€])\b(?:404|500)\b(?![,.]\d)|Not Found|Unauthorized|'
    r'No se ha podido|Sesión caducada|Session expired|Cargando\.\.\.|Loading\.\.\.)',
    re.I,
)


def probe(path: Path) -> dict:
    """
    Read stream facts with ffmpeg's banner (no ffprobe needed).

    :param path: Path, media file
    :return: dict, {'video': str, 'audio': str, 'duration': float}
    """
    res = subprocess.run(
        [ffmpeg(), '-hide_banner', '-i', str(path)], capture_output=True, text=True
    ).stderr
    video = next((ln.strip() for ln in res.splitlines() if 'Video:' in ln), '')
    audio = next((ln.strip() for ln in res.splitlines() if 'Audio:' in ln), '')
    h, m, s = re.search(r'Duration: (\d+):(\d+):([\d.]+)', res).groups()
    return {
        'video': video,
        'audio': audio,
        'duration': int(h) * 3600 + int(m) * 60 + float(s),
    }


def loudness(path: Path) -> dict:
    """
    Integrated loudness and true peak (EBU R128).

    :param path: Path, media file
    :return: dict, {'lufs': float, 'true_peak': float}
    """
    res = subprocess.run(
        [
            ffmpeg(),
            '-hide_banner',
            '-i',
            str(path),
            '-vn',
            '-af',
            'ebur128=peak=true',
            '-f',
            'null',
            '-',
        ],
        capture_output=True,
        text=True,
    ).stderr
    summary = res[res.rfind('Summary:') :]
    lufs = float(re.search(r'I:\s+(-?[\d.]+) LUFS', summary).group(1))
    peak = float(re.search(r'Peak:\s+(-?[\d.]+) dBFS', summary).group(1))
    return {'lufs': lufs, 'true_peak': peak}


def inner_silences(wav: Path, limit: float = 1.4) -> list[float]:
    """
    Pauses longer than `limit` inside one narration file.

    :param wav: Path, narration wav
    :param limit: float, seconds
    :return: list[float], durations of long pauses
    """
    res = subprocess.run(
        [
            ffmpeg(),
            '-hide_banner',
            '-i',
            str(wav),
            '-af',
            f'silencedetect=n=-38dB:d={limit}',
            '-f',
            'null',
            '-',
        ],
        capture_output=True,
        text=True,
    ).stderr
    return [float(x) for x in re.findall(r'silence_duration: ([\d.]+)', res)]


def scan_pii(text: str, cfg: dict) -> list[dict]:
    """
    Find PII-looking strings in captured page text.

    :param text: str, visible text of a scene
    :param cfg: dict, full skill config (pii allowlists)
    :return: list[dict], [{'kind', 'value'}] partially masked
    """
    allow = [
        re.compile(p)
        for p in cfg['pii'].get('allow_patterns', [])
        + cfg['pii'].get('release_allow', [])
    ]
    allow_emails = {e.lower() for e in cfg['pii'].get('allow_emails', [])}
    hits = set()
    for kind, rx in PII.items():
        for m in rx.findall(text):
            v = m if isinstance(m, str) else m[0]
            if kind == 'email' and v.lower() in allow_emails:
                continue
            if any(a.search(v) for a in allow):
                continue
            hits.add((kind, v[:3] + '…' + v[-2:] if len(v) > 6 else v))
    return [{'kind': k, 'value': v} for k, v in sorted(hits)]


def contact_sheet(
    video: Path, layout: list[dict], qa_dir: Path, n: int = 6
) -> list[str]:
    """
    Extract n frames (mid-scene, away from crossfades) and tile them 3×2 for visual review.

    :param video: Path, final MP4
    :param layout: list[dict], scene layout
    :param qa_dir: Path, QA output directory
    :param n: int, frames to extract
    :return: list[str], frame files (plus the grid as the last item)
    """
    ff = ffmpeg()
    total = layout[-1]['start'] + layout[-1]['duration']
    if len(layout) >= n:
        idx = [round(i * (len(layout) - 1) / (n - 1)) for i in range(n)]
        times = [layout[i]['start'] + layout[i]['duration'] * 0.6 for i in idx]
    else:
        times = [total * (i + 0.5) / n for i in range(n)]
    files = []
    for i, t in enumerate(times):
        f = qa_dir / f'frame_{i + 1}_{t:05.1f}s.png'
        run(
            [
                ff,
                '-y',
                '-v',
                'error',
                '-ss',
                f'{t:.2f}',
                '-i',
                str(video),
                '-frames:v',
                '1',
                str(f),
            ]
        )
        files.append(str(f))
    grid = qa_dir / 'contact_sheet.jpg'
    ins = sum([['-i', f] for f in files], [])
    tiles = ''.join(
        f'[{i}:v]scale={TILE},drawtext=text=\'{float(Path(f).stem.split("_")[-1][:-1]):.1f}s\':'
        f'x=14:y=14:fontsize=28:fontcolor=white:box=1:boxcolor=black@0.6[t{i}];'
        for i, f in enumerate(files)
    )
    run(
        [
            ffmpeg(),
            '-y',
            '-v',
            'error',
            *ins,
            '-filter_complex',
            tiles
            + ''.join(f'[t{i}]' for i in range(len(files)))
            + f'xstack=inputs={len(files)}:layout='
            '0_0|w0_0|w0+w1_0|0_h0|w0_h0|w0+w1_h0',
            '-q:v',
            '3',
            str(grid),
        ]
    )
    return files + [str(grid)]


def first_frame(video: Path, later: float = 1.0) -> tuple[float, float]:
    """
    How much is drawn on frame 0 against the frame one second in: share of pixels that sit on an edge.
    A scene that fades or pops in opens on an almost empty frame, the one a feed shows before anyone decides to stay.

    :param video: Path, final mp4
    :param later: float, second of the frame to compare with
    :return: tuple[float, float], (edge share at 0 s, edge share at `later`)
    """
    import numpy as np

    def ink(t: float) -> float:
        raw = subprocess.run(
            [ffmpeg(), '-v', 'error', '-ss', f'{t:.3f}', '-i', str(video), '-frames:v', '1', '-vf', 'scale=108:192', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'],
            capture_output=True,
        ).stdout
        if len(raw) != 108 * 192:
            return 0.0
        g = np.frombuffer(raw, dtype=np.uint8).reshape(192, 108).astype(float)
        return float((np.abs(np.diff(g, axis=0))[:, :-1] + np.abs(np.diff(g, axis=1))[:-1, :] > 24).mean())

    return ink(0.0), ink(later)


def levels(wav: Path, gain: float = 0.0) -> list[float]:
    """
    :param wav: Path, mono or stereo PCM wav
    :param gain: float, dB added to every window
    :return: list[float], RMS in dB of each 100 ms window that is not silence
    """
    import wave

    import numpy as np

    with wave.open(str(wav)) as w:
        sr, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype={2: np.int16, 4: np.int32}[sw]).astype(float) / (2 ** (8 * sw - 1))
    if ch > 1:
        a = a.reshape(-1, ch).mean(1)
    k = int(sr * 0.1)
    m = len(a) // k
    if not m:
        return []
    db = 20 * np.log10(np.maximum(np.sqrt((a[: m * k].reshape(m, k) ** 2).mean(1)), 1e-9))
    return [float(x) + gain for x in db if x > -50]


def effects_under_voice(parts: list[dict], cfg: dict) -> tuple[float, float, list[str]]:
    """
    Loudest moment of each sound effect against the voice, from the stems the mix is made of (the final mix
    cannot tell them apart). Effects added outside the pipeline are not seen.

    :param parts: list[dict], scene layout with `meta` (clip.json) and `wav`
    :param cfg: dict, full skill config (`sfx.bajo_voz_db`: how far under the voice an effect must stay)
    :return: tuple[float, float, list[str]], (voice p90 dB, loudest effect dB, effects over the limit)
    """
    import numpy as np
    from assemble import sound_cues

    voice = [x for p in parts if p.get('wav') for x in levels(Path(p['wav']))]
    cues = sound_cues(parts, cfg)
    if not voice or not cues:
        return 0.0, 0.0, []
    v90 = float(np.percentile(voice, 90))
    limit = v90 - float((cfg.get('sfx') or {}).get('bajo_voz_db', 8))
    top, over = -99.0, []
    for t, wav, gain in cues:
        peak = max(levels(Path(wav), gain) or [-99.0])
        top = max(top, peak)
        if peak > limit + 0.5:
            over.append(f'{Path(wav).stem} at {t:.1f}s is {peak - v90:+.1f} dB from the voice')
    return v90, top, over


def mix_in_pauses(video: Path, spans: list[tuple[float, float]]) -> list[float]:
    """
    :return: list[float], levels only (see `mix_in_pauses_at`)
    """
    return [db for _, db in mix_in_pauses_at(video, spans)]


def mix_in_pauses_at(video: Path, spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """
    Level of the final mix where nobody speaks. The stems cannot show an effect mixed outside the pipeline,
    but such an effect that falls in a pause is in the mix with nothing to hide behind.

    :param video: Path, the finished mp4
    :param spans: list[tuple[float, float]], seconds where the narration is
    :return: list[tuple[float, float]], (second, RMS in dB) of each 100 ms window with no voice within 0.15 s
    """
    import subprocess
    import tempfile

    import numpy as np

    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / 'mix.wav'
        subprocess.run([ffmpeg(), '-v', 'error', '-y', '-i', str(video), '-vn', '-ac', '1', '-ar', '16000', str(wav)], check=True)
        win = levels_all(wav)
    return [(i * 0.1, db) for i, db in enumerate(win) if db > -60 and not any(a - 0.15 < i * 0.1 + 0.1 and i * 0.1 < b + 0.15 for a, b in spans)]


def levels_all(wav: Path) -> list[float]:
    """
    :param wav: Path, PCM wav
    :return: list[float], RMS in dB of every 100 ms window (silence included, as -90)
    """
    import wave

    import numpy as np

    with wave.open(str(wav)) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(float) / 32768
    if ch > 1:
        a = a.reshape(-1, ch).mean(1)
    k, m = int(sr * 0.1), len(a) // int(sr * 0.1)
    return [float(x) for x in 20 * np.log10(np.maximum(np.sqrt((a[: m * k].reshape(m, k) ** 2).mean(1)), 1e-9))] if m else []


def qa(work: Path, build: Path, board: dict, cfg: dict, timings: dict) -> dict:
    """
    Run every check, write qa/report.json and return it; `ok` is False on any hard failure.

    :param work: Path, release directory
    :param build: Path, build directory
    :param board: dict, storyboard
    :param cfg: dict, full skill config
    :param timings: dict, narration timings
    :return: dict, report
    """
    version = board['release']['version']
    video = work / f'release_{version}{SUFFIX}.mp4'
    qa_dir = build / f'qa{SUFFIX}'
    qa_dir.mkdir(exist_ok=True)
    layout = read_json(build / f'layout{SUFFIX}.json')
    cues = read_json(build / f'cues{SUFFIX}.json')
    sub = {**cfg['subtitles'], **(cfg['subtitles'].get('vertical', {}) if VERTICAL else {})}
    max_d = board['release'].get('max_duration', cfg['max_duration'])
    info, loud = probe(video), loudness(video)
    fails, warns = [], []
    if info['duration'] > max_d + 0.5:
        fails.append(f'duration {info["duration"]:.1f}s > {max_d}s')
    for need in ('h264', f'{OUT_W}x{OUT_H}', '30 fps'):
        if need not in info['video']:
            fails.append(f'video stream lacks {need}: {info["video"]}')
    if 'aac' not in info['audio']:
        fails.append(f'audio is not AAC: {info["audio"]}')
    if abs(loud['lufs'] - cfg['audio']['lufs']) > 1.0:
        fails.append(f'loudness {loud["lufs"]} LUFS (target {cfg["audio"]["lufs"]})')
    if loud['true_peak'] > cfg['audio']['true_peak'] + 0.6:
        warns.append(f'true peak {loud["true_peak"]} dBFS')
    # Silence between narrations (music keeps playing, but the voice must not vanish).
    for p in layout:
        p['meta'] = read_json(build / CLIPS / p['id'] / 'clip.json')
    off = lambda p: p['meta'].get('narration_offset', 0.35)  # noqa: E731
    spans = [(p['start'] + off(p), p['start'] + off(p) + timings[p['id']]['duration']) for p in layout if p.get('wav')]
    # First second: what the feed shows before anyone decides to stay.
    ink0, ink1 = first_frame(video)
    # Measured: empty openings read 0 % and 5 % (dia-inversor, analiza v7), a composed one 70 %; published videos
    # that fade in read 22-46 %. Under 15 % fails; up to 60 % is a warning, since no opening in between was judged.
    # Only a 2D opening can fail: that is where it was measured and where `intro: false` exists. A recorded or
    # card opening that reads empty is a warning (the dark openings of older masters read 2-6 %, never judged).
    drawn_2d = (board.get('scenes') or [{}])[0].get('kind') == 'explainer2d'
    if ink1 > 0 and ink0 < 0.6 * ink1:
        empty = ink0 < 0.15 * ink1
        (fails if empty and drawn_2d else warns).append(
            f'first frame {"nearly empty" if empty else "half drawn"} ({ink0 / ink1:.0%} of what is drawn one second in): '
            + ('open the first scene already composed (`intro: false` in its explainer2d block)' if drawn_2d else 'the feed shows this frame; open on content')
        )
    voiced = [p for p in layout if p.get('wav')]
    if voiced and voiced[0] is layout[0]:
        w0 = (timings[voiced[0]['id']].get('words') or [{}])[0].get('start', 0.0)
        if off(voiced[0]) + w0 > 0.25:
            warns.append(f'the voice starts at {off(voiced[0]) + w0:.2f}s; give the first scene `lead: 0.1`')
    v90, top, over = effects_under_voice(layout, cfg)
    if over:
        fails.append(f'sound effects too close to the voice (limit {cfg.get("sfx", {}).get("bajo_voz_db", 8)} dB under it): ' + '; '.join(over[:4]))
    # What the stems cannot show: a sound mixed outside the pipeline. Only where nobody speaks (a warning, not
    # a verdict: calibrated on 6 finished videos, where pauses sit 11-23 dB under the voice; one older
    # master of banco-inflacion-anime has its scene-change whooshes at -1.5 dB).
    if v90:
        loud = [(i, db) for i, db in mix_in_pauses_at(video, spans) if db > v90 - float((cfg.get('sfx') or {}).get('bajo_voz_db', 8))]
        if loud:
            warns.append('sound in the final mix with no voice over it, as loud as the voice allows: '
                         + ', '.join(f'{t:.1f}s ({db - v90:+.0f} dB)' for t, db in loud[:4]) + ' (an effect mixed outside the pipeline?)')
    for (a0, a1), (b0, _) in zip(spans, spans[1:]):
        if b0 - a1 > 2.6:
            warns.append(f'{b0 - a1:.1f}s without narration at {a1:.1f}s')
    for p in layout:
        if p.get('wav'):
            for s in inner_silences(Path(p['wav'])):
                warns.append(f'{p["id"]}: {s:.1f}s pause inside narration')
    # Sync: every cue sits inside a narration span.
    for c in cues:
        if not any(a - 0.3 <= c['start'] and c['end'] <= b + 0.8 for a, b in spans):
            fails.append(
                f'cue out of narration: {c["start"]:.1f}s {c["lines"][0][:30]}'
            )
    for c in cues:
        if (
            any(len(ln) > sub['max_chars'] for ln in c['lines'])
            or len(c['lines']) > sub['max_lines']
        ):
            warns.append(f'long cue at {c["start"]:.1f}s: {" / ".join(c["lines"])}')
    estimated = [sid for sid, t in timings.items() if t.get('alineado') is False]
    if estimated:
        fails.append(f'subtitle timing spread by word length, not aligned to the voice: {", ".join(estimated)} (voice the scene with `frases:`)')
    cfg = {
        **cfg,
        'pii': {**cfg['pii'], 'release_allow': board['release'].get('pii_allow', [])},
    }
    pii, errors = {}, {}
    for p in layout:
        txt = build / CLIPS / p['id'] / 'text.txt'
        if not txt.exists():
            txt = build / 'clips' / p['id'] / 'text.txt'  # UI scenes are shared with the 16:9 take
        if txt.exists():
            text = txt.read_text()
            if hits := scan_pii(text, cfg):
                pii[p['id']] = hits
            if errs := sorted(set(ERROR_HINTS.findall(text))):
                errors[p['id']] = errs
        meta = p['meta']
        if meta.get('overrun', 0) > 1.0:
            warns.append(f'{p["id"]}: actions overran narration by {meta["overrun"]}s')
        seen = meta.get('safe_problems') or []
        if seen:
            warns.append(f'{p["id"]}: outside the safe zone: {seen[0]}' + (f' (+{len(seen) - 1} more)' if len(seen) > 1 else ''))
    if pii:
        fails.append('possible PII on screen: ' + json.dumps(pii, ensure_ascii=False))
    if errors:
        warns.append(
            'error/loading text on screen: ' + json.dumps(errors, ensure_ascii=False)
        )
    sheet = contact_sheet(video, layout, qa_dir)
    report = {
        'ok': not fails,
        'fails': fails,
        'warnings': warns,
        'duration': info['duration'],
        'loudness': loud,
        'video': info['video'],
        'audio': info['audio'],
        'cues': len(cues),
        'first_frame': {'drawn_at_0s': round(ink0, 4), 'drawn_at_1s': round(ink1, 4)},
        'effects': {'voice_p90_db': round(v90, 1), 'loudest_effect_db': round(top, 1)},
        # Publishing uploads the original: the upload tool takes up to `upload_cap_kb`; over it, decide with the user how it goes in.
        'size_kb': round(video.stat().st_size / 1024),
        'fits_upload': video.stat().st_size / 1024 <= cfg.get('upload_cap_kb', 10111),
        'frames': sheet,
    }
    write_json(qa_dir / 'report.json', report)
    return report
